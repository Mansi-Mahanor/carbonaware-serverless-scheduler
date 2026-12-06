"""
Workload Execution Dispatcher Service (Module 7).

Coordinates controlled demonstration workload execution with strict schedule enforcement:
    1. Prevents premature execution if selected_time is still in the future.
    2. Transitions due jobs: Scheduled / Waiting -> Running -> Completed.
    3. Measures real wall-clock duration cleanly alongside simulated workload window metrics.
    4. Preserves consistent energy, carbon intensity (including valid 0.0), and baseline savings.
"""

import json
import time
from pathlib import Path
from datetime import datetime, timedelta, timezone
from werkzeug.utils import secure_filename

from job_service import get_job_by_id, get_all_jobs, update_job
from workloads.data_processing import run_data_processing
from workloads.ml_training import run_ml_training
from workloads.file_processing import run_file_processing
from services.emissions_service import (
    resolve_power_assumptions,
    calculate_energy_kwh,
    calculate_co2_grams,
)
from services.cost_service import calculate_serverless_cost


class ScheduledTimeNotReachedError(ValueError):
    """Raised when execution is attempted before the job's scheduled execution time."""

    def __init__(self, message, scheduled_time=None, current_time=None):
        super().__init__(message)
        self.scheduled_time = scheduled_time
        self.current_time = current_time


def parse_scheduled_time(selected_time, reference_created_at=None):
    """
    Parse selected_time (ISO-8601 UTC/offset or legacy HH:MM) into an aware UTC datetime.
    Returns None if selected_time is empty or invalid.
    """
    if not selected_time or not isinstance(selected_time, str):
        return None

    raw = selected_time.strip()
    if not raw:
        return None

    # 1. ISO-8601 timestamp
    if "T" in raw or "-" in raw:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            pass

    # 2. Legacy HH:MM string interpreted in local timezone on created_at date or today
    if ":" in raw and len(raw) <= 5:
        try:
            hh, mm = map(int, raw.split(":"))
            local_tz = datetime.now().astimezone().tzinfo
            ref_date = datetime.now(local_tz).date()
            if reference_created_at:
                try:
                    created_dt = datetime.fromisoformat(
                        str(reference_created_at).replace("Z", "+00:00")
                    )
                    if created_dt.tzinfo is None:
                        created_dt = created_dt.replace(tzinfo=local_tz)
                    ref_date = created_dt.astimezone(local_tz).date()
                except ValueError:
                    pass
            local_dt = datetime(
                ref_date.year, ref_date.month, ref_date.day, hh, mm, 0, tzinfo=local_tz
            )
            return local_dt.astimezone(timezone.utc)
        except ValueError:
            return None

    return None


def is_execution_due(job, now=None):
    """
    Check if a job is eligible and due to execute at `now` (default UTC now).
    Returns (is_due: bool, scheduled_dt: datetime|None, reason: str).
    """
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    else:
        now = now.astimezone(timezone.utc)

    status = job.get("status", "")
    if status in ("Completed", "Cancelled", "Not Scheduled", "Failed"):
        return False, None, f"Job in terminal/unexecutable status '{status}'."

    scheduled_dt = parse_scheduled_time(
        job.get("selected_time"),
        reference_created_at=job.get("created_at")
    )
    if scheduled_dt is None:
        return False, None, "Job has no valid scheduled execution time."

    if now < scheduled_dt:
        return (
            False,
            scheduled_dt,
            f"Workload is scheduled for {scheduled_dt.isoformat()} and cannot execute early."
        )

    return True, scheduled_dt, "Scheduled execution time reached."


def execute_controlled_workload(job_id, now=None):
    """
    Execute a controlled demonstration workload once its scheduled time is reached.
    Rejects early execution if selected_time > now, keeping status Scheduled/Waiting.
    """
    job = get_job_by_id(job_id)
    if not job:
        raise ValueError(f"Job {job_id} not found.")

    if now is None:
        exec_now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        exec_now = now.replace(tzinfo=timezone.utc)
    else:
        exec_now = now.astimezone(timezone.utc)

    current_status = job.get("status", "Scheduled")
    if current_status == "Completed":
        return {
            "success": True,
            "message": "Job is already completed.",
            "job": job
        }

    due, scheduled_dt, reason = is_execution_due(job, now=exec_now)
    if not due:
        if scheduled_dt is not None and exec_now < scheduled_dt:
            raise ScheduledTimeNotReachedError(
                reason,
                scheduled_time=scheduled_dt.isoformat(),
                current_time=exec_now.isoformat()
            )
        raise ValueError(reason)

    # 1. Transition to RUNNING (ensuring no completed_at is prematurely present)
    update_job(job_id, {"status": "Running"})

    # Resolve the exact uploaded input file belonging to this job
    uploads_dir = Path(__file__).resolve().parent.parent / "data" / "uploads"
    file_name = job.get("file_name")
    stored_file_name = job.get("stored_file_name") or job.get("storedFileName")
    input_file_path = None

    if stored_file_name:
        candidate_path = uploads_dir / Path(str(stored_file_name)).name
        if candidate_path.is_file():
            input_file_path = str(candidate_path)
    elif file_name:
        # Backward-compatible fallback for legacy job records created before stored_file_name
        safe_name = secure_filename(str(file_name))
        expected_size = job.get("file_size_bytes")
        candidates = []
        search_names = [n for n in dict.fromkeys([safe_name, Path(str(file_name)).name]) if n]
        for s_name in search_names:
            direct = uploads_dir / s_name
            if direct.is_file():
                candidates.append(direct)
            candidates.extend(p for p in uploads_dir.glob(f"*_{s_name}") if p.is_file())

        if candidates:
            if expected_size is not None:
                size_matches = [c for c in candidates if c.stat().st_size == expected_size]
                if size_matches:
                    candidates = size_matches
            # Pick the most recent matching artifact as deterministic legacy fallback
            best_match = max(candidates, key=lambda c: c.stat().st_mtime)
            input_file_path = str(best_match)

    job_output_dir = Path(__file__).resolve().parent.parent / "data" / "outputs" / str(job_id)
    job_output_dir.mkdir(parents=True, exist_ok=True)

    job_type = job.get("type", "Data Processing")
    start_wall = time.perf_counter()

    try:
        # 2. Dispatch to controlled workload module
        if "Machine Learning" in job_type or "ML" in job_type:
            workload_result = run_ml_training(
                input_file_path=input_file_path,
                output_dir=job_output_dir
            )
        elif "File" in job_type or "Backup" in job_type or "Report" in job_type:
            workload_result = run_file_processing(
                input_file_path=input_file_path,
                output_dir=job_output_dir
            )
        else:
            workload_result = run_data_processing(
                input_file_path=input_file_path,
                output_dir=job_output_dir
            )

        # Measure real wall-clock execution duration (not an arbitrary fixed value)
        wall_clock_seconds = round(max(0.0001, time.perf_counter() - start_wall), 4)
        actual_runtime_minutes = round(wall_clock_seconds / 60.0, 6)

        # 3. Preserve consistent workload emissions & energy calculations
        est_runtime = job.get("estimated_runtime") or 30
        existing_assumptions = job.get("power_assumptions")
        if isinstance(existing_assumptions, str):
            try:
                existing_assumptions = json.loads(existing_assumptions)
            except Exception:
                existing_assumptions = None

        assumptions = resolve_power_assumptions(
            cpu_cores=existing_assumptions.get("cpu_cores") if isinstance(existing_assumptions, dict) else None,
            memory_gb=existing_assumptions.get("memory_gb") if isinstance(existing_assumptions, dict) else None,
            power_watts=job.get("power_watts"),
        )
        power_watts = assumptions["power_watts"]

        # Preserve legitimate 0.0 carbon intensity; never fall back to 100.0 or 0.0 when None
        carbon_intensity = job.get("carbon_intensity")
        if carbon_intensity is None:
            carbon_intensity = job.get("carbonIntensity")

        raw_estimated_energy = calculate_energy_kwh(est_runtime, power_watts=power_watts, round_digits=None)
        estimated_energy = round(raw_estimated_energy, 6) if raw_estimated_energy is not None else None
        estimated_co2 = calculate_co2_grams(raw_estimated_energy, carbon_intensity)

        raw_wall_energy = calculate_energy_kwh(actual_runtime_minutes, power_watts=power_watts, round_digits=None)
        actual_wall_energy_kwh = round(raw_wall_energy, 8) if raw_wall_energy is not None else None
        actual_wall_co2_grams = calculate_co2_grams(raw_wall_energy, carbon_intensity, round_digits=6)

        cost_usd = job.get("cost_usd")
        if cost_usd is None:
            cost_usd = calculate_serverless_cost(
                runtime_minutes=est_runtime,
                memory_gb=assumptions["memory_gb"],
                region=job.get("region", "CAISO_NORTH"),
            )

        # Keep completion_time consistent with selected_time + estimated_runtime
        completion_time = job.get("completion_time")
        if not completion_time and scheduled_dt is not None:
            if "T" in str(job.get("selected_time", "")):
                completion_time = (scheduled_dt + timedelta(minutes=int(est_runtime))).isoformat()
            else:
                # Legacy HH:MM format
                end_local = (scheduled_dt.astimezone() + timedelta(minutes=int(est_runtime)))
                completion_time = end_local.strftime("%H:%M")

        # Actual completion timestamp (strictly >= scheduled execution start time)
        completed_dt = exec_now + timedelta(seconds=wall_clock_seconds)
        completed_at = completed_dt.isoformat()

        enriched_output = {
            **workload_result,
            "execution_mode": "Controlled Workload Execution (Simulated Demonstration)",
            "scheduled_start_time": job.get("selected_time"),
            "planned_completion_time": completion_time,
            "estimated_runtime_minutes": est_runtime,
            "simulated_runtime_minutes": est_runtime,
            "actual_wall_clock_seconds": wall_clock_seconds,
            "actual_runtime_minutes": actual_runtime_minutes,
            "power_assumptions": assumptions,
            "estimated_energy_kwh": estimated_energy,
            "estimated_co2_grams": estimated_co2,
            "scheduled_window_energy_kwh": estimated_energy,
            "scheduled_window_co2_grams": estimated_co2,
            "demonstration_script_estimated_energy_kwh": actual_wall_energy_kwh,
            "demonstration_script_estimated_co2_grams": actual_wall_co2_grams,
            "measured_energy_kwh": None,
            "measured_co2_grams": None,
            "measurement_note": (
                "Wall-clock runtime is measured for the local Python demonstration script; "
                "energy and CO2 values are model-based estimates, not hardware power meter measurements."
            ),
            "uploaded_file_name": file_name,
            "stored_file_name": stored_file_name,
            "resolved_input_file": Path(input_file_path).name if input_file_path else None,
        }

        # 4. Update job to COMPLETED
        updated_job = update_job(job_id, {
            "status": "Completed",
            "actual_runtime": actual_runtime_minutes,
            "actual_runtime_seconds": wall_clock_seconds,
            "completion_time": completion_time,
            "completed_at": completed_at,
            "power_watts": power_watts,
            "power_assumptions": assumptions,
            "estimated_energy": estimated_energy,
            "estimated_co2": estimated_co2,
            "cost_usd": cost_usd,
            "execution_output": json.dumps(enriched_output)
        })

        return {
            "success": True,
            "message": f"Controlled workload '{job_type}' executed successfully.",
            "execution_duration_seconds": wall_clock_seconds,
            "actual_runtime_minutes": actual_runtime_minutes,
            "simulated_runtime_minutes": est_runtime,
            "output_summary": enriched_output,
            "output_directory": str(job_output_dir),
            "job": updated_job
        }

    except Exception as exc:
        update_job(job_id, {
            "status": "Failed",
            "execution_output": json.dumps({"error": str(exc)})
        })
        raise RuntimeError(f"Workload execution failed: {exc}") from exc


def process_due_workloads(now=None):
    """
    Find all Scheduled / Waiting jobs whose scheduled time has been reached
    and execute them. Future jobs stay untouched as Scheduled / Waiting.
    """
    if now is None:
        check_now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        check_now = now.replace(tzinfo=timezone.utc)
    else:
        check_now = now.astimezone(timezone.utc)

    jobs = get_all_jobs()
    executed_ids = []
    waiting_ids = []
    failed_ids = []

    for job in jobs:
        if job.get("status") not in ("Scheduled", "Waiting"):
            continue

        due, _, _ = is_execution_due(job, now=check_now)
        if due:
            try:
                execute_controlled_workload(job["job_id"], now=check_now)
                executed_ids.append(job["job_id"])
            except Exception:
                failed_ids.append(job["job_id"])
        else:
            waiting_ids.append(job["job_id"])

    return {
        "checked_at_utc": check_now.isoformat(),
        "executed_count": len(executed_ids),
        "executed_job_ids": executed_ids,
        "waiting_count": len(waiting_ids),
        "waiting_job_ids": waiting_ids,
        "failed_count": len(failed_ids),
        "failed_job_ids": failed_ids,
    }
