"""
Multi-Objective Workload Scheduler (Module 12).

Optimizes workload placement across three competing objective dimensions:
    1. Carbon Intensity / Emissions (gCO2/kWh)
    2. Cloud Serverless Cost (USD)
    3. Scheduling Delay (Minutes relative to earliest feasible slot)

Supported Objectives (configurable via config.py):
    - Carbon:   weights = (0.70, 0.15, 0.15)
    - Cost:     weights = (0.15, 0.70, 0.15)
    - Balanced: weights = (0.40, 0.40, 0.20)
"""

from datetime import datetime, timedelta, timezone
from math import isfinite

from config import OBJECTIVE_WEIGHTS, normalize_objective_name
from services.emissions_service import (
    resolve_power_assumptions,
    calculate_workload_emissions,
)
from services.cost_service import calculate_serverless_cost_breakdown


def _parse_iso_utc(raw_value):
    """Parse an ISO-8601 timestamp string into an aware UTC datetime."""
    if not raw_value or not isinstance(raw_value, str):
        raise ValueError("Timestamp must be a non-empty ISO-8601 string.")
    dt = datetime.fromisoformat(raw_value.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timestamp must include timezone info (e.g., Z or +00:00).")
    return dt.astimezone(timezone.utc)


def score_and_select_candidate(candidates, objective="Carbon", weights_override=None):
    """
    Normalize carbon, cost, and delay across feasible candidates and select
    the minimum-composite-score candidate deterministically.

    Each candidate dict must have:
        - 'averageIntensity' (finite float >= 0)
        - 'costUsd' (finite float >= 0, or None if unavailable)
        - 'delayMinutes' (finite int/float >= 0)

    Missing cost values are NEVER coerced to 0.0; if all candidates lack valid
    cost data, cost weight is redistributed proportionally across carbon and delay.
    """
    if not candidates:
        raise ValueError("No feasible candidates to score.")

    canonical_obj = normalize_objective_name(objective)
    base_weights = dict(weights_override or OBJECTIVE_WEIGHTS[canonical_obj])

    valid_carbon = [
        float(c["averageIntensity"])
        for c in candidates
        if c.get("averageIntensity") is not None and isfinite(float(c["averageIntensity"]))
    ]
    if len(valid_carbon) != len(candidates):
        raise ValueError("All feasible candidates must have valid finite carbon intensity.")

    valid_delays = [
        float(c["delayMinutes"])
        for c in candidates
        if c.get("delayMinutes") is not None and isfinite(float(c["delayMinutes"]))
    ]
    if len(valid_delays) != len(candidates):
        raise ValueError("All feasible candidates must have valid finite delayMinutes.")

    cost_values = [
        float(c["costUsd"])
        for c in candidates
        if c.get("costUsd") is not None and isfinite(float(c["costUsd"])) and float(c["costUsd"]) >= 0
    ]
    cost_available_all = len(cost_values) == len(candidates)

    if not cost_available_all:
        # Exclude partial missing-cost candidates only if some candidates have cost;
        # otherwise redistribute cost weight across carbon and delay without inventing 0.0.
        if cost_values:
            filtered = [
                c for c in candidates
                if c.get("costUsd") is not None and isfinite(float(c["costUsd"])) and float(c["costUsd"]) >= 0
            ]
            candidates = filtered
            cost_values = [float(c["costUsd"]) for c in candidates]
            cost_available_all = True

    if cost_available_all:
        effective_weights = {
            "carbon": float(base_weights["carbon"]),
            "cost": float(base_weights["cost"]),
            "delay": float(base_weights["delay"]),
        }
    else:
        non_cost_sum = float(base_weights["carbon"]) + float(base_weights["delay"])
        if non_cost_sum > 0:
            effective_weights = {
                "carbon": round(float(base_weights["carbon"]) / non_cost_sum, 4),
                "cost": 0.0,
                "delay": round(float(base_weights["delay"]) / non_cost_sum, 4),
            }
        else:
            effective_weights = {"carbon": 0.5, "cost": 0.0, "delay": 0.5}

    min_c = min(float(c["averageIntensity"]) for c in candidates)
    max_c = max(float(c["averageIntensity"]) for c in candidates)
    min_d = min(float(c["delayMinutes"]) for c in candidates)
    max_d = max(float(c["delayMinutes"]) for c in candidates)
    min_cost = min(cost_values) if cost_available_all else None
    max_cost = max(cost_values) if cost_available_all else None

    scored = []
    for c in candidates:
        c_val = float(c["averageIntensity"])
        d_val = float(c["delayMinutes"])
        norm_c = (c_val - min_c) / (max_c - min_c) if max_c > min_c else 0.0
        norm_d = (d_val - min_d) / (max_d - min_d) if max_d > min_d else 0.0

        if cost_available_all:
            cost_val = float(c["costUsd"])
            norm_cost = (cost_val - min_cost) / (max_cost - min_cost) if max_cost > min_cost else 0.0
        else:
            norm_cost = None

        composite = (
            (effective_weights["carbon"] * norm_c)
            + (effective_weights["cost"] * (norm_cost if norm_cost is not None else 0.0))
            + (effective_weights["delay"] * norm_d)
        )

        enriched = dict(c)
        enriched["carbonScore"] = round(norm_c, 4)
        enriched["costScore"] = round(norm_cost, 4) if norm_cost is not None else None
        enriched["delayScore"] = round(norm_d, 4)
        enriched["compositeScore"] = round(composite, 6)
        scored.append(enriched)

    # Deterministic tie-breaking respecting objective priority
    if canonical_obj == "Cost":
        tie_key = lambda item: (
            item["compositeScore"],
            item.get("costUsd") if item.get("costUsd") is not None else float("inf"),
            item["averageIntensity"],
            item["delayMinutes"],
            str(item.get("start") or item.get("slot_time") or ""),
            str(item.get("region") or ""),
        )
    elif canonical_obj == "Balanced":
        tie_key = lambda item: (
            item["compositeScore"],
            item["delayMinutes"],
            item["averageIntensity"],
            item.get("costUsd") if item.get("costUsd") is not None else float("inf"),
            str(item.get("start") or item.get("slot_time") or ""),
            str(item.get("region") or ""),
        )
    else:
        tie_key = lambda item: (
            item["compositeScore"],
            item["averageIntensity"],
            item["delayMinutes"],
            item.get("costUsd") if item.get("costUsd") is not None else float("inf"),
            str(item.get("start") or item.get("slot_time") or ""),
            str(item.get("region") or ""),
        )

    scored.sort(key=tie_key)
    best = scored[0]

    cost_score_str = f"{best['costScore']:.3f}" if best["costScore"] is not None else "N/A"
    explanation = (
        f"Selected slot using '{canonical_obj}' objective "
        f"(weights: {int(round(effective_weights['carbon']*100))}% carbon, "
        f"{int(round(effective_weights['cost']*100))}% cost, "
        f"{int(round(effective_weights['delay']*100))}% delay): "
        f"carbon score {best['carbonScore']:.3f}, cost score {cost_score_str}, "
        f"delay score {best['delayScore']:.3f}, composite {best['compositeScore']:.4f}."
    )
    if not cost_available_all:
        explanation += " Cost data unavailable; cost weight redistributed across carbon and delay."

    return {
        "best": best,
        "scored_candidates": scored,
        "objective": canonical_obj,
        "weights": effective_weights,
        "cost_available": cost_available_all,
        "ranges": {
            "carbon_min": round(min_c, 3),
            "carbon_max": round(max_c, 3),
            "cost_min": min_cost,
            "cost_max": max_cost,
            "delay_min": min_d,
            "delay_max": max_d,
        },
        "explanation": explanation,
    }


def schedule_multi_objective(
    job,
    forecast_data,
    objective="Balanced",
    enforce_future=False,
    now_utc=None,
):
    """
    Evaluate candidate forecast slots under hard runtime and deadline feasibility,
    then optimize across Carbon, Cost, and Delay using score_and_select_candidate.
    """
    canonical_obj = normalize_objective_name(objective)
    runtime = job.get("estimatedRuntime") or job.get("duration") or 30
    try:
        runtime = int(runtime)
        if runtime <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return {"status": "Not Scheduled", "reason": "estimatedRuntime must be a positive integer."}

    region = job.get("region") or job.get("preferredRegion") or "CAISO_NORTH"
    assumptions = resolve_power_assumptions(
        cpu_cores=job.get("cpuCores", job.get("cpu_cores")),
        memory_gb=job.get("memoryGb", job.get("memory_gb")),
        power_watts=job.get("powerWatts", job.get("power_watts")),
    )

    points = []
    if isinstance(forecast_data, dict) and "data" in forecast_data:
        points = forecast_data["data"]
    elif isinstance(forecast_data, list):
        points = forecast_data

    if not points:
        return {"status": "Not Scheduled", "reason": "No forecast points provided."}

    deadline_str = job.get("deadlineUtc") or job.get("deadline")
    deadline_dt = None
    if deadline_str:
        try:
            deadline_dt = _parse_iso_utc(str(deadline_str))
        except ValueError as exc:
            return {"status": "Not Scheduled", "reason": f"Invalid deadline format: {exc}"}

    ref_now = now_utc or datetime.now(timezone.utc)
    if deadline_dt is not None and enforce_future and deadline_dt <= ref_now:
        return {"status": "Not Scheduled", "reason": "Deadline is already in the past."}

    parsed_candidates = []
    for pt in points:
        if not isinstance(pt, dict):
            continue
        pt_time_str = pt.get("time")
        if not pt_time_str:
            continue
        try:
            pt_time = _parse_iso_utc(str(pt_time_str))
        except ValueError:
            continue

        if enforce_future and pt_time < ref_now:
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

        completion_dt = pt_time + timedelta(minutes=runtime)
        if deadline_dt is not None and completion_dt > deadline_dt:
            continue

        parsed_candidates.append({
            "pt_time": pt_time,
            "slot_time": pt_time_str,
            "completion_time": completion_dt.isoformat(),
            "averageIntensity": intensity,
            "region": region,
        })

    if not parsed_candidates:
        return {
            "status": "Not Scheduled",
            "reason": "No feasible execution window satisfies runtime and deadline constraints.",
        }

    parsed_candidates.sort(key=lambda item: item["pt_time"])
    earliest_start = parsed_candidates[0]["pt_time"]

    for item in parsed_candidates:
        delay_min = max(0, int(round((item["pt_time"] - earliest_start).total_seconds() / 60.0)))
        emissions = calculate_workload_emissions(
            runtime,
            item["averageIntensity"],
            cpu_cores=assumptions["cpu_cores"],
            memory_gb=assumptions["memory_gb"],
            power_watts=assumptions["power_watts"],
        )
        cost_breakdown = calculate_serverless_cost_breakdown(
            runtime_minutes=runtime,
            memory_gb=assumptions["memory_gb"],
            region=region,
        )
        item["delayMinutes"] = delay_min
        item["estimated_co2_grams"] = emissions["estimated_co2_grams"]
        item["estimated_energy_kwh"] = emissions["energy_kwh"]
        item["costUsd"] = cost_breakdown["total_cost_usd"]
        item["costBreakdown"] = cost_breakdown

    selection = score_and_select_candidate(parsed_candidates, objective=canonical_obj)
    best = selection["best"]

    return {
        "status": "Scheduled",
        "optimization_objective": canonical_obj,
        "weights": selection["weights"],
        "selected_time": best["slot_time"],
        "completion_time": best["completion_time"],
        "region": region,
        "carbon_intensity": round(best["averageIntensity"], 3),
        "power_watts": assumptions["power_watts"],
        "power_assumptions": assumptions,
        "estimated_energy_kwh": best["estimated_energy_kwh"],
        "estimated_co2_grams": best["estimated_co2_grams"],
        "estimated_cost_usd": best["costUsd"],
        "delay_minutes": best["delayMinutes"],
        "carbon_score": best["carbonScore"],
        "cost_score": best["costScore"],
        "delay_score": best["delayScore"],
        "composite_score": best["compositeScore"],
        "optimization_explanation": selection["explanation"],
        "candidate_count": len(selection["scored_candidates"]),
        "candidates_evaluated": [
            {
                "slot_time": c["slot_time"],
                "carbon_intensity": round(c["averageIntensity"], 3),
                "estimated_co2_grams": c["estimated_co2_grams"],
                "cost_usd": c["costUsd"],
                "delay_minutes": c["delayMinutes"],
                "carbon_score": c["carbonScore"],
                "cost_score": c["costScore"],
                "delay_score": c["delayScore"],
                "composite_score": c["compositeScore"],
            }
            for c in selection["scored_candidates"][:5]
        ],
    }
