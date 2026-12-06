"""
Analytics, History & Regional APIs (Module 13).

Provides system-wide metrics computed strictly from real database records:
    - Total workloads, completed workloads
    - Aggregated CO2 saved (grams and kg)
    - Average percentage emission reduction (across jobs with valid positive baseline CO2)
    - Average scheduling delay (minutes, across jobs with recorded delay)
    - Total energy consumption (kWh)
    - Total cost and savings (USD)
    - Historical carbon database query
    - Multi-region & Multi-objective endpoints
"""

from datetime import datetime
from math import isfinite
from flask import Blueprint, jsonify, request
from database import get_db_connection, get_carbon_history, get_settings, update_settings
from config import SUPPORTED_REGIONS, OBJECTIVE_WEIGHTS, normalize_objective_name
from job_service import create_job
from services.multi_region_scheduler import schedule_multi_region, resolve_region_id, REGION_PROFILES
from services.multi_objective_scheduler import schedule_multi_objective
from services.watttime_service import get_live_forecast
from services.carbon_service import get_carbon_forecast

analytics_bp = Blueprint("analytics", __name__)


@analytics_bp.route("/analytics", methods=["GET"])
def get_analytics():
    """
    Calculate and return comprehensive carbon and scheduling analytics
    without fabricating synthetic defaults when baseline data is absent.
    """
    try:
        conn = get_db_connection()
        jobs = conn.execute("SELECT * FROM jobs").fetchall()
        conn.close()

        total_jobs = len(jobs)
        completed_jobs = [j for j in jobs if j["status"] == "Completed"]
        scheduled_jobs = [j for j in jobs if j["status"] in ("Scheduled", "Waiting")]

        # Sum valid non-null savings (preserving signed net savings including negative deltas),
        # excluding jobs without valid baseline comparison data.
        valid_savings = []
        valid_cost_pairs = []
        for j in jobs:
            saved = j["co2_saved"]
            base_co2 = j["baseline_co2"] if "baseline_co2" in j.keys() else None
            base_ci = j["baseline_carbon_intensity"] if "baseline_carbon_intensity" in j.keys() else None
            if saved is None:
                continue
            if base_co2 is None and base_ci is None:
                continue
            if base_co2 is not None and float(base_co2) == 0.0 and float(saved) > 0.0:
                continue
            valid_savings.append(float(saved))

        for j in jobs:
            c = j["cost_usd"]
            bc = j["baseline_cost_usd"]
            if c is not None and bc is not None:
                valid_cost_pairs.append((float(bc), float(c)))

        total_co2_saved = sum(valid_savings)
        total_energy = sum(float(j["estimated_energy"]) for j in jobs if j["estimated_energy"] is not None)
        total_cost = sum(float(j["cost_usd"]) for j in jobs if j["cost_usd"] is not None)
        total_baseline_cost = sum(bc for bc, _ in valid_cost_pairs)
        total_paired_cost = sum(c for _, c in valid_cost_pairs)
        cost_saved = (total_baseline_cost - total_paired_cost) if valid_cost_pairs else None

        # Average reduction percentage across jobs with valid positive baseline data
        reduction_values = []
        for j in jobs:
            pct = j["co2_reduction_percent"]
            base_co2 = j["baseline_co2"]
            if pct is not None and base_co2 is not None and float(base_co2) > 0:
                reduction_values.append(float(pct))

        avg_reduction = (
            round(sum(reduction_values) / len(reduction_values), 1)
            if reduction_values
            else None
        )

        delays = [
            int(j["delay_minutes"])
            for j in jobs
            if j["delay_minutes"] is not None
        ]
        avg_delay = (
            round(sum(delays) / len(delays), 1)
            if delays
            else None
        )

        return jsonify({
            "success": True,
            "data": {
                "total_jobs": total_jobs,
                "completed_jobs": len(completed_jobs),
                "scheduled_jobs": len(scheduled_jobs),
                "co2_saved": round(total_co2_saved, 2),
                "co2_saved_kg": round(total_co2_saved / 1000.0, 3),
                "average_reduction": avg_reduction,
                "average_delay": avg_delay,
                "total_energy_kwh": round(total_energy, 3),
                "total_cost_usd": round(total_cost, 4),
                "total_cost_saved_usd": round(cost_saved, 4) if cost_saved is not None else None,
                "valid_comparisons_count": len(valid_savings),
                "supported_regions_count": len(SUPPORTED_REGIONS),
                "available_objectives": list(OBJECTIVE_WEIGHTS.keys()),
                "metrics_basis": "estimated_model_comparisons",
            }
        }), 200

    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


@analytics_bp.route("/carbon/history", methods=["GET"])
def get_historical_carbon():
    """
    Retrieve historical carbon records recorded in SQLite (Module 4 & 13).
    """
    try:
        region = request.args.get("region")
        limit = int(request.args.get("limit", 100))
        records = get_carbon_history(region=region, limit=limit)

        return jsonify({
            "success": True,
            "count": len(records),
            "region": region or "All",
            "data": records
        }), 200

    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


@analytics_bp.route("/jobs/history", methods=["GET"])
def get_jobs_history():
    """
    Retrieve finished workloads with baseline and execution metrics.
    """
    try:
        conn = get_db_connection()
        rows = conn.execute(
            """SELECT * FROM jobs
               WHERE status = 'Completed'
               ORDER BY id DESC"""
        ).fetchall()
        conn.close()

        from job_service import _format_job_row
        return jsonify({
            "success": True,
            "count": len(rows),
            "data": [_format_job_row(r) for r in rows]
        }), 200

    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


@analytics_bp.route("/regions", methods=["GET"])
def get_regions():
    """
    Return all supported cloud and electricity grid regions with telemetry profiles.
    """
    regions_list = []
    for reg_id, info in SUPPORTED_REGIONS.items():
        regions_list.append({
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
        })

    return jsonify({
        "success": True,
        "data": regions_list
    }), 200


@analytics_bp.route("/schedule-multi-region", methods=["POST"])
def multi_region_schedule():
    """
    Evaluate and schedule workload across multiple regions (Module 11)
    using live WattTime forecasts (or explicit regionalForecasts in tests).
    Optionally persists the resulting scheduled job when persist=True.
    """
    try:
        job_data = request.get_json(silent=True) or {}
        candidate_regions = job_data.get("candidateRegions")
        data_size_gb = float(job_data.get("dataSizeGb", 0.0))
        regional_forecasts = job_data.get("regionalForecasts")
        persist = bool(job_data.get("persist", job_data.get("saveJob", False)))

        result = schedule_multi_region(
            job=job_data,
            candidate_regions=candidate_regions,
            data_size_gb=data_size_gb,
            forecast_fetcher=get_live_forecast,
            regional_forecasts=regional_forecasts,
        )

        if result.get("status") == "Unavailable":
            return jsonify({
                "success": False,
                "message": result.get("reason", "Regional forecasts unavailable."),
                "data": result,
            }), 502

        if result.get("status") != "Scheduled":
            return jsonify({
                "success": False,
                "message": result.get("reason", "No feasible window across evaluated regions."),
                "data": result,
            }), 200

        if persist:
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            saved_job = create_job({
                "name": job_data.get("name", "Multi-Region Workload"),
                "type": job_data.get("type", "Data Processing"),
                "estimatedRuntime": result["estimatedRuntime"],
                "deadline": result["deadlineUtc"],
                "selectedTime": result["selectedTimeUtc"],
                "completionTime": result["completionTimeUtc"],
                "selectedRegion": result["region"],
                "carbonIntensity": result["averageCarbonIntensityGramsPerKWh"],
                "powerWatts": result["powerWatts"],
                "powerAssumptions": result.get("powerAssumptions"),
                "estimatedEnergy": result["estimatedEnergyKWh"],
                "estimatedCO2": result["estimatedCO2Grams"],
                "baselineCarbonIntensity": result.get("baselineCarbonIntensityGramsPerKWh"),
                "baselineEnergy": result.get("baselineEnergyKWh"),
                "baselineCo2": result.get("baselineCO2Grams"),
                "co2Saved": result.get("co2SavedGramsVsEarliest"),
                "co2ReductionPercent": result.get("co2ReductionPercent"),
                "delayMinutes": result.get("delayMinutes"),
                "costUsd": result.get("costUsd"),
                "baselineCostUsd": result.get("baselineCostUsd"),
                "optimizationObjective": result.get("optimizationObjective", "Carbon"),
                "optimizationMetadata": result.get("optimizationMetadata"),
                "regionalMetadata": result.get("regionalMetadata"),
                "status": "Scheduled",
                "priority": job_data.get("priority", "Normal"),
                "createdAt": now,
            })
            result["jobId"] = saved_job["job_id"]
            result["saved"] = True
            result["savedJob"] = saved_job

        return jsonify({
            "success": True,
            "data": result
        }), 200

    except ValueError as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 400

    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


@analytics_bp.route("/schedule-multi-objective", methods=["POST"])
def multi_objective_schedule():
    """
    Schedule workload balancing carbon, cost, and delay (Module 12).
    Uses live WattTime forecast unless an explicit forecast payload is supplied
    for controlled testing. Never silently substitutes static mock data.
    """
    try:
        job_data = request.get_json(silent=True) or {}
        objective = job_data.get("optimizationObjective", "Balanced")
        region = job_data.get("region") or job_data.get("preferredRegion") or "CAISO_NORTH"

        explicit_forecast = job_data.get("forecastData")
        if explicit_forecast is not None:
            forecast_payload = explicit_forecast
            enforce_future = bool(job_data.get("enforceFuture", False))
        else:
            forecast_payload = get_live_forecast(region=region, horizon_hours=24)
            enforce_future = True

        result = schedule_multi_objective(
            job=job_data,
            forecast_data=forecast_payload,
            objective=objective,
            enforce_future=enforce_future,
        )

        if result.get("status") != "Scheduled":
            return jsonify({
                "success": False,
                "message": result.get("reason", "No feasible window found."),
                "data": result,
            }), 200

        return jsonify({
            "success": True,
            "data": result
        }), 200

    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 502


@analytics_bp.route("/settings", methods=["GET"])
def fetch_settings():
    """Retrieve persistent scheduler configuration."""
    try:
        return jsonify({
            "success": True,
            "data": get_settings(),
        }), 200
    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e),
        }), 500


@analytics_bp.route("/settings", methods=["PUT", "POST"])
def save_settings():
    """Validate and persist scheduler configuration."""
    try:
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return jsonify({
                "success": False,
                "message": "Settings payload must be a JSON object.",
            }), 400

        cleaned = {}

        if "defaultRegion" in payload:
            resolved = resolve_region_id(payload["defaultRegion"])
            if not resolved:
                return jsonify({
                    "success": False,
                    "message": "defaultRegion must be a valid supported region identifier.",
                }), 400
            cleaned["defaultRegion"] = resolved

        if "carbonAware" in payload:
            cleaned["carbonAware"] = bool(payload["carbonAware"])
        elif "carbonAwareEnabled" in payload:
            cleaned["carbonAware"] = bool(payload["carbonAwareEnabled"])

        if "allowRegionChange" in payload:
            cleaned["allowRegionChange"] = bool(payload["allowRegionChange"])
        elif "allowAutoRegionFallback" in payload:
            cleaned["allowRegionChange"] = bool(payload["allowAutoRegionFallback"])

        if "optimizationObjective" in payload:
            cleaned["optimizationObjective"] = normalize_objective_name(payload["optimizationObjective"])

        if "runtimeSafetyMargin" in payload:
            cleaned["runtimeSafetyMargin"] = str(payload["runtimeSafetyMargin"])

        for key in ("cpuCores", "memoryGb"):
            if key in payload:
                try:
                    val = float(payload[key])
                    if not isfinite(val) or val <= 0 or val > 128:
                        raise ValueError
                    cleaned[key] = val
                except (TypeError, ValueError):
                    return jsonify({
                        "success": False,
                        "message": f"{key} must be a positive number between 0 and 128.",
                    }), 400

        updated = update_settings(cleaned)
        return jsonify({
            "success": True,
            "message": "Scheduler settings saved to database.",
            "data": updated,
        }), 200
    except ValueError as e:
        return jsonify({
            "success": False,
            "message": str(e),
        }), 400
    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e),
        }), 500
