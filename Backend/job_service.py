import json
from config import DEFAULT_WORKLOAD_POWER_WATTS
from database import get_db_connection


VALID_TRANSITIONS = {
    "Submitted": {"Submitted", "Scheduled", "Waiting", "Running", "Failed", "Cancelled", "Not Scheduled", "Completed"},
    "Pending": {"Pending", "Submitted", "Scheduled", "Waiting", "Running", "Failed", "Cancelled", "Not Scheduled", "Completed"},
    "Scheduled": {"Scheduled", "Waiting", "Running", "Failed", "Completed", "Cancelled", "Not Scheduled"},
    "Waiting": {"Waiting", "Running", "Cancelled", "Failed", "Completed"},
    "Running": {"Running", "Completed", "Failed"},
    "Completed": {"Completed"},
    "Failed": {"Failed", "Pending", "Scheduled", "Waiting"},
    "Cancelled": {"Cancelled"},
    "Not Scheduled": {"Not Scheduled", "Scheduled", "Pending"},
}

NON_COMPLETED_STATUSES = {
    "Submitted",
    "Pending",
    "Scheduled",
    "Waiting",
    "Running",
    "Not Scheduled",
    "Cancelled",
    "Failed",
}


STATUS_KEY_MAP = {key.lower(): key for key in VALID_TRANSITIONS}


def _normalize_status(status):
    """Normalize a status string to its canonical VALID_TRANSITIONS key."""
    if not isinstance(status, str):
        return status
    cleaned = " ".join(status.strip().split()).lower()
    return STATUS_KEY_MAP.get(cleaned, status.strip())


def validate_status_transition(current_status, new_status):
    """
    Check if a status transition is permitted by the execution lifecycle.
    Supports case-insensitive comparison across multi-word lifecycle states
    such as 'Not Scheduled'.
    """
    curr = _normalize_status(current_status)
    tgt = _normalize_status(new_status)

    if curr == tgt and curr in VALID_TRANSITIONS:
        return True

    allowed = VALID_TRANSITIONS.get(curr, set())
    return tgt in allowed


def _pick(mapping, *keys, default=None):
    """Return the first non-None value from mapping for any of keys."""
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return default


def _pick_update(mapping, existing, col_name, *keys):
    """
    For partial updates: if any alias key is explicitly present in mapping,
    use its value (allowing explicit None); otherwise keep existing[col_name].
    """
    for key in keys:
        if key in mapping:
            return mapping[key]
    if col_name in existing.keys():
        return existing[col_name]
    return None


def _parse_json_field(value):
    if value is None or not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except Exception:
        return value


def _serialize_json_field(value):
    if value is None or isinstance(value, str):
        return value
    return json.dumps(value)


def _format_job_row(row):
    """
    Return a job dictionary with synchronized snake_case and camelCase keys.
    """
    if row is None:
        return None

    d = dict(row)

    d["jobId"] = d.get("job_id")
    d["estimatedRuntime"] = d.get("estimated_runtime")
    d["actualRuntime"] = d.get("actual_runtime")
    d["actualRuntimeSeconds"] = d.get("actual_runtime_seconds")

    d["selectedTime"] = d.get("selected_time")
    d["completionTime"] = d.get("completion_time")
    d["selectedRegion"] = d.get("region")

    d["carbonIntensity"] = d.get("carbon_intensity")
    d["powerWatts"] = d.get("power_watts")
    d["powerAssumptions"] = _parse_json_field(d.get("power_assumptions"))
    d["estimatedEnergy"] = d.get("estimated_energy")
    d["estimatedCO2"] = d.get("estimated_co2")
    d["co2Saved"] = d.get("co2_saved")

    d["baselineCarbonIntensity"] = d.get("baseline_carbon_intensity")
    d["baselineEnergy"] = d.get("baseline_energy")
    d["baselineCo2"] = d.get("baseline_co2")
    d["baselineCostUsd"] = d.get("baseline_cost_usd")
    d["costUsd"] = d.get("cost_usd")
    d["co2ReductionPercent"] = d.get("co2_reduction_percent")
    d["delayMinutes"] = d.get("delay_minutes")

    d["optimizationObjective"] = d.get("optimization_objective")
    d["optimizationMetadata"] = _parse_json_field(d.get("optimization_metadata"))
    d["regionalMetadata"] = _parse_json_field(d.get("regional_metadata"))
    d["executionOutput"] = d.get("execution_output")

    d["fileName"] = d.get("file_name")
    d["storedFileName"] = d.get("stored_file_name")
    d["fileSizeBytes"] = d.get("file_size_bytes")
    d["fileType"] = d.get("file_type")

    d["createdAt"] = d.get("created_at")
    d["completedAt"] = d.get("completed_at")

    return d


def generate_job_id():
    """
    Generate the next job ID in the format JOB-1001, JOB-1002, etc.
    """

    connection = get_db_connection()

    row = connection.execute("""
        SELECT job_id
        FROM jobs
        ORDER BY id DESC
        LIMIT 1
    """).fetchone()

    connection.close()

    if row is None:
        return "JOB-1001"

    try:
        last_number = int(row["job_id"].split("-")[1])
        return f"JOB-{last_number + 1}"
    except (ValueError, IndexError):
        return "JOB-1001"


def create_job(job):
    """
    Save a scheduled job into the database without inventing zero defaults
    for missing measurements.
    """

    job_id = generate_job_id()
    status = _pick(job, "status", default="Scheduled")

    # Enforce lifecycle invariant: non-completed jobs must not carry completed_at
    if status != "Completed":
        completed_at = None
        actual_runtime = None
        actual_runtime_seconds = None
    else:
        completed_at = _pick(job, "completedAt", "completed_at")
        actual_runtime = _pick(job, "actualRuntime", "actual_runtime")
        actual_runtime_seconds = _pick(job, "actualRuntimeSeconds", "actual_runtime_seconds")

    connection = get_db_connection()

    connection.execute("""
        INSERT INTO jobs (
            job_id,
            name,
            type,
            estimated_runtime,
            actual_runtime,
            actual_runtime_seconds,
            deadline,
            selected_time,
            completion_time,
            region,
            carbon_intensity,
            power_watts,
            power_assumptions,
            estimated_energy,
            estimated_co2,
            co2_saved,
            baseline_carbon_intensity,
            baseline_energy,
            baseline_co2,
            baseline_cost_usd,
            cost_usd,
            co2_reduction_percent,
            delay_minutes,
            status,
            priority,
            file_name,
            stored_file_name,
            file_size_bytes,
            file_type,
            optimization_objective,
            optimization_metadata,
            regional_metadata,
            execution_output,
            created_at,
            completed_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        job_id,
        _pick(job, "name", "job_name", default="Unnamed Job"),
        _pick(job, "type", default="Data Processing"),
        _pick(job, "estimatedRuntime", "estimated_runtime", default=30),
        actual_runtime,
        actual_runtime_seconds,
        _pick(job, "deadline", "deadlineUtc", default="18:00"),
        _pick(job, "selectedTime", "selected_time", default=""),
        _pick(job, "completionTime", "completion_time"),
        _pick(job, "selectedRegion", "region", default=""),
        _pick(job, "carbonIntensity", "carbon_intensity"),
        _pick(job, "powerWatts", "power_watts", default=DEFAULT_WORKLOAD_POWER_WATTS),
        _serialize_json_field(_pick(job, "powerAssumptions", "power_assumptions")),
        _pick(job, "estimatedEnergy", "estimated_energy"),
        _pick(job, "estimatedCO2", "estimated_co2"),
        _pick(job, "co2Saved", "co2_saved"),
        _pick(job, "baselineCarbonIntensity", "baseline_carbon_intensity"),
        _pick(job, "baselineEnergy", "baseline_energy"),
        _pick(job, "baselineCo2", "baseline_co2"),
        _pick(job, "baselineCostUsd", "baseline_cost_usd"),
        _pick(job, "costUsd", "cost_usd"),
        _pick(job, "co2ReductionPercent", "co2_reduction_percent"),
        _pick(job, "delayMinutes", "delay_minutes"),
        status,
        _pick(job, "priority", default="Normal"),
        _pick(job, "fileName", "file_name"),
        _pick(job, "storedFileName", "stored_file_name"),
        _pick(job, "fileSizeBytes", "file_size_bytes"),
        _pick(job, "fileType", "file_type"),
        _pick(job, "optimizationObjective", "optimization_objective", default="Carbon"),
        _serialize_json_field(_pick(job, "optimizationMetadata", "optimization_metadata")),
        _serialize_json_field(_pick(job, "regionalMetadata", "regional_metadata")),
        _pick(job, "executionOutput", "execution_output"),
        _pick(job, "createdAt", "created_at", default=""),
        completed_at
    ))

    connection.commit()
    connection.close()

    return get_job_by_id(job_id)


def get_all_jobs():
    """
    Return all jobs from the database.
    """

    connection = get_db_connection()

    rows = connection.execute("""
        SELECT *
        FROM jobs
        ORDER BY id DESC
    """).fetchall()

    connection.close()

    return [_format_job_row(row) for row in rows]


def get_job_by_id(job_id):
    """
    Return one job using its job ID.
    """

    connection = get_db_connection()

    row = connection.execute("""
        SELECT *
        FROM jobs
        WHERE job_id = ?
    """, (job_id,)).fetchone()

    connection.close()

    return _format_job_row(row)


def update_job(job_id, job):
    """
    Update an existing job without overwriting preserved metrics with stale defaults.
    """

    connection = get_db_connection()

    existing = connection.execute("""
        SELECT *
        FROM jobs
        WHERE job_id = ?
    """, (job_id,)).fetchone()

    if existing is None:
        connection.close()
        return None

    new_status = _pick_update(job, existing, "status", "status")
    completed_at = _pick_update(job, existing, "completed_at", "completedAt", "completed_at")
    actual_runtime = _pick_update(job, existing, "actual_runtime", "actualRuntime", "actual_runtime")
    actual_runtime_seconds = _pick_update(
        job, existing, "actual_runtime_seconds", "actualRuntimeSeconds", "actual_runtime_seconds"
    )

    if new_status in ("Submitted", "Pending", "Scheduled", "Waiting"):
        completed_at = None
        actual_runtime = None
        actual_runtime_seconds = None

    connection.execute("""
        UPDATE jobs
        SET
            name = ?,
            type = ?,
            estimated_runtime = ?,
            actual_runtime = ?,
            actual_runtime_seconds = ?,
            deadline = ?,
            selected_time = ?,
            completion_time = ?,
            region = ?,
            carbon_intensity = ?,
            power_watts = ?,
            power_assumptions = ?,
            estimated_energy = ?,
            estimated_co2 = ?,
            co2_saved = ?,
            baseline_carbon_intensity = ?,
            baseline_energy = ?,
            baseline_co2 = ?,
            baseline_cost_usd = ?,
            cost_usd = ?,
            co2_reduction_percent = ?,
            delay_minutes = ?,
            status = ?,
            priority = ?,
            file_name = ?,
            stored_file_name = ?,
            file_size_bytes = ?,
            file_type = ?,
            optimization_objective = ?,
            optimization_metadata = ?,
            regional_metadata = ?,
            execution_output = ?,
            completed_at = ?
        WHERE job_id = ?
    """, (
        _pick_update(job, existing, "name", "name", "job_name"),
        _pick_update(job, existing, "type", "type"),
        _pick_update(job, existing, "estimated_runtime", "estimatedRuntime", "estimated_runtime"),
        actual_runtime,
        actual_runtime_seconds,
        _pick_update(job, existing, "deadline", "deadline", "deadlineUtc"),
        _pick_update(job, existing, "selected_time", "selectedTime", "selected_time"),
        _pick_update(job, existing, "completion_time", "completionTime", "completion_time"),
        _pick_update(job, existing, "region", "selectedRegion", "region"),
        _pick_update(job, existing, "carbon_intensity", "carbonIntensity", "carbon_intensity"),
        _pick_update(job, existing, "power_watts", "powerWatts", "power_watts"),
        _serialize_json_field(_pick_update(
            job, existing, "power_assumptions", "powerAssumptions", "power_assumptions"
        )),
        _pick_update(job, existing, "estimated_energy", "estimatedEnergy", "estimated_energy"),
        _pick_update(job, existing, "estimated_co2", "estimatedCO2", "estimated_co2"),
        _pick_update(job, existing, "co2_saved", "co2Saved", "co2_saved"),
        _pick_update(
            job, existing, "baseline_carbon_intensity",
            "baselineCarbonIntensity", "baseline_carbon_intensity"
        ),
        _pick_update(job, existing, "baseline_energy", "baselineEnergy", "baseline_energy"),
        _pick_update(job, existing, "baseline_co2", "baselineCo2", "baseline_co2"),
        _pick_update(job, existing, "baseline_cost_usd", "baselineCostUsd", "baseline_cost_usd"),
        _pick_update(job, existing, "cost_usd", "costUsd", "cost_usd"),
        _pick_update(
            job, existing, "co2_reduction_percent",
            "co2ReductionPercent", "co2_reduction_percent"
        ),
        _pick_update(job, existing, "delay_minutes", "delayMinutes", "delay_minutes"),
        new_status,
        _pick_update(job, existing, "priority", "priority"),
        _pick_update(job, existing, "file_name", "fileName", "file_name"),
        _pick_update(job, existing, "stored_file_name", "storedFileName", "stored_file_name"),
        _pick_update(job, existing, "file_size_bytes", "fileSizeBytes", "file_size_bytes"),
        _pick_update(job, existing, "file_type", "fileType", "file_type"),
        _pick_update(
            job, existing, "optimization_objective",
            "optimizationObjective", "optimization_objective"
        ),
        _serialize_json_field(_pick_update(
            job, existing, "optimization_metadata",
            "optimizationMetadata", "optimization_metadata"
        )),
        _serialize_json_field(_pick_update(
            job, existing, "regional_metadata",
            "regionalMetadata", "regional_metadata"
        )),
        _pick_update(job, existing, "execution_output", "executionOutput", "execution_output"),
        completed_at,
        job_id
    ))

    connection.commit()
    connection.close()

    return get_job_by_id(job_id)


def cancel_job(job_id):
    """
    Cancel a pending, scheduled, or waiting job.
    """
    job = get_job_by_id(job_id)
    if not job:
        return None
    if job.get("status") in ("Completed", "Cancelled"):
        return job
    return update_job(job_id, {"status": "Cancelled"})


def delete_job(job_id):
    """
    Delete a job from the database.
    """

    connection = get_db_connection()

    cursor = connection.execute("""
        DELETE FROM jobs
        WHERE job_id = ?
    """, (job_id,))

    connection.commit()
    connection.close()

    return cursor.rowcount > 0
