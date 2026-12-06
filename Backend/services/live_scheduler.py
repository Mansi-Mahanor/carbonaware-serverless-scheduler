"""Deadline-aware scheduling using live WattTime forecast data.

Forecast points represent five-minute intervals beginning at their
timestamps. The scheduler checks continuous coverage, respects deadlines,
and selects the lowest-carbon feasible execution window.
"""

from datetime import datetime, timedelta, timezone
from math import ceil, isfinite

from config import DEFAULT_FORECAST_INTERVAL_SECONDS, normalize_objective_name
from services.emissions_service import (
    resolve_power_assumptions,
    calculate_energy_kwh,
    calculate_co2_grams,
)
from services.cost_service import calculate_serverless_cost_breakdown
from services.multi_objective_scheduler import score_and_select_candidate


SLOT_MINUTES = 5
SLOT_SECONDS = SLOT_MINUTES * 60


def parse_utc(value):
    """Parse an ISO-8601 timestamp that includes a timezone."""
    if not value:
        raise ValueError("A timestamp is required.")

    try:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        raise ValueError(
            "Timestamp must be a valid ISO-8601 date and time."
        ) from None

    if parsed.tzinfo is None:
        raise ValueError(
            "Timestamp must include a timezone, such as Z or +00:00."
        )

    return parsed.astimezone(timezone.utc)


def validate_runtime(value):
    """Validate runtime as a positive whole number of minutes."""
    if isinstance(value, bool):
        raise ValueError(
            "estimatedRuntime must be a positive integer."
        )

    try:
        numeric_value = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(
            "estimatedRuntime must be a positive integer."
        ) from None

    if (
        not isfinite(numeric_value)
        or not numeric_value.is_integer()
        or numeric_value <= 0
    ):
        raise ValueError(
            "estimatedRuntime must be a positive integer."
        )

    return int(numeric_value)


def prepare_forecast_points(forecast):
    """Validate, normalize, and sort forecast intervals."""
    if not isinstance(forecast, dict):
        raise ValueError("Forecast must be a JSON object.")

    raw_points = forecast.get("data", [])

    if not isinstance(raw_points, list):
        raise ValueError("Forecast data must be a list.")

    points = []

    for item in raw_points:
        if not isinstance(item, dict):
            continue

        raw_time = item.get("time")
        raw_intensity = item.get("carbonIntensityGramsPerKWh")
        if raw_intensity is None:
            raw_intensity = item.get("carbonIntensity")

        # Missing values cannot be used for scheduling (preserve valid 0 / 0.0).
        if raw_time is None or raw_intensity is None or isinstance(raw_intensity, bool):
            continue

        try:
            timestamp = parse_utc(raw_time)
            intensity = float(raw_intensity)
        except (ValueError, TypeError, OverflowError):
            continue

        # Reject invalid and negative values, but retain zero.
        if not isfinite(intensity) or intensity < 0:
            continue

        points.append({
            "time": timestamp,
            "intensity": intensity,
        })

    points.sort(key=lambda point: point["time"])

    # Duplicate timestamps make interval interpretation ambiguous.
    for index in range(1, len(points)):
        if points[index]["time"] == points[index - 1]["time"]:
            raise ValueError(
                "Forecast contains duplicate timestamps. "
                "Clean the forecast before scheduling."
            )

    return points


def evaluate_window(points, start_index, runtime_minutes, interval_seconds=DEFAULT_FORECAST_INTERVAL_SECONDS):
    """Evaluate a continuous forecast window covering the runtime."""
    try:
        slot_seconds = float(interval_seconds)
        if not isfinite(slot_seconds) or slot_seconds <= 0:
            slot_seconds = SLOT_SECONDS
    except (TypeError, ValueError):
        slot_seconds = SLOT_SECONDS

    start = points[start_index]["time"]
    completion = start + timedelta(minutes=runtime_minutes)

    required_points = ceil((runtime_minutes * 60) / slot_seconds)
    window = points[
        start_index:start_index + required_points
    ]

    if len(window) != required_points:
        return None

    # Verify interval continuity.
    for index in range(1, len(window)):
        elapsed_seconds = (
            window[index]["time"] - window[index - 1]["time"]
        ).total_seconds()

        if elapsed_seconds != slot_seconds:
            return None

    # Ensure the final interval covers the entire workload.
    coverage_end = window[-1]["time"] + timedelta(
        seconds=slot_seconds
    )

    if coverage_end < completion:
        return None

    # Calculate the time-weighted average intensity.
    # This supports runtimes that are not multiples of the interval length.
    remaining_seconds = runtime_minutes * 60
    weighted_intensity = 0.0

    for point in window:
        duration_seconds = min(
            remaining_seconds,
            slot_seconds
        )

        if duration_seconds <= 0:
            break

        weighted_intensity += (
            point["intensity"] * duration_seconds
        )
        remaining_seconds -= duration_seconds

    if remaining_seconds > 0:
        return None

    average_intensity = (
        weighted_intensity / (runtime_minutes * 60)
    )

    return {
        "start": start,
        "completion": completion,
        "averageIntensity": average_intensity,
    }


def schedule_live_workload(job, forecast):
    """Select a feasible workload execution window."""
    if not isinstance(job, dict):
        raise ValueError("Job must be a JSON object.")

    runtime = validate_runtime(
        job.get("estimatedRuntime", 30)
    )

    deadline = parse_utc(job.get("deadlineUtc"))
    now = datetime.now(timezone.utc)

    if deadline <= now:
        raise ValueError("The deadline must be in the future.")

    carbon_aware = job.get("carbonAware", True)

    if not isinstance(carbon_aware, bool):
        raise ValueError("carbonAware must be true or false.")

    points = prepare_forecast_points(forecast)

    if not points:
        raise ValueError(
            "No usable forecast values were returned."
        )

    interval_seconds = forecast.get("intervalSeconds", DEFAULT_FORECAST_INTERVAL_SECONDS)
    try:
        slot_seconds = float(interval_seconds)
        if not isfinite(slot_seconds) or slot_seconds <= 0:
            slot_seconds = SLOT_SECONDS
    except (TypeError, ValueError):
        slot_seconds = SLOT_SECONDS

    required_points = ceil((runtime * 60) / slot_seconds)
    feasible = []

    for index in range(len(points) - required_points + 1):
        candidate = evaluate_window(
            points,
            index,
            runtime,
            interval_seconds=slot_seconds,
        )

        if candidate is None:
            continue

        # Do not schedule in the past or beyond the deadline.
        if candidate["start"] < now:
            continue

        if candidate["completion"] > deadline:
            continue

        feasible.append(candidate)

    if not feasible:
        return {
            "status": "Not Scheduled",
            "reason": (
                "No continuous forecast window can cover the full "
                "runtime and finish before the deadline."
            ),
            "source": forecast.get("source"),
            "region": forecast.get("region"),
        }

    # Candidate windows are chronologically ordered.
    earliest = feasible[0]
    region = forecast.get("region") or "CAISO_NORTH"

    power_assumptions = resolve_power_assumptions(
        cpu_cores=job.get("cpuCores", job.get("cpu_cores")),
        memory_gb=job.get("memoryGb", job.get("memory_gb")),
        power_watts=job.get("powerWatts", job.get("power_watts")),
    )
    power_watts = power_assumptions["power_watts"]

    requested_objective = job.get("optimizationObjective", job.get("optimization_objective", "Carbon"))
    canonical_objective = normalize_objective_name(requested_objective)

    # Compute consistent cost and deferral for every feasible window
    for candidate in feasible:
        candidate_delay = max(
            0,
            int(round((candidate["start"] - earliest["start"]).total_seconds() / 60.0)),
        )
        candidate_cost_breakdown = calculate_serverless_cost_breakdown(
            runtime_minutes=runtime,
            memory_gb=power_assumptions["memory_gb"],
            region=region,
        )
        candidate["delayMinutes"] = candidate_delay
        candidate["costUsd"] = candidate_cost_breakdown["total_cost_usd"]
        candidate["costBreakdown"] = candidate_cost_breakdown
        candidate["region"] = region

    # Choose optimal feasible window using selected objective (or earliest when carbonAware=False)
    if carbon_aware:
        selection = score_and_select_candidate(feasible, objective=canonical_objective)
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
            "candidateCount": len(feasible),
        }
    else:
        chosen = earliest
        optimization_metadata = {
            "objective": "Immediate (Carbon-Aware Disabled)",
            "weights": None,
            "carbonScore": None,
            "costScore": None,
            "delayScore": 0.0,
            "compositeScore": None,
            "ranges": None,
            "explanation": "Carbon-aware optimization disabled; selected earliest feasible execution window.",
            "candidateCount": len(feasible),
        }

    # Energy (kWh) = Power (W) * Runtime (hours) / 1000 (keep unrounded internally)
    raw_energy_kwh = calculate_energy_kwh(
        runtime,
        power_watts=power_watts,
        round_digits=None,
    )

    # Estimated emissions (g) = Energy (kWh) * Carbon Intensity (gCO2/kWh)
    raw_estimated_co2 = calculate_co2_grams(
        raw_energy_kwh,
        chosen["averageIntensity"],
        round_digits=None,
    )

    # Baseline emissions using the exact same energy and the earliest feasible slot
    raw_baseline_co2 = calculate_co2_grams(
        raw_energy_kwh,
        earliest["averageIntensity"],
        round_digits=None,
    )

    estimated_co2_grams = round(raw_estimated_co2, 3) if raw_estimated_co2 is not None else None
    baseline_co2_grams = round(raw_baseline_co2, 3) if raw_baseline_co2 is not None else None

    # Savings and percentage compared with the earliest feasible window (preserve negative deltas)
    if raw_baseline_co2 is None or raw_estimated_co2 is None:
        saved_grams = None
        reduction_pct = None
    else:
        raw_saved = raw_baseline_co2 - raw_estimated_co2
        saved_grams = round(raw_saved, 3)
        if raw_baseline_co2 > 0:
            reduction_pct = round((raw_saved / raw_baseline_co2) * 100.0, 2)
        elif raw_estimated_co2 == 0:
            reduction_pct = 0.0
        else:
            reduction_pct = None

    delay_minutes = chosen["delayMinutes"]

    cost_breakdown = chosen["costBreakdown"]
    baseline_cost_breakdown = earliest["costBreakdown"]
    sched_cost_usd = cost_breakdown["total_cost_usd"]
    baseline_cost_usd = baseline_cost_breakdown["total_cost_usd"]

    # Diagnostics to verify the savings calculation.
    print("\n--- SAVINGS BASELINE CHECK ---")
    print("Earliest feasible window:", earliest)
    print("Selected window:", chosen)
    print("Earliest intensity:", earliest["averageIntensity"])
    print("Selected intensity:", chosen["averageIntensity"])
    print("Baseline CO2 (g):", baseline_co2_grams)
    print("Selected CO2 (g):", estimated_co2_grams)
    print("Calculated savings (g CO2):", saved_grams)
    print("------------------------------\n")

    # Classify the selected intensity relative to feasible windows.
    intensities = sorted(
        candidate["averageIntensity"]
        for candidate in feasible
    )

    low_threshold = intensities[
        (len(intensities) - 1) // 3
    ]

    high_threshold = intensities[
        (2 * (len(intensities) - 1)) // 3
    ]

    if chosen["averageIntensity"] <= low_threshold:
        carbon_status = "Low"
    elif chosen["averageIntensity"] <= high_threshold:
        carbon_status = "Medium"
    else:
        carbon_status = "High"

    return {
        "status": "Scheduled",
        "source": forecast.get("source"),
        "region": region,
        "signalType": forecast.get("signalType"),

        "selectedTimeUtc": chosen["start"].isoformat(),
        "completionTimeUtc": chosen["completion"].isoformat(),
        "deadlineUtc": deadline.isoformat(),
        "baselineTimeUtc": earliest["start"].isoformat(),

        "estimatedRuntime": runtime,
        "powerWatts": power_watts,
        "powerAssumptions": power_assumptions,
        "estimatedEnergyKWh": round(raw_energy_kwh, 6),

        "averageCarbonIntensityGramsPerKWh": round(
            chosen["averageIntensity"], 3
        ),
        "baselineCarbonIntensityGramsPerKWh": round(
            earliest["averageIntensity"], 3
        ),

        "estimatedCO2Grams": estimated_co2_grams,
        "baselineEnergyKWh": round(raw_energy_kwh, 6),
        "baselineCO2Grams": baseline_co2_grams,

        "co2SavedGramsVsEarliest": saved_grams,
        "co2ReductionPercent": reduction_pct,
        "delayMinutes": delay_minutes,
        "costUsd": sched_cost_usd,
        "baselineCostUsd": baseline_cost_usd,
        "costBreakdown": cost_breakdown,
        "baselineCostBreakdown": baseline_cost_breakdown,
        "optimizationObjective": optimization_metadata["objective"],
        "optimizationMetadata": optimization_metadata,
        "isEstimatedMetrics": True,

        "carbonStatus": carbon_status,
        "carbonStatusBasis": (
            "Relative to feasible forecast windows"
        ),

        "feasibleWindowsConsidered": len(feasible),

        "zeroIntensityPointsAccepted": True,
        "negativeIntensityPointsExcluded": True,
    }
