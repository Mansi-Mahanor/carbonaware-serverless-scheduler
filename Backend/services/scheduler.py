from services.emissions_service import (
    resolve_power_assumptions,
    calculate_energy_kwh,
    calculate_co2_grams,
)
from services.cost_service import calculate_serverless_cost


def time_to_minutes(time_str):
    """
    Convert HH:MM into minutes from midnight.
    Example: 14:30 -> 870
    """
    if not time_str:
        return 0

    hours, minutes = map(int, time_str.split(":"))
    return hours * 60 + minutes


def minutes_to_time(total_minutes):
    """
    Convert minutes from midnight back to HH:MM.
    Example: 870 -> 14:30
    """
    total_minutes = total_minutes % (24 * 60)

    hours = total_minutes // 60
    minutes = total_minutes % 60

    return f"{hours:02d}:{minutes:02d}"


def get_carbon_intensity_status(intensity):
    """
    Categorize carbon intensity.
    """
    if intensity is None:
        return "Unavailable"

    if intensity <= 135:
        return "Low"

    if intensity <= 170:
        return "Medium"

    return "High"


REGION_KEY_MAP = {
    "Mumbai (ap-south-1)": "Mumbai",
    "Singapore (ap-southeast-1)": "Singapore",
    "Tokyo (ap-northeast-1)": "Tokyo",
    "US East (us-east-1)": "US East"
}


REGION_FULL_NAME_MAP = {
    "Mumbai": "Mumbai (ap-south-1)",
    "Singapore": "Singapore (ap-southeast-1)",
    "Tokyo": "Tokyo (ap-northeast-1)",
    "US East": "US East (us-east-1)"
}


def schedule_workload(job, carbon_forecast):
    """
    Find the lowest-carbon feasible execution slot.
    """

    estimated_runtime = int(job.get("estimatedRuntime", 30))

    deadline = job.get("deadline", "18:00")

    deadline_minutes = time_to_minutes(deadline)

    preferred_region = job.get(
        "preferredRegion",
        "Mumbai (ap-south-1)"
    )

    allow_region_change = bool(
        job.get("allowRegionChange", False)
    )

    carbon_aware = job.get("carbonAware", True)

    preferred_region_key = REGION_KEY_MAP.get(preferred_region, "Mumbai")

    # Determine which regions can be considered
    if allow_region_change:
        target_regions = [
            "Mumbai",
            "Singapore",
            "Tokyo",
            "US East"
        ]
    else:
        target_regions = [preferred_region_key]

    feasible_slots = []

    # Examine every forecast slot
    for slot in carbon_forecast:

        slot_time = slot["time"]

        slot_minutes = time_to_minutes(slot_time)

        completion_minutes = (
            slot_minutes + estimated_runtime
        )

        # Job must finish before deadline
        if completion_minutes <= deadline_minutes:

            for region in target_regions:

                intensity = slot.get(region)

                if intensity is None or isinstance(intensity, bool):
                    continue

                try:
                    numeric_intensity = float(intensity)
                except (TypeError, ValueError):
                    continue

                if numeric_intensity < 0:
                    continue

                feasible_slots.append({
                    "time": slot_time,
                    "slotMinutes": slot_minutes,
                    "regionKey": region,
                    "regionFullName":
                        REGION_FULL_NAME_MAP[region],
                    "carbonIntensity": numeric_intensity,
                    "completionTime":
                        minutes_to_time(completion_minutes)
                })

    # No valid slot
    if not feasible_slots:

        return {
            "status": "Not Scheduled",
            "isFallback": False,
            "reason":
                "No slot completed before deadline."
        }

    # Baseline: earliest feasible slot in preferred region (or earliest overall)
    baseline_slot = next(
        (s for s in feasible_slots if s["regionKey"] == preferred_region_key),
        feasible_slots[0]
    )

    # Carbon-aware scheduling
    if carbon_aware:
        chosen_slot = min(
            feasible_slots,
            key=lambda x: x["carbonIntensity"]
        )
    # Normal scheduling
    else:
        chosen_slot = baseline_slot

    power_assumptions = resolve_power_assumptions(
        cpu_cores=job.get("cpuCores", job.get("cpu_cores")),
        memory_gb=job.get("memoryGb", job.get("memory_gb")),
        power_watts=job.get("powerWatts", job.get("power_watts")),
    )
    power_watts = power_assumptions["power_watts"]

    # Energy (kWh) = Power (W) * Runtime (hours) / 1000
    raw_energy = calculate_energy_kwh(estimated_runtime, power_watts=power_watts, round_digits=None)

    # CO2 (g) = Energy (kWh) * Carbon Intensity (gCO2/kWh)
    raw_estimated_co2 = calculate_co2_grams(raw_energy, chosen_slot["carbonIntensity"], round_digits=None)
    raw_baseline_co2 = calculate_co2_grams(raw_energy, baseline_slot["carbonIntensity"], round_digits=None)

    estimated_co2 = round(raw_estimated_co2, 3) if raw_estimated_co2 is not None else None
    baseline_co2 = round(raw_baseline_co2, 3) if raw_baseline_co2 is not None else None

    if raw_baseline_co2 is None or raw_estimated_co2 is None:
        co2_saved = None
        co2_reduction_percent = None
    else:
        raw_saved = raw_baseline_co2 - raw_estimated_co2
        co2_saved = round(raw_saved, 3)
        if raw_baseline_co2 > 0:
            co2_reduction_percent = round((raw_saved / raw_baseline_co2) * 100.0, 2)
        elif raw_estimated_co2 == 0:
            co2_reduction_percent = 0.0
        else:
            co2_reduction_percent = None

    delay_minutes = max(0, chosen_slot["slotMinutes"] - baseline_slot["slotMinutes"])

    cost_usd = calculate_serverless_cost(
        runtime_minutes=estimated_runtime,
        memory_gb=power_assumptions["memory_gb"],
        region=chosen_slot["regionKey"],
    )
    baseline_cost_usd = calculate_serverless_cost(
        runtime_minutes=estimated_runtime,
        memory_gb=power_assumptions["memory_gb"],
        region=baseline_slot["regionKey"],
    )

    return {
        "selectedTime":
            chosen_slot["time"],

        "selectedRegion":
            chosen_slot["regionFullName"],

        "carbonIntensity":
            chosen_slot["carbonIntensity"],

        "carbonStatus":
            get_carbon_intensity_status(
                chosen_slot["carbonIntensity"]
            ),

        "completionTime":
            chosen_slot["completionTime"],

        "powerWatts":
            power_watts,

        "powerAssumptions":
            power_assumptions,

        "estimatedCO2":
            estimated_co2,

        "estimatedEnergy":
            round(raw_energy, 6) if raw_energy is not None else None,

        "baselineCarbonIntensity":
            baseline_slot["carbonIntensity"],

        "baselineEnergy":
            round(raw_energy, 6) if raw_energy is not None else None,

        "baselineCO2":
            baseline_co2,

        "co2Saved":
            co2_saved,

        "co2ReductionPercent":
            co2_reduction_percent,

        "delayMinutes":
            delay_minutes,

        "costUsd":
            cost_usd,

        "baselineCostUsd":
            baseline_cost_usd,

        "estimatedRuntime":
            estimated_runtime,

        "deadline":
            deadline,

        "status":
            "Scheduled",

        "isFallback":
            False
    }
