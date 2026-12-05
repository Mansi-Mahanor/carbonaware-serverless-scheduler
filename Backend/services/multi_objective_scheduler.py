"""
Multi-Objective Workload Scheduler (Module 12).

Optimizes workload placement across three competing objective dimensions:
    1. Carbon Intensity (Emissions)
    2. Cloud Cost (USD)
    3. Scheduling Delay (Minutes)

Supported User Preference Profiles:
    - Carbon Priority: weights = (0.70, 0.15, 0.15)
    - Cost Priority:   weights = (0.15, 0.70, 0.15)
    - Balanced:        weights = (0.40, 0.40, 0.20)
"""

from datetime import datetime, timezone, timedelta
from math import isfinite
from services.emissions_service import (
    DEFAULT_WORKLOAD_POWER_WATTS,
    calculate_workload_emissions,
)
from services.cost_service import calculate_serverless_cost

OBJECTIVE_WEIGHTS = {
    "Carbon Priority": {"carbon": 0.70, "cost": 0.15, "delay": 0.15},
    "Cost Priority":   {"carbon": 0.15, "cost": 0.70, "delay": 0.15},
    "Balanced":        {"carbon": 0.40, "cost": 0.40, "delay": 0.20},
}


def schedule_multi_objective(job, forecast_data, objective="Balanced"):
    """
    Find the optimal execution slot balancing carbon, cost, and delay.
    """
    weights = OBJECTIVE_WEIGHTS.get(objective, OBJECTIVE_WEIGHTS["Balanced"])
    runtime = job.get("estimatedRuntime") or job.get("duration") or 30
    region = job.get("region") or job.get("preferredRegion") or "CAISO_NORTH"

    # Normalize candidate points from forecast
    points = []
    if isinstance(forecast_data, dict) and "data" in forecast_data:
        points = forecast_data["data"]
    elif isinstance(forecast_data, list):
        points = forecast_data

    if not points:
        return {"status": "Not Scheduled", "reason": "No forecast points provided"}

    now_utc = datetime.now(timezone.utc)

    # Candidate evaluation list
    candidates = []
    for idx, pt in enumerate(points):
        pt_time_str = pt.get("time")
        if not pt_time_str:
            continue

        try:
            pt_time = datetime.fromisoformat(pt_time_str.replace("Z", "+00:00"))
        except Exception:
            continue

        raw_intensity = pt.get("carbonIntensity")
        if raw_intensity is None:
            raw_intensity = pt.get("carbonIntensityGramsPerKWh")
        if raw_intensity is None:
            raw_intensity = pt.get("value")

        if raw_intensity is None or isinstance(raw_intensity, bool):
            continue

        try:
            intensity = float(raw_intensity)
        except (TypeError, ValueError):
            continue

        if not isfinite(intensity) or intensity < 0:
            continue

        # Check deadline if specified
        deadline_str = job.get("deadlineUtc") or job.get("deadline")
        if deadline_str:
            try:
                deadline_dt = datetime.fromisoformat(deadline_str.replace("Z", "+00:00"))
                completion_dt = pt_time + timedelta(minutes=runtime)
                if completion_dt > deadline_dt:
                    continue  # Violates deadline
            except Exception:
                pass

        # Calculate metrics
        delay_min = max(0, int((pt_time - now_utc).total_seconds() // 60))
        emissions = calculate_workload_emissions(
            runtime,
            intensity,
            power_watts=DEFAULT_WORKLOAD_POWER_WATTS
        )
        cost = calculate_serverless_cost(runtime, region=region, carbon_intensity=intensity)

        candidates.append({
            "slot_time": pt_time_str,
            "carbon_intensity": intensity,
            "estimated_co2_grams": emissions["estimated_co2_grams"],
            "cost_usd": cost,
            "delay_minutes": delay_min,
        })

    if not candidates:
        return {"status": "Not Scheduled", "reason": "No feasible window before deadline"}

    # Compute min and max for normalization
    min_c = min(c["carbon_intensity"] for c in candidates)
    max_c = max(c["carbon_intensity"] for c in candidates)
    min_cost = min(c["cost_usd"] for c in candidates)
    max_cost = max(c["cost_usd"] for c in candidates)
    min_delay = min(c["delay_minutes"] for c in candidates)
    max_delay = max(c["delay_minutes"] for c in candidates)

    for c in candidates:
        norm_c = (c["carbon_intensity"] - min_c) / (max_c - min_c) if max_c > min_c else 0.0
        norm_cost = (c["cost_usd"] - min_cost) / (max_cost - min_cost) if max_cost > min_cost else 0.0
        norm_delay = (c["delay_minutes"] - min_delay) / (max_delay - min_delay) if max_delay > min_delay else 0.0

        score = (
            (weights["carbon"] * norm_c)
            + (weights["cost"] * norm_cost)
            + (weights["delay"] * norm_delay)
        )
        c["composite_score"] = round(score, 4)

    # Sort candidates by composite score
    candidates.sort(key=lambda c: c["composite_score"])
    best = candidates[0]

    return {
        "status": "Scheduled",
        "optimization_objective": objective,
        "weights": weights,
        "selected_time": best["slot_time"],
        "carbon_intensity": best["carbon_intensity"],
        "estimated_co2_grams": best["estimated_co2_grams"],
        "estimated_cost_usd": best["cost_usd"],
        "delay_minutes": best["delay_minutes"],
        "composite_score": best["composite_score"],
        "candidate_count": len(candidates),
        "candidates_evaluated": candidates[:5]
    }
