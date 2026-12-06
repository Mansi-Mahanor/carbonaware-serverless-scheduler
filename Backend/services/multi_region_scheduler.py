"""
Multi-Region Scheduling Engine (Module 11).

Evaluates feasible execution windows across multiple geographic cloud/grid regions
using live WattTime forecasts (or explicitly injected forecasts for testing).
Never derives regional intensities from static multipliers or synthetic constants.

For each eligible region:
    1. Resolve region identifier against SUPPORTED_REGIONS
    2. Retrieve live forecast (handling partial/per-region API failures safely)
    3. Generate continuous runtime-covering candidate windows before deadline
    4. Compute estimated energy, CO2 emissions, and serverless + transfer cost
    5. Apply the selected optimization objective (Carbon, Cost, Balanced)
    6. Select the optimal feasible (region, time) candidate and compare vs baseline
"""

import logging
from datetime import datetime, timedelta, timezone
from math import ceil, isfinite

from config import (
    DEFAULT_FORECAST_HORIZON_HOURS,
    DEFAULT_FORECAST_INTERVAL_SECONDS,
    DEFAULT_REGION,
    REGION_ID_ALIASES,
    SUPPORTED_REGIONS,
    normalize_objective_name,
)
from services.emissions_service import (
    resolve_power_assumptions,
    calculate_energy_kwh,
    calculate_co2_grams,
)
from services.cost_service import calculate_serverless_cost_breakdown
from services.live_scheduler import (
    evaluate_window,
    parse_utc,
    prepare_forecast_points,
    validate_runtime,
)
from services.multi_objective_scheduler import score_and_select_candidate
from services.watttime_service import get_live_forecast

LOGGER = logging.getLogger(__name__)

# Backward-compatible export of supported regional profiles
REGION_PROFILES = SUPPORTED_REGIONS


def resolve_region_id(region_input):
    """
    Resolve a region ID or legacy alias into a canonical SUPPORTED_REGIONS key.
    Returns None for empty/AUTO, or raises ValueError for unsupported identifiers.
    """
    if region_input is None:
        return None
    raw = str(region_input).strip()
    if not raw or raw.upper() in ("AUTO", "MULTI_REGION", "MULTI-REGION"):
        return None
    canonical = REGION_ID_ALIASES.get(raw, raw)
    if canonical not in SUPPORTED_REGIONS:
        supported_list = ", ".join(SUPPORTED_REGIONS.keys())
        raise ValueError(f"Unsupported region '{region_input}'. Supported regions: {supported_list}")
    return canonical


def schedule_multi_region(
    job,
    candidate_regions=None,
    data_size_gb=0.0,
    forecast_fetcher=None,
    regional_forecasts=None,
    now_utc=None,
):
    """
    Evaluate workload placement across candidate cloud/grid regions using live
    forecasts (or explicit `regional_forecasts` / `forecast_fetcher` in tests).

    Partial regional failures are recorded with warnings without halting evaluation
    of healthy regions or fabricating zero/synthetic intensities.
    """
    if not isinstance(job, dict):
        raise ValueError("Job must be a JSON object.")

    runtime = validate_runtime(job.get("estimatedRuntime", job.get("duration", 30)))
    carbon_aware = job.get("carbonAware", True)
    if not isinstance(carbon_aware, bool):
        raise ValueError("carbonAware must be true or false.")

    ref_now = now_utc or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    else:
        ref_now = ref_now.astimezone(timezone.utc)

    horizon_hours = int(job.get("horizonHours", DEFAULT_FORECAST_HORIZON_HOURS))
    if not 1 <= horizon_hours <= 72:
        raise ValueError("horizonHours must be between 1 and 72.")

    raw_deadline = job.get("deadlineUtc") or job.get("deadline")
    if raw_deadline:
        deadline = parse_utc(raw_deadline)
    else:
        deadline = ref_now + timedelta(hours=horizon_hours)

    if deadline <= ref_now:
        raise ValueError("The deadline must be in the future.")

    try:
        data_gb = float(data_size_gb if data_size_gb is not None else job.get("dataSizeGb", 0.0))
        if not isfinite(data_gb) or data_gb < 0:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("dataSizeGb must be a non-negative finite number.") from None

    # Resolve candidate regions
    raw_candidates = candidate_regions or job.get("candidateRegions")
    if raw_candidates:
        resolved_regions = []
        for item in raw_candidates:
            cid = resolve_region_id(item)
            if cid and cid not in resolved_regions:
                resolved_regions.append(cid)
        if not resolved_regions:
            raise ValueError("No valid candidate regions provided.")
    else:
        resolved_regions = list(SUPPORTED_REGIONS.keys())

    # Resolve reference/preferred region for baseline & transfer-cost comparison
    raw_pref = job.get("preferredRegion") or job.get("region")
    try:
        preferred_region = resolve_region_id(raw_pref) or resolved_regions[0]
    except ValueError:
        preferred_region = resolved_regions[0]

    power_assumptions = resolve_power_assumptions(
        cpu_cores=job.get("cpuCores", job.get("cpu_cores")),
        memory_gb=job.get("memoryGb", job.get("memory_gb")),
        power_watts=job.get("powerWatts", job.get("power_watts")),
    )
    power_watts = power_assumptions["power_watts"]
    raw_energy_kwh = calculate_energy_kwh(runtime, power_watts=power_watts, round_digits=None)

    requested_objective = job.get("optimizationObjective", job.get("optimization_objective", "Carbon"))
    canonical_objective = normalize_objective_name(requested_objective)

    fetcher = forecast_fetcher or get_live_forecast

    all_feasible_candidates = []
    regional_status = []
    warnings = []
    successful_regions = 0

    for reg_id in resolved_regions:
        profile = SUPPORTED_REGIONS[reg_id]
        watttime_code = profile["watttime_region"]

        try:
            if regional_forecasts is not None:
                if reg_id in regional_forecasts:
                    forecast = regional_forecasts[reg_id]
                elif watttime_code in regional_forecasts:
                    forecast = regional_forecasts[watttime_code]
                else:
                    raise RuntimeError(f"No forecast available for region '{reg_id}'.")
            else:
                forecast = fetcher(
                    region=watttime_code,
                    signal_type="co2_moer",
                    horizon_hours=horizon_hours,
                )

            points = prepare_forecast_points(forecast)
            if not points:
                raise RuntimeError(f"Region '{reg_id}' returned zero usable forecast points.")
        except Exception as exc:
            msg = f"Region {reg_id} ({profile['cloud_region']}) unavailable: {exc}"
            LOGGER.warning(msg)
            warnings.append(msg)
            regional_status.append({
                "region": reg_id,
                "region_name": profile["name"],
                "cloud_region": profile["cloud_region"],
                "timezone": profile["timezone"],
                "available": False,
                "error": str(exc),
                "feasible_windows": 0,
            })
            continue

        successful_regions += 1
        interval_seconds = forecast.get("intervalSeconds", DEFAULT_FORECAST_INTERVAL_SECONDS)
        try:
            slot_seconds = float(interval_seconds)
            if not isfinite(slot_seconds) or slot_seconds <= 0:
                slot_seconds = DEFAULT_FORECAST_INTERVAL_SECONDS
        except (TypeError, ValueError):
            slot_seconds = DEFAULT_FORECAST_INTERVAL_SECONDS

        required_points = ceil((runtime * 60) / slot_seconds)
        reg_feasible = []

        for idx in range(len(points) - required_points + 1):
            window = evaluate_window(points, idx, runtime, interval_seconds=slot_seconds)
            if window is None:
                continue
            if window["start"] < ref_now:
                continue
            if window["completion"] > deadline:
                continue
            reg_feasible.append(window)

        transfer_rate = profile["transfer_cost_per_gb"] if reg_id != preferred_region else 0.0
        cost_breakdown = calculate_serverless_cost_breakdown(
            runtime_minutes=runtime,
            memory_gb=power_assumptions["memory_gb"],
            region=reg_id,
            data_size_gb=data_gb,
            transfer_cost_per_gb=transfer_rate,
        )

        if not reg_feasible:
            regional_status.append({
                "region": reg_id,
                "region_name": profile["name"],
                "cloud_region": profile["cloud_region"],
                "timezone": profile["timezone"],
                "source": forecast.get("source", "WattTime API V3"),
                "available": True,
                "feasible": False,
                "feasible_windows": 0,
                "latency_ms": profile["latency_ms"],
                "transfer_cost_usd": cost_breakdown["transfer_cost_usd"],
                "estimated_cost_usd": cost_breakdown["total_cost_usd"],
                "reason": "No continuous forecast window fits runtime before deadline.",
            })
            continue

        reg_earliest = reg_feasible[0]
        reg_candidates = []
        for win in reg_feasible:
            candidate = {
                "start": win["start"],
                "completion": win["completion"],
                "averageIntensity": win["averageIntensity"],
                "region": reg_id,
                "regionName": profile["name"],
                "cloudRegion": profile["cloud_region"],
                "timezone": profile["timezone"],
                "source": forecast.get("source", "WattTime API V3"),
                "signalType": forecast.get("signalType", "co2_moer"),
                "latencyMs": profile["latency_ms"],
                "costUsd": cost_breakdown["total_cost_usd"],
                "costBreakdown": cost_breakdown,
                "earliestRegionStart": reg_earliest["start"],
            }
            reg_candidates.append(candidate)
            all_feasible_candidates.append(candidate)

        reg_best_carbon = min(reg_candidates, key=lambda c: c["averageIntensity"])
        reg_co2 = calculate_co2_grams(raw_energy_kwh, reg_best_carbon["averageIntensity"])
        regional_status.append({
            "region": reg_id,
            "region_name": profile["name"],
            "cloud_region": profile["cloud_region"],
            "timezone": profile["timezone"],
            "source": forecast.get("source", "WattTime API V3"),
            "available": True,
            "feasible": True,
            "feasible_windows": len(reg_candidates),
            "best_time": reg_best_carbon["start"].isoformat(),
            "carbon_intensity": round(reg_best_carbon["averageIntensity"], 3),
            "latency_ms": profile["latency_ms"],
            "transfer_cost_usd": cost_breakdown["transfer_cost_usd"],
            "estimated_energy_kwh": round(raw_energy_kwh, 6),
            "estimated_co2_grams": reg_co2,
            "estimated_cost_usd": cost_breakdown["total_cost_usd"],
        })

    if successful_regions == len(resolved_regions):
        coverage_status = "complete"
    elif successful_regions > 0:
        coverage_status = "partial"
    else:
        coverage_status = "unavailable"

    if successful_regions == 0:
        return {
            "status": "Unavailable",
            "coverageStatus": coverage_status,
            "reason": "All candidate regions failed to return usable live forecasts.",
            "warnings": warnings,
            "regional_comparison": regional_status,
            "regionsEvaluated": len(resolved_regions),
            "regionsAvailable": 0,
        }

    if not all_feasible_candidates:
        return {
            "status": "Not Scheduled",
            "coverageStatus": coverage_status,
            "reason": (
                "No continuous forecast window in any available region can cover the full "
                "runtime and finish before the deadline."
            ),
            "warnings": warnings,
            "regional_comparison": regional_status,
            "regionsEvaluated": len(resolved_regions),
            "regionsAvailable": successful_regions,
        }

    # Baseline = earliest feasible window in preferred region (or earliest feasible overall)
    pref_candidates = [c for c in all_feasible_candidates if c["region"] == preferred_region]
    if pref_candidates:
        baseline_candidate = min(pref_candidates, key=lambda c: c["start"])
    else:
        baseline_candidate = min(all_feasible_candidates, key=lambda c: c["start"])

    global_earliest_start = min(c["start"] for c in all_feasible_candidates)
    for cand in all_feasible_candidates:
        cand["delayMinutes"] = max(
            0,
            int(round((cand["start"] - baseline_candidate["start"]).total_seconds() / 60.0)),
        )
        cand["delayFromGlobalEarliestMinutes"] = max(
            0,
            int(round((cand["start"] - global_earliest_start).total_seconds() / 60.0)),
        )

    if carbon_aware:
        selection = score_and_select_candidate(all_feasible_candidates, objective=canonical_objective)
        chosen = selection["best"]
        optimization_metadata = {
            "objective": canonical_objective,
            "weights": selection["weights"],
            "carbonScore": chosen["carbonScore"],
            "costScore": chosen["costScore"],
            "delayScore": chosen["delayScore"],
            "compositeScore": chosen["compositeScore"],
            "ranges": selection["ranges"],
            "explanation": selection["explanation"],
            "candidateCount": len(all_feasible_candidates),
            "regionsConsidered": resolved_regions,
            "regionsAvailable": successful_regions,
        }
    else:
        chosen = baseline_candidate
        optimization_metadata = {
            "objective": "Immediate (Carbon-Aware Disabled)",
            "weights": None,
            "carbonScore": None,
            "costScore": None,
            "delayScore": 0.0,
            "compositeScore": None,
            "ranges": None,
            "explanation": "Carbon-aware optimization disabled; selected earliest feasible window in reference region.",
            "candidateCount": len(all_feasible_candidates),
            "regionsConsidered": resolved_regions,
            "regionsAvailable": successful_regions,
        }

    raw_sched_co2 = calculate_co2_grams(raw_energy_kwh, chosen["averageIntensity"], round_digits=None)
    raw_base_co2 = calculate_co2_grams(raw_energy_kwh, baseline_candidate["averageIntensity"], round_digits=None)

    sched_co2 = round(raw_sched_co2, 3) if raw_sched_co2 is not None else None
    base_co2 = round(raw_base_co2, 3) if raw_base_co2 is not None else None

    if raw_base_co2 is None or raw_sched_co2 is None:
        co2_saved = None
        reduction_pct = None
    else:
        raw_saved = raw_base_co2 - raw_sched_co2
        co2_saved = round(raw_saved, 3)
        if raw_base_co2 > 0:
            reduction_pct = round((raw_saved / raw_base_co2) * 100.0, 2)
        elif raw_sched_co2 == 0:
            reduction_pct = 0.0
        else:
            reduction_pct = None

    regional_metadata = {
        "multiRegionEnabled": True,
        "coverageStatus": coverage_status,
        "regionsRequested": resolved_regions,
        "regionsAvailable": successful_regions,
        "selectedRegion": chosen["region"],
        "selectedCloudRegion": chosen["cloudRegion"],
        "baselineRegion": baseline_candidate["region"],
        "warnings": warnings,
        "regionalComparison": regional_status,
    }

    return {
        "status": "Scheduled",
        "source": chosen["source"],
        "region": chosen["region"],
        "optimal_region": chosen["region"],
        "optimal_region_name": chosen["regionName"],
        "cloudRegion": chosen["cloudRegion"],
        "signalType": chosen["signalType"],
        "coverageStatus": coverage_status,
        "warnings": warnings,

        "selectedTimeUtc": chosen["start"].isoformat(),
        "recommended_time": chosen["start"].isoformat(),
        "completionTimeUtc": chosen["completion"].isoformat(),
        "deadlineUtc": deadline.isoformat(),
        "baselineTimeUtc": baseline_candidate["start"].isoformat(),
        "baselineRegion": baseline_candidate["region"],

        "estimatedRuntime": runtime,
        "powerWatts": power_watts,
        "power_watts": power_watts,
        "powerAssumptions": power_assumptions,
        "estimatedEnergyKWh": round(raw_energy_kwh, 6),
        "estimated_energy_kwh": round(raw_energy_kwh, 6),

        "averageCarbonIntensityGramsPerKWh": round(chosen["averageIntensity"], 3),
        "carbon_intensity": round(chosen["averageIntensity"], 3),
        "baselineCarbonIntensityGramsPerKWh": round(baseline_candidate["averageIntensity"], 3),

        "estimatedCO2Grams": sched_co2,
        "estimated_co2_grams": sched_co2,
        "baselineEnergyKWh": round(raw_energy_kwh, 6),
        "baselineCO2Grams": base_co2,

        "co2SavedGramsVsEarliest": co2_saved,
        "co2ReductionPercent": reduction_pct,
        "delayMinutes": chosen["delayMinutes"],

        "costUsd": chosen["costUsd"],
        "estimated_cost_usd": chosen["costUsd"],
        "baselineCostUsd": baseline_candidate["costUsd"],
        "costBreakdown": chosen["costBreakdown"],
        "baselineCostBreakdown": baseline_candidate["costBreakdown"],

        "optimizationObjective": optimization_metadata["objective"],
        "optimizationMetadata": optimization_metadata,
        "regionalMetadata": regional_metadata,
        "regional_comparison": regional_status,
        "feasibleWindowsConsidered": len(all_feasible_candidates),
        "isEstimatedMetrics": True,
    }
