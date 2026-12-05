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

from flask import Blueprint, jsonify, request
from database import get_db_connection, get_carbon_history
from services.multi_region_scheduler import schedule_multi_region, REGION_PROFILES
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

        # Sum valid non-null savings, excluding jobs whose baseline CO2 is explicitly 0
        valid_savings = []
        for j in jobs:
            saved = j["co2_saved"]
            base_co2 = j["baseline_co2"] if "baseline_co2" in j.keys() else None
            if saved is None:
                continue
            if base_co2 is not None and float(base_co2) <= 0 and "baseline_carbon_intensity" in j.keys() and j["baseline_carbon_intensity"] is not None:
                continue
            valid_savings.append(max(0.0, float(saved)))

        total_co2_saved = sum(valid_savings)
        total_energy = sum(float(j["estimated_energy"]) for j in jobs if j["estimated_energy"] is not None)
        total_cost = sum(float(j["cost_usd"]) for j in jobs if j["cost_usd"] is not None)
        total_baseline_cost = sum(float(j["baseline_cost_usd"]) for j in jobs if j["baseline_cost_usd"] is not None)
        cost_saved = max(0.0, total_baseline_cost - total_cost) if total_baseline_cost > 0 else None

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
    for reg_id, info in REGION_PROFILES.items():
        regions_list.append({
            "id": reg_id,
            "name": info["name"],
            "cloud_region": info["cloud_region"],
            "latency_ms": info["latency_ms"],
            "transfer_cost_per_gb": info["transfer_cost_per_gb"],
            "base_intensity": info["base_intensity"],
            "status": "Active"
        })

    return jsonify({
        "success": True,
        "data": regions_list
    }), 200


@analytics_bp.route("/schedule-multi-region", methods=["POST"])
def multi_region_schedule():
    """
    Evaluate and schedule workload across multiple regions (Module 11).
    """
    try:
        job_data = request.get_json(silent=True) or {}
        candidate_regions = job_data.get("candidateRegions")
        data_size_gb = float(job_data.get("dataSizeGb", 1.0))

        result = schedule_multi_region(
            job=job_data,
            candidate_regions=candidate_regions,
            data_size_gb=data_size_gb
        )

        return jsonify({
            "success": True,
            "data": result
        }), 200

    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


@analytics_bp.route("/schedule-multi-objective", methods=["POST"])
def multi_objective_schedule():
    """
    Schedule workload balancing carbon, cost, and delay (Module 12).
    """
    try:
        job_data = request.get_json(silent=True) or {}
        objective = job_data.get("optimizationObjective", "Balanced")

        # Try to retrieve live forecast or fallback to regional forecast
        try:
            forecast_payload = get_live_forecast(region="CAISO_NORTH", horizon_hours=24)
        except Exception:
            forecast_payload = {"data": get_carbon_forecast()}

        result = schedule_multi_objective(
            job=job_data,
            forecast_data=forecast_payload,
            objective=objective
        )

        return jsonify({
            "success": True,
            "data": result
        }), 200

    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500
