"""
Unified Persistence Layer supporting Local SQLite and AWS DynamoDB.

Allows core scheduling, job lifecycle, carbon cache, and analytics logic
to run against SQLite in local development/tests and DynamoDB in AWS Lambda
without local filesystem dependencies.
"""

import json
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import database
import job_service


def _to_dynamodb_safe(value):
    """Recursively convert floats to Decimal and strip None values for DynamoDB."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {
            k: _to_dynamodb_safe(v)
            for k, v in value.items()
            if v is not None
        }
    if isinstance(value, list):
        return [_to_dynamodb_safe(v) for v in value]
    return value


def _from_dynamodb_safe(value):
    """Recursively convert DynamoDB Decimal values back to float/int."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _from_dynamodb_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_dynamodb_safe(v) for v in value]
    return value


def _normalize_job_record(job_dict):
    """Ensure consistent snake_case + camelCase job representation."""
    if not job_dict:
        return None
    return job_service._format_job_row(job_dict)


class SQLiteJobRepository:
    """Local SQLite persistence adapter wrapping database/job_service."""

    def create_job(self, job):
        return job_service.create_job(job)

    def get_job(self, job_id):
        return job_service.get_job_by_id(job_id)

    def get_all_jobs(self):
        return job_service.get_all_jobs()

    def update_job(self, job_id, updates):
        return job_service.update_job(job_id, updates)

    def cancel_job(self, job_id):
        return job_service.cancel_job(job_id)


class DynamoDBJobRepository:
    """
    AWS DynamoDB persistence adapter for CarbonAwareWorkloadJobs.

    Table schema:
      - Partition Key: job_id (S)
      - GSI StatusIndex: status (S)
    """

    def __init__(self, table_name=None, dynamodb_resource=None):
        self.table_name = table_name or os.getenv("JOBS_TABLE", "CarbonAwareWorkloadJobs")
        if dynamodb_resource is None:
            import boto3
            region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "us-west-1"
            dynamodb_resource = boto3.resource("dynamodb", region_name=region)
        self.table = dynamodb_resource.Table(self.table_name)

    def create_job(self, job):
        job_id = job.get("job_id") or job.get("jobId") or f"JOB-{uuid.uuid4().hex[:8].upper()}"
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        status = job.get("status", "Scheduled")

        record = {
            "job_id": job_id,
            "name": job.get("name", job.get("job_name", "Unnamed Job")),
            "type": job.get("type", "Data Processing"),
            "estimated_runtime": int(job.get("estimatedRuntime", job.get("estimated_runtime", 30))),
            "actual_runtime": None if status != "Completed" else job.get("actualRuntime", job.get("actual_runtime")),
            "actual_runtime_seconds": None if status != "Completed" else job.get("actualRuntimeSeconds", job.get("actual_runtime_seconds")),
            "deadline": job.get("deadline", job.get("deadlineUtc", "")),
            "selected_time": job.get("selectedTime", job.get("selected_time", "")),
            "completion_time": job.get("completionTime", job.get("completion_time")),
            "region": job.get("selectedRegion", job.get("region", "")),
            "carbon_intensity": job.get("carbonIntensity", job.get("carbon_intensity")),
            "power_watts": job.get("powerWatts", job.get("power_watts")),
            "power_assumptions": job.get("powerAssumptions", job.get("power_assumptions")),
            "estimated_energy": job.get("estimatedEnergy", job.get("estimated_energy")),
            "estimated_co2": job.get("estimatedCO2", job.get("estimated_co2")),
            "co2_saved": job.get("co2Saved", job.get("co2_saved")),
            "baseline_carbon_intensity": job.get("baselineCarbonIntensity", job.get("baseline_carbon_intensity")),
            "baseline_energy": job.get("baselineEnergy", job.get("baseline_energy")),
            "baseline_co2": job.get("baselineCo2", job.get("baseline_co2")),
            "baseline_cost_usd": job.get("baselineCostUsd", job.get("baseline_cost_usd")),
            "cost_usd": job.get("costUsd", job.get("cost_usd")),
            "co2_reduction_percent": job.get("co2ReductionPercent", job.get("co2_reduction_percent")),
            "delay_minutes": job.get("delayMinutes", job.get("delay_minutes")),
            "status": status,
            "priority": job.get("priority", "Normal"),
            "optimization_objective": job.get("optimizationObjective", job.get("optimization_objective", "Carbon")),
            "optimization_metadata": job.get("optimizationMetadata", job.get("optimization_metadata")),
            "regional_metadata": job.get("regionalMetadata", job.get("regional_metadata")),
            "execution_output": job.get("executionOutput", job.get("execution_output")),
            "created_at": job.get("createdAt", job.get("created_at", now_iso)),
            "completed_at": None if status != "Completed" else job.get("completedAt", job.get("completed_at")),
        }

        self.table.put_item(Item=_to_dynamodb_safe(record))
        return _normalize_job_record(record)

    def get_job(self, job_id):
        resp = self.table.get_item(Key={"job_id": job_id})
        item = resp.get("Item")
        if not item:
            return None
        return _normalize_job_record(_from_dynamodb_safe(item))

    def get_all_jobs(self):
        items = []
        resp = self.table.scan()
        items.extend(resp.get("Items", []))
        while "LastEvaluatedKey" in resp:
            resp = self.table.scan(ExclusiveStartKey=resp["LastEvaluatedKey"])
            items.extend(resp.get("Items", []))
        normalized = [_normalize_job_record(_from_dynamodb_safe(i)) for i in items]
        normalized.sort(key=lambda j: str(j.get("created_at") or ""), reverse=True)
        return normalized

    def update_job(self, job_id, updates):
        existing = self.get_job(job_id)
        if existing is None:
            return None

        merged = dict(existing)
        alias_map = {
            "actualRuntime": "actual_runtime",
            "actualRuntimeSeconds": "actual_runtime_seconds",
            "selectedTime": "selected_time",
            "completionTime": "completion_time",
            "selectedRegion": "region",
            "carbonIntensity": "carbon_intensity",
            "powerWatts": "power_watts",
            "powerAssumptions": "power_assumptions",
            "estimatedEnergy": "estimated_energy",
            "estimatedCO2": "estimated_co2",
            "co2Saved": "co2_saved",
            "baselineCarbonIntensity": "baseline_carbon_intensity",
            "baselineEnergy": "baseline_energy",
            "baselineCo2": "baseline_co2",
            "baselineCostUsd": "baseline_cost_usd",
            "costUsd": "cost_usd",
            "co2ReductionPercent": "co2_reduction_percent",
            "delayMinutes": "delay_minutes",
            "optimizationObjective": "optimization_objective",
            "optimizationMetadata": "optimization_metadata",
            "regionalMetadata": "regional_metadata",
            "executionOutput": "execution_output",
            "completedAt": "completed_at",
        }
        for key, val in updates.items():
            canonical_key = alias_map.get(key, key)
            merged[canonical_key] = val

        # Strip duplicated camelCase keys before writing to DynamoDB item
        canonical_fields = {
            "job_id", "name", "type", "estimated_runtime", "actual_runtime",
            "actual_runtime_seconds", "deadline", "selected_time", "completion_time",
            "region", "carbon_intensity", "power_watts", "power_assumptions",
            "estimated_energy", "estimated_co2", "co2_saved",
            "baseline_carbon_intensity", "baseline_energy", "baseline_co2",
            "baseline_cost_usd", "cost_usd", "co2_reduction_percent", "delay_minutes",
            "status", "priority", "optimization_objective", "optimization_metadata",
            "regional_metadata", "execution_output", "created_at", "completed_at",
        }
        clean_item = {k: v for k, v in merged.items() if k in canonical_fields}
        self.table.put_item(Item=_to_dynamodb_safe(clean_item))
        return _normalize_job_record(clean_item)

    def cancel_job(self, job_id):
        job = self.get_job(job_id)
        if not job:
            return None
        if job.get("status") in ("Completed", "Cancelled"):
            return job
        return self.update_job(job_id, {"status": "Cancelled"})


class SQLiteCarbonCacheRepository:
    """Local SQLite carbon cache adapter."""

    def record_points(self, region, points, source="WattTime API v3"):
        count = 0
        for pt in points:
            ok = database.record_carbon_data(
                timestamp=pt["time"],
                region=region,
                carbon_intensity=pt["carbonIntensity"],
                source=source,
            )
            if ok:
                count += 1
        return count


class DynamoDBCarbonCacheRepository:
    """
    AWS DynamoDB carbon cache adapter for CarbonForecastCache.

    Table schema:
      - Partition Key: region (S)
      - Sort Key: timestamp (S)
      - TTL attribute: ttl (N)
    """

    def __init__(self, table_name=None, dynamodb_resource=None, ttl_seconds=7 * 86400):
        self.table_name = table_name or os.getenv("CARBON_CACHE_TABLE", "CarbonForecastCache")
        self.ttl_seconds = ttl_seconds
        if dynamodb_resource is None:
            import boto3
            region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "us-west-1"
            dynamodb_resource = boto3.resource("dynamodb", region_name=region)
        self.table = dynamodb_resource.Table(self.table_name)

    def record_points(self, region, points, source="WattTime API v3"):
        now_epoch = int(datetime.now(timezone.utc).timestamp())
        ttl_val = now_epoch + self.ttl_seconds
        with self.table.batch_writer() as batch:
            for pt in points:
                item = _to_dynamodb_safe({
                    "region": region,
                    "timestamp": pt["time"],
                    "carbon_intensity": pt["carbonIntensity"],
                    "source": source,
                    "ttl": ttl_val,
                    "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                })
                batch.put_item(Item=item)
        return len(points)


def use_dynamodb_backend():
    """Return True when running in DynamoDB cloud persistence mode."""
    backend = os.getenv("STORAGE_BACKEND", "").strip().lower()
    if backend == "dynamodb":
        return True
    if backend == "sqlite":
        return False
    return bool(os.getenv("AWS_LAMBDA_FUNCTION_NAME") and os.getenv("JOBS_TABLE"))


def get_job_repository(dynamodb_resource=None):
    if use_dynamodb_backend() or dynamodb_resource is not None:
        return DynamoDBJobRepository(dynamodb_resource=dynamodb_resource)
    return SQLiteJobRepository()


def get_carbon_cache_repository(dynamodb_resource=None):
    if use_dynamodb_backend() or dynamodb_resource is not None:
        return DynamoDBCarbonCacheRepository(dynamodb_resource=dynamodb_resource)
    return SQLiteCarbonCacheRepository()
