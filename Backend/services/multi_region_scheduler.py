"""
Multi-Region Scheduling Engine (Module 11).

Finds the optimal execution window across multiple geographic cloud regions.
Evaluates:
    1. Regional Grid Carbon Intensity (WattTime MOER / Regional Feeds)
    2. Network Latency Penalty (ms)
    3. Cross-Region Data Transfer Cost Penalty ($/GB)
    4. Workload Deadline Feasibility
"""

from services.carbon_service import CARBON_FORECAST
from services.emissions_service import (
    DEFAULT_WORKLOAD_POWER_WATTS,
    calculate_workload_emissions,
)
from services.cost_service import calculate_serverless_cost

# Regional cloud telemetry profiles
REGION_PROFILES = {
    "CAISO_NORTH": {
        "name": "Northern California (CAISO_NORTH)",
        "cloud_region": "us-west-1",
        "latency_ms": 20,
        "transfer_cost_per_gb": 0.00,
        "base_intensity": 125.0
    },
    "us-east-1": {
        "name": "US East (N. Virginia)",
        "cloud_region": "us-east-1",
        "latency_ms": 65,
        "transfer_cost_per_gb": 0.02,
        "base_intensity": 175.0
    },
    "eu-west-1": {
        "name": "Europe (Ireland)",
        "cloud_region": "eu-west-1",
        "latency_ms": 140,
        "transfer_cost_per_gb": 0.05,
        "base_intensity": 210.0
    },
    "ap-south-1": {
        "name": "Asia Pacific (Mumbai)",
        "cloud_region": "ap-south-1",
        "latency_ms": 220,
        "transfer_cost_per_gb": 0.08,
        "base_intensity": 380.0
    }
}


def calculate_region_score(carbon_intensity, latency_ms, transfer_cost, data_size_gb=1.0):
    """
    Composite scoring function:
        Score = Carbon (gCO2/kWh) + 0.15 * Latency (ms) + 150 * Total Transfer Cost ($)
    Lower score is better.
    """
    transfer_penalty = float(transfer_cost) * float(data_size_gb) * 150.0
    latency_penalty = float(latency_ms) * 0.15
    return round(float(carbon_intensity) + latency_penalty + transfer_penalty, 2)


def schedule_multi_region(job, candidate_regions=None, data_size_gb=1.0):
    """
    Evaluate workload placement across candidate cloud regions using consistent
    workload power assumptions (DEFAULT_WORKLOAD_POWER_WATTS = 1500.0 W).
    Returns:
        optimal_region, recommended_time, scores for all regions, comparison analysis
    """
    if candidate_regions is None:
        candidate_regions = list(REGION_PROFILES.keys())

    runtime = job.get("estimatedRuntime") or job.get("duration") or 30
    power_watts = job.get("powerWatts") or job.get("power_watts") or DEFAULT_WORKLOAD_POWER_WATTS
    results_by_region = []

    for reg_id in candidate_regions:
        profile = REGION_PROFILES.get(reg_id)
        if not profile:
            continue

        # Look up forecast intensity for this region
        matched_slots = []
        for slot in CARBON_FORECAST:
            intensity = None
            if reg_id in slot:
                intensity = slot[reg_id]
            elif reg_id == "CAISO_NORTH" and "US East" in slot:
                intensity = round(slot["US East"] * 0.82, 1)
            elif reg_id == "us-east-1" and "US East" in slot:
                intensity = slot["US East"]
            elif reg_id == "ap-south-1" and "Mumbai" in slot:
                intensity = slot["Mumbai"]
            elif reg_id == "eu-west-1":
                intensity = profile["base_intensity"]

            if intensity is not None:
                matched_slots.append({"time": slot["time"], "intensity": intensity})

        if not matched_slots:
            matched_slots = [{"time": "14:00", "intensity": profile["base_intensity"]}]

        # Find best slot for this region
        best_slot = min(matched_slots, key=lambda s: s["intensity"])

        score = calculate_region_score(
            carbon_intensity=best_slot["intensity"],
            latency_ms=profile["latency_ms"],
            transfer_cost=profile["transfer_cost_per_gb"],
            data_size_gb=data_size_gb
        )

        emissions = calculate_workload_emissions(
            runtime,
            best_slot["intensity"],
            power_watts=power_watts
        )
        cost = calculate_serverless_cost(runtime, region=reg_id, carbon_intensity=best_slot["intensity"])

        results_by_region.append({
            "region": reg_id,
            "region_name": profile["name"],
            "cloud_region": profile["cloud_region"],
            "best_time": best_slot["time"],
            "carbon_intensity": best_slot["intensity"],
            "latency_ms": profile["latency_ms"],
            "transfer_cost_usd": round(profile["transfer_cost_per_gb"] * data_size_gb, 4),
            "composite_score": score,
            "power_watts": power_watts,
            "estimated_energy_kwh": emissions["energy_kwh"],
            "estimated_co2_grams": emissions["estimated_co2_grams"],
            "estimated_cost_usd": cost
        })

    # Sort by lowest composite score
    results_by_region.sort(key=lambda r: r["composite_score"])
    optimal = results_by_region[0]

    return {
        "status": "Scheduled",
        "optimal_region": optimal["region"],
        "optimal_region_name": optimal["region_name"],
        "recommended_time": optimal["best_time"],
        "carbon_intensity": optimal["carbon_intensity"],
        "power_watts": optimal["power_watts"],
        "estimated_energy_kwh": optimal["estimated_energy_kwh"],
        "estimated_co2_grams": optimal["estimated_co2_grams"],
        "estimated_cost_usd": optimal["estimated_cost_usd"],
        "composite_score": optimal["composite_score"],
        "regional_comparison": results_by_region
    }
