"""
AWS Lambda Serverless Event Handlers (Module 14).

Uses the unified persistence layer (DynamoDB in AWS Lambda, SQLite locally)
and shared scheduling/emissions/cost services without local SQLite assumptions
in AWS mode. Every handler has an explicit input/output contract and supports
dependency injection for unit testing.
"""

import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Add Backend root to sys.path when invoked from SAM packaged root or locally
BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from config import OBJECTIVE_WEIGHTS, SUPPORTED_REGIONS, DEFAULT_WORKLOAD_POWER_WATTS
from persistence import get_job_repository, get_carbon_cache_repository
from services.live_scheduler import schedule_live_workload
from services.multi_region_scheduler import schedule_multi_region, resolve_region_id
from services.watttime_service import check_watttime_status, get_live_forecast
from services.workload_executor import is_execution_due
from services.emissions_service import (
    resolve_power_assumptions,
    calculate_energy_kwh,
    calculate_co2_grams,
)
from services.cost_service import calculate_serverless_cost
from workloads.data_processing import run_data_processing
from workloads.ml_training import run_ml_training
from workloads.file_processing import run_file_processing

LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(os.getenv("LOG_LEVEL", "INFO"))


def build_response(status_code, body_dict):
    """Format standard API Gateway HTTP API response with CORS headers."""
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type,Authorization",
        },
        "body": json.dumps(body_dict),
    }


def _parse_event_body(event):
    body = event.get("body", "{}")
    if isinstance(body, str):
        return json.loads(body) if body.strip() else {}
    return body or {}


def _get_step_functions_client(sfn_client=None):
    if sfn_client is not None:
        return sfn_client
    state_machine_arn = os.getenv("STATE_MACHINE_ARN", "").strip()
    if not state_machine_arn:
        return None
    import boto3
    region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "us-west-1"
    return boto3.client("stepfunctions", region_name=region)


def health_handler(event, context, repo=None):
    """Lambda entrypoint for GET /api/health."""
    _ = event, context
    repo = repo or get_job_repository()
    wt_status = check_watttime_status()
    return build_response(200, {
        "success": True,
        "message": "Carbon-Aware Scheduler Lambda API is running",
        "storageBackend": type(repo).__name__,
        "watttime": wt_status,
        "supportedRegionsCount": len(SUPPORTED_REGIONS),
    })


def regions_handler(event, context):
    """Lambda entrypoint for GET /api/regions."""
    _ = event, context
    regions_list = [
        {
            "id": reg_id,
            "watttime_region": info["watttime_region"],
            "name": info["name"],
            "cloud_region": info["cloud_region"],
            "timezone": info["timezone"],
            "latency_ms": info["latency_ms"],
            "transfer_cost_per_gb": info["transfer_cost_per_gb"],
            "cost_multiplier": info["cost_multiplier"],
            "live_capable": info["live_capable"],
            "status": "Active",
        }
        for reg_id, info in SUPPORTED_REGIONS.items()
    ]
    return build_response(200, {"success": True, "data": regions_list})


def live_forecast_handler(event, context, forecast_fetcher=None):
    """Lambda entrypoint for GET /api/carbon/live-forecast."""
    _ = context
    params = event.get("queryStringParameters") or {}
    raw_region = (params.get("region") or "CAISO_NORTH").strip()
    try:
        horizon_hours = int(params.get("horizon_hours", 24))
    except (TypeError, ValueError):
        return build_response(400, {"success": False, "message": "horizon_hours must be an integer."})

    if not 1 <= horizon_hours <= 72:
        return build_response(400, {"success": False, "message": "horizon_hours must be between 1 and 72."})

    try:
        region_id = resolve_region_id(raw_region) or "CAISO_NORTH"
        watttime_code = SUPPORTED_REGIONS[region_id]["watttime_region"]
        fetcher = forecast_fetcher or get_live_forecast
        forecast = fetcher(region=watttime_code, signal_type="co2_moer", horizon_hours=horizon_hours)
        return build_response(200, {"success": True, "data": forecast})
    except ValueError as exc:
        return build_response(400, {"success": False, "message": str(exc)})
    except Exception as exc:
        return build_response(502, {"success": False, "message": str(exc)})


def schedule_handler(event, context, repo=None, forecast_fetcher=None, sfn_client=None):
    """
    Lambda entrypoint for POST /api/schedule-live.
    Schedules single-region or multi-region workload, persists to DynamoDB/repository,
    and initiates Step Functions WaitForOptimalSlot when STATE_MACHINE_ARN is set.
    """
    _ = context
    repo = repo or get_job_repository()
    fetcher = forecast_fetcher or get_live_forecast

    try:
        payload = _parse_event_body(event)
        horizon_hours = int(payload.get("horizonHours", 24))
        allow_region_change = bool(payload.get("allowRegionChange", False))
        candidate_regions = payload.get("candidateRegions")
        raw_region = payload.get("region") or payload.get("preferredRegion") or "CAISO_NORTH"

        use_multi = (
            allow_region_change
            or (isinstance(raw_region, str) and raw_region.strip().upper() in ("AUTO", "MULTI_REGION"))
            or (isinstance(candidate_regions, list) and len(candidate_regions) > 1)
        )

        if use_multi:
            result = schedule_multi_region(
                job=payload,
                candidate_regions=candidate_regions,
                data_size_gb=payload.get("dataSizeGb", 0.0),
                forecast_fetcher=fetcher,
            )
            if result.get("status") == "Unavailable":
                return build_response(502, {
                    "success": False,
                    "message": result.get("reason", "Regional forecasts unavailable."),
                    "data": result,
                })
        else:
            region_id = resolve_region_id(raw_region) or "CAISO_NORTH"
            watttime_code = SUPPORTED_REGIONS[region_id]["watttime_region"]
            forecast = fetcher(region=watttime_code, signal_type="co2_moer", horizon_hours=horizon_hours)
            result = schedule_live_workload(payload, forecast)
            if result.get("status") == "Scheduled":
                result["region"] = region_id

        if result.get("status") != "Scheduled":
            return build_response(200, {
                "success": True,
                "message": result.get("reason", "No feasible window before deadline."),
                "data": result,
                "saved": False,
            })

        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        saved_job = repo.create_job({
            "name": payload.get("name", "Serverless Lambda Workload"),
            "type": payload.get("type", "Data Processing"),
            "estimatedRuntime": result["estimatedRuntime"],
            "deadline": result["deadlineUtc"],
            "selectedTime": result["selectedTimeUtc"],
            "completionTime": result["completionTimeUtc"],
            "selectedRegion": result["region"],
            "carbonIntensity": result["averageCarbonIntensityGramsPerKWh"],
            "powerWatts": result.get("powerWatts", DEFAULT_WORKLOAD_POWER_WATTS),
            "powerAssumptions": result.get("powerAssumptions"),
            "estimatedEnergy": result["estimatedEnergyKWh"],
            "estimatedCO2": result["estimatedCO2Grams"],
            "baselineCarbonIntensity": result.get("baselineCarbonIntensityGramsPerKWh"),
            "baselineEnergy": result.get("baselineEnergyKWh"),
            "baselineCo2": result.get("baselineCO2Grams"),
            "co2Saved": result["co2SavedGramsVsEarliest"],
            "co2ReductionPercent": result.get("co2ReductionPercent"),
            "delayMinutes": result.get("delayMinutes"),
            "costUsd": result.get("costUsd"),
            "baselineCostUsd": result.get("baselineCostUsd"),
            "optimizationObjective": result.get("optimizationObjective", "Carbon"),
            "optimizationMetadata": result.get("optimizationMetadata"),
            "regionalMetadata": result.get("regionalMetadata"),
            "status": "Scheduled",
            "priority": payload.get("priority", "Normal"),
            "createdAt": now_iso,
        })

        state_machine_arn = os.getenv("STATE_MACHINE_ARN", "").strip()
        execution_arn = None
        client = _get_step_functions_client(sfn_client)
        if client is not None and state_machine_arn:
            sfn_resp = client.start_execution(
                stateMachineArn=state_machine_arn,
                name=f"{saved_job['job_id']}-{int(time.time())}",
                input=json.dumps({
                    "jobId": saved_job["job_id"],
                    "selectedTimeUtc": result["selectedTimeUtc"],
                    "region": result["region"],
                }),
            )
            execution_arn = sfn_resp.get("executionArn")

        return build_response(201, {
            "success": True,
            "message": "Serverless workload scheduled successfully.",
            "data": {
                **result,
                "jobId": saved_job["job_id"],
                "savedJob": saved_job,
                "stepFunctionExecutionArn": execution_arn,
            },
        })
    except ValueError as exc:
        return build_response(400, {"success": False, "message": str(exc)})
    except Exception as exc:
        LOGGER.exception("Schedule handler error")
        return build_response(500, {"success": False, "error": str(exc)})


def jobs_handler(event, context, repo=None):
    """Lambda entrypoint for GET /api/jobs, GET /api/jobs/{id}, POST /api/jobs/{id}/cancel."""
    _ = context
    repo = repo or get_job_repository()
    path_params = event.get("pathParameters") or {}
    job_id = path_params.get("id")
    raw_path = event.get("rawPath") or event.get("path") or ""
    method = ((event.get("requestContext") or {}).get("http") or {}).get("method") or event.get("httpMethod", "GET")

    try:
        if job_id and raw_path.endswith("/cancel") and method.upper() == "POST":
            cancelled = repo.cancel_job(job_id)
            if cancelled is None:
                return build_response(404, {"success": False, "message": "Job not found"})
            return build_response(200, {"success": True, "data": cancelled})
        if job_id:
            job = repo.get_job(job_id)
            if job is None:
                return build_response(404, {"success": False, "message": "Job not found"})
            return build_response(200, {"success": True, "data": job})
        return build_response(200, {"success": True, "data": repo.get_all_jobs()})
    except Exception as exc:
        return build_response(500, {"success": False, "error": str(exc)})


def mark_running_handler(event, context, repo=None):
    """Step Functions state handler: transition job from Scheduled/Waiting to Running."""
    _ = context
    repo = repo or get_job_repository()
    job_id = event.get("job_id") or event.get("jobId")
    if not job_id:
        raise ValueError("job_id is required for mark_running_handler.")
    job = repo.get_job(job_id)
    if not job:
        raise ValueError(f"Job {job_id} not found.")
    updated = repo.update_job(job_id, {"status": "Running"})
    return {"status": "Running", "jobId": job_id, "job": updated}


def mark_failed_handler(event, context, repo=None):
    """Step Functions Catch handler: record Failed status and error details."""
    _ = context
    repo = repo or get_job_repository()
    job_id = event.get("job_id") or event.get("jobId")
    error_info = event.get("error") or event.get("errorInfo") or "Step Functions execution error"
    if not job_id:
        raise ValueError("job_id is required for mark_failed_handler.")
    updated = repo.update_job(job_id, {
        "status": "Failed",
        "execution_output": json.dumps({"error": error_info}),
    })
    return {"status": "Failed", "jobId": job_id, "job": updated}


def execute_handler(event, context, repo=None, now=None):
    """
    Lambda & Step Functions entrypoint for workload execution.
    Runs controlled workload into ephemeral /tmp output dir and persists state in repo.
    """
    _ = context
    repo = repo or get_job_repository()
    is_http = "requestContext" in event or "httpMethod" in event

    try:
        path_params = event.get("pathParameters") or {}
        job_id = path_params.get("id") or event.get("job_id") or event.get("jobId")
        if not job_id and event.get("body"):
            body = _parse_event_body(event)
            job_id = body.get("job_id") or body.get("jobId")

        if not job_id:
            if is_http:
                return build_response(400, {"success": False, "message": "job_id is required"})
            raise ValueError("job_id is required")

        job = repo.get_job(job_id)
        if not job:
            if is_http:
                return build_response(404, {"success": False, "message": "Job not found"})
            raise ValueError(f"Job {job_id} not found")

        if job.get("status") == "Completed":
            payload = {"success": True, "message": "Job is already completed.", "data": job}
            return build_response(200, payload) if is_http else payload

        exec_now = now or datetime.now(timezone.utc)
        due, scheduled_dt, reason = is_execution_due(job, now=exec_now)
        if not due:
            if is_http:
                return build_response(409, {"success": False, "message": reason})
            raise RuntimeError(reason)

        repo.update_job(job_id, {"status": "Running"})

        # Use /tmp in AWS Lambda (read-only /var/task)
        tmp_output_dir = Path("/tmp") / "carbon_scheduler_outputs" / str(job_id)
        tmp_output_dir.mkdir(parents=True, exist_ok=True)

        start_wall = time.perf_counter()
        job_type = job.get("type", "Data Processing")
        if "Machine Learning" in job_type or "ML" in job_type:
            workload_result = run_ml_training(output_dir=tmp_output_dir)
        elif "File" in job_type or "Backup" in job_type or "Report" in job_type:
            workload_result = run_file_processing(output_dir=tmp_output_dir)
        else:
            workload_result = run_data_processing(output_dir=tmp_output_dir)

        wall_clock_seconds = round(max(0.0001, time.perf_counter() - start_wall), 4)
        actual_runtime_minutes = round(wall_clock_seconds / 60.0, 6)

        est_runtime = job.get("estimated_runtime") or 30
        assumptions = resolve_power_assumptions(power_watts=job.get("power_watts"))
        carbon_intensity = job.get("carbon_intensity")
        raw_energy = calculate_energy_kwh(est_runtime, power_watts=assumptions["power_watts"], round_digits=None)
        est_energy = round(raw_energy, 6) if raw_energy is not None else None
        est_co2 = calculate_co2_grams(raw_energy, carbon_intensity)
        cost_usd = job.get("cost_usd")
        if cost_usd is None:
            cost_usd = calculate_serverless_cost(
                runtime_minutes=est_runtime,
                memory_gb=assumptions["memory_gb"],
                region=job.get("region", "CAISO_NORTH"),
            )

        completion_time = job.get("completion_time")
        if not completion_time and scheduled_dt is not None:
            completion_time = (scheduled_dt + timedelta(minutes=int(est_runtime))).isoformat()

        completed_at = (exec_now + timedelta(seconds=wall_clock_seconds)).isoformat()
        enriched_output = {
            **workload_result,
            "execution_mode": "Controlled Workload Execution (AWS Lambda Demonstration)",
            "estimated_runtime_minutes": est_runtime,
            "actual_wall_clock_seconds": wall_clock_seconds,
            "actual_runtime_minutes": actual_runtime_minutes,
            "estimated_energy_kwh": est_energy,
            "estimated_co2_grams": est_co2,
            "measured_energy_kwh": None,
            "measured_co2_grams": None,
        }

        updated_job = repo.update_job(job_id, {
            "status": "Completed",
            "actual_runtime": actual_runtime_minutes,
            "actual_runtime_seconds": wall_clock_seconds,
            "completion_time": completion_time,
            "completed_at": completed_at,
            "power_watts": assumptions["power_watts"],
            "estimated_energy": est_energy,
            "estimated_co2": est_co2,
            "cost_usd": cost_usd,
            "execution_output": json.dumps(enriched_output),
        })

        result_payload = {
            "success": True,
            "message": f"Workload {job_id} executed successfully.",
            "data": updated_job,
            "executionDurationSeconds": wall_clock_seconds,
        }
        return build_response(200, result_payload) if is_http else result_payload
    except Exception as exc:
        if is_http:
            return build_response(500, {"success": False, "error": str(exc)})
        raise


def carbon_sync_handler(event, context, cache_repo=None, forecast_fetcher=None):
    """
    EventBridge cron lambda: syncs 5-minute WattTime data into DynamoDB cache.
    """
    _ = event, context
    cache_repo = cache_repo or get_carbon_cache_repository()
    fetcher = forecast_fetcher or get_live_forecast
    regions_to_sync = [r.strip() for r in os.getenv("SYNC_REGIONS", "CAISO_NORTH").split(",") if r.strip()]

    synced = {}
    errors = {}
    for region_code in regions_to_sync:
        try:
            forecast = fetcher(region=region_code, horizon_hours=24)
            points = forecast.get("data", [])
            written = cache_repo.record_points(
                region=region_code,
                points=points,
                source=forecast.get("source", "WattTime API v3"),
            )
            synced[region_code] = written
        except Exception as exc:
            errors[region_code] = str(exc)

    status_code = 200 if synced else 502
    return {
        "statusCode": status_code,
        "synced": synced,
        "errors": errors,
    }


def analytics_handler(event, context, repo=None):
    """
    Lambda entrypoint for GET /api/analytics.
    Computes metrics strictly from persisted repository records (no hardcoded defaults).
    """
    _ = event, context
    repo = repo or get_job_repository()
    try:
        jobs = repo.get_all_jobs()
        total_jobs = len(jobs)
        completed_jobs = [j for j in jobs if j.get("status") == "Completed"]
        scheduled_jobs = [j for j in jobs if j.get("status") in ("Scheduled", "Waiting")]

        valid_savings = []
        valid_cost_pairs = []
        reduction_values = []
        delays = []

        for j in jobs:
            saved = j.get("co2_saved")
            base_co2 = j.get("baseline_co2")
            base_ci = j.get("baseline_carbon_intensity")
            if saved is not None and (base_co2 is not None or base_ci is not None):
                if not (base_co2 is not None and float(base_co2) == 0.0 and float(saved) > 0.0):
                    valid_savings.append(float(saved))

            pct = j.get("co2_reduction_percent")
            if pct is not None and base_co2 is not None and float(base_co2) > 0:
                reduction_values.append(float(pct))

            if j.get("delay_minutes") is not None:
                delays.append(int(j["delay_minutes"]))

            if j.get("cost_usd") is not None and j.get("baseline_cost_usd") is not None:
                valid_cost_pairs.append((float(j["baseline_cost_usd"]), float(j["cost_usd"])))

        total_co2_saved = sum(valid_savings)
        total_energy = sum(float(j["estimated_energy"]) for j in jobs if j.get("estimated_energy") is not None)
        total_cost = sum(float(j["cost_usd"]) for j in jobs if j.get("cost_usd") is not None)
        cost_saved = (
            sum(bc for bc, _ in valid_cost_pairs) - sum(c for _, c in valid_cost_pairs)
            if valid_cost_pairs
            else None
        )

        data = {
            "total_jobs": total_jobs,
            "completed_jobs": len(completed_jobs),
            "scheduled_jobs": len(scheduled_jobs),
            "co2_saved": round(total_co2_saved, 2),
            "co2_saved_kg": round(total_co2_saved / 1000.0, 3),
            "average_reduction": round(sum(reduction_values) / len(reduction_values), 1) if reduction_values else None,
            "average_delay": round(sum(delays) / len(delays), 1) if delays else None,
            "total_energy_kwh": round(total_energy, 3),
            "total_cost_usd": round(total_cost, 4),
            "total_cost_saved_usd": round(cost_saved, 4) if cost_saved is not None else None,
            "valid_comparisons_count": len(valid_savings),
            "supported_regions_count": len(SUPPORTED_REGIONS),
            "available_objectives": list(OBJECTIVE_WEIGHTS.keys()),
            "storage_backend": type(repo).__name__,
        }
        return build_response(200, {"success": True, "data": data})
    except Exception as exc:
        return build_response(500, {"success": False, "error": str(exc)})
