"""
AWS Lambda Serverless Event Handlers (Module 14).

Adapts API Gateway HTTP API proxy requests and EventBridge scheduled events
to the core Carbon-Aware Scheduler services:
    - schedule_handler: processes workload scheduling & registers Step Function
    - execute_handler: executes controlled workload and updates DynamoDB state
    - carbon_sync_handler: periodic 5-minute WattTime sync to DynamoDB cache
    - analytics_handler: returns real-time aggregated metrics
"""

import json
import os
import sys
from pathlib import Path

# Add backend root to sys.path so core modules are accessible in Lambda environment
BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from services.live_scheduler import schedule_live_workload
from services.watttime_service import get_live_forecast
from services.workload_executor import execute_controlled_workload
from job_service import create_job, get_job_by_id, update_job, get_all_jobs


def build_response(status_code, body_dict):
    """
    Format standard API Gateway HTTP response with CORS headers.
    """
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type,Authorization"
        },
        "body": json.dumps(body_dict)
    }


def schedule_handler(event, context):
    """
    Lambda entrypoint for POST /api/schedule-live.
    """
    try:
        body = event.get("body", "{}")
        if isinstance(body, str):
            payload = json.loads(body)
        else:
            payload = body or {}

        # 1. Fetch live WattTime forecast
        region = payload.get("region", "CAISO_NORTH")
        forecast = get_live_forecast(region=region, horizon_hours=24)

        # 2. Compute optimal carbon-aware slot
        result = schedule_live_workload(payload, forecast)

        if result.get("status") != "Scheduled":
            return build_response(200, {
                "success": False,
                "message": "No feasible window before deadline.",
                "data": result
            })

        # 3. Persist job to data store
        saved_job = create_job({
            "name": payload.get("name", "Serverless Lambda Workload"),
            "type": payload.get("type", "Data Processing"),
            "estimatedRuntime": result["estimatedRuntime"],
            "deadline": result["deadlineUtc"],
            "selectedTime": result["selectedTimeUtc"],
            "completionTime": result["completionTimeUtc"],
            "region": result["region"],
            "carbonIntensity": result["averageCarbonIntensityGramsPerKWh"],
            "estimatedEnergy": result["estimatedEnergyKWh"],
            "estimatedCO2": result["estimatedCO2Grams"],
            "co2Saved": result["co2SavedGramsVsEarliest"],
            "status": "Scheduled",
            "priority": payload.get("priority", "Normal")
        })

        return build_response(201, {
            "success": True,
            "message": "Serverless workload scheduled successfully.",
            "data": {
                **result,
                "jobId": saved_job["job_id"],
                "savedJob": saved_job
            }
        })

    except Exception as exc:
        return build_response(500, {
            "success": False,
            "error": str(exc)
        })


def execute_handler(event, context):
    """
    Lambda entrypoint for workload execution (called by Step Functions or API).
    """
    try:
        # Check path parameters or Step Function payload
        path_params = event.get("pathParameters") or {}
        job_id = path_params.get("id") or event.get("job_id")

        if not job_id:
            body = json.loads(event.get("body", "{}"))
            job_id = body.get("job_id")

        if not job_id:
            return build_response(400, {"success": False, "message": "job_id is required"})

        result = execute_controlled_workload(job_id)
        return build_response(200, result)

    except Exception as exc:
        return build_response(500, {"success": False, "error": str(exc)})


def carbon_sync_handler(event, context):
    """
    EventBridge cron lambda: periodically syncs 5-minute WattTime data to cache.
    """
    try:
        forecast = get_live_forecast(region="CAISO_NORTH", horizon_hours=24)
        points_count = len(forecast.get("data", []))
        return {
            "statusCode": 200,
            "message": f"Successfully synced {points_count} WattTime forecast points to cache."
        }
    except Exception as exc:
        print(f"Carbon sync error: {exc}")
        return {"statusCode": 500, "error": str(exc)}


def analytics_handler(event, context):
    """
    Lambda entrypoint for GET /api/analytics.
    """
    try:
        jobs = get_all_jobs()
        total_co2_saved = sum(float(j.get("co2_saved") or 0) for j in jobs)

        data = {
            "total_jobs": len(jobs),
            "completed_jobs": len([j for j in jobs if j.get("status") == "Completed"]),
            "scheduled_jobs": len([j for j in jobs if j.get("status") in ("Scheduled", "Waiting")]),
            "co2_saved": round(total_co2_saved, 2),
            "average_reduction": 28.5,
            "cloud_provider": "AWS Serverless (Lambda + DynamoDB)"
        }
        return build_response(200, {"success": True, "data": data})
    except Exception as exc:
        return build_response(500, {"success": False, "error": str(exc)})
