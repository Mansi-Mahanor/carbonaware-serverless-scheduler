"""
Baseline Comparison Service (Module 9).

Provides a controlled paired comparison between:
    A: Immediate Unscheduled Execution (Baseline at earliest feasible slot)
    B: Carbon-Aware / Multi-Objective Scheduled Execution
"""

from datetime import datetime

from services.emissions_service import calculate_workload_emissions
from services.cost_service import calculate_serverless_cost, calculate_cost_difference


def compare_workload_baseline(
    runtime_minutes,
    baseline_intensity,
    scheduled_intensity,
    baseline_time=None,
    scheduled_time=None,
    region="CAISO_NORTH",
    baseline_region=None,
    cpu_cores=None,
    memory_gb=None,
    power_watts=None,
    data_size_gb=0.0,
    transfer_cost_per_gb=0.0,
):
    """
    Produce a side-by-side comparison between:
      - Baseline: Immediate / earliest feasible execution
      - Scheduled: Selected execution slot (and optional target region)

    Uses identical workload power and runtime assumptions for both scenarios,
    preserves valid 0.0 readings, preserves negative savings when scheduled
    emissions exceed baseline, and never converts unavailable values into 0.0.
    """
    effective_base_region = baseline_region or region

    base_emissions = calculate_workload_emissions(
        runtime_minutes=runtime_minutes,
        carbon_intensity=baseline_intensity,
        cpu_cores=cpu_cores,
        memory_gb=memory_gb,
        power_watts=power_watts,
    )
    sched_emissions = calculate_workload_emissions(
        runtime_minutes=runtime_minutes,
        carbon_intensity=scheduled_intensity,
        cpu_cores=cpu_cores,
        memory_gb=memory_gb,
        power_watts=power_watts,
    )

    base_raw_energy = base_emissions["raw_energy_kwh"]
    sched_raw_energy = sched_emissions["raw_energy_kwh"]
    base_intensity_val = base_emissions["carbon_intensity"]
    sched_intensity_val = sched_emissions["carbon_intensity"]

    if (
        base_raw_energy is None
        or sched_raw_energy is None
        or base_intensity_val is None
        or sched_intensity_val is None
    ):
        base_co2 = base_emissions["estimated_co2_grams"]
        sched_co2 = sched_emissions["estimated_co2_grams"]
        co2_saved = None
        reduction_pct = None
        comparison_available = False
    else:
        raw_base_co2 = base_raw_energy * base_intensity_val
        raw_sched_co2 = sched_raw_energy * sched_intensity_val
        base_co2 = round(raw_base_co2, 3)
        sched_co2 = round(raw_sched_co2, 3)

        # Preserve signed difference: negative savings means scheduled CO2 > baseline CO2.
        raw_saved = raw_base_co2 - raw_sched_co2
        co2_saved = round(raw_saved, 3)

        if raw_base_co2 > 0:
            reduction_pct = round((raw_saved / raw_base_co2) * 100.0, 2)
            comparison_available = True
        elif raw_sched_co2 == 0:
            reduction_pct = 0.0
            comparison_available = True
        else:
            # Zero baseline with positive scheduled emissions: absolute delta is valid,
            # relative percentage reduction is undefined (division by zero).
            reduction_pct = None
            comparison_available = True

    # Costs (baseline stays in reference region with zero cross-region transfer fee)
    base_cost = calculate_serverless_cost(
        runtime_minutes=runtime_minutes,
        memory_gb=memory_gb,
        region=effective_base_region,
    )
    sched_cost = calculate_serverless_cost(
        runtime_minutes=runtime_minutes,
        memory_gb=memory_gb,
        region=region,
        data_size_gb=data_size_gb,
        transfer_cost_per_gb=transfer_cost_per_gb,
    )
    cost_diff = calculate_cost_difference(base_cost, sched_cost)

    delay_minutes = 0
    if baseline_time and scheduled_time:
        try:
            b_dt = datetime.fromisoformat(str(baseline_time).replace("Z", "+00:00"))
            s_dt = datetime.fromisoformat(str(scheduled_time).replace("Z", "+00:00"))
            diff_secs = (s_dt - b_dt).total_seconds()
            delay_minutes = max(0, int(round(diff_secs / 60.0)))
        except Exception:
            pass

    if not comparison_available:
        summary_statement = (
            "Baseline or scheduled carbon intensity is unavailable; carbon savings cannot be computed."
        )
    elif reduction_pct is None:
        summary_statement = (
            f"Baseline emissions were 0.0 g CO2 while scheduled execution produced {sched_co2} g CO2 "
            f"(delta: {co2_saved} g CO2, deferral: {delay_minutes} min)."
        )
    elif co2_saved > 0:
        summary_statement = (
            f"Scheduled execution reduced estimated emissions by {reduction_pct}% "
            f"({co2_saved} g CO2 saved) with a {delay_minutes} min deferral."
        )
    elif co2_saved < 0:
        summary_statement = (
            f"Scheduled execution increased estimated emissions by {abs(reduction_pct)}% "
            f"({abs(co2_saved)} g CO2 more than baseline) with a {delay_minutes} min deferral."
        )
    else:
        summary_statement = (
            "Workload scheduled with zero net emission change relative to baseline."
        )

    return {
        "baseline_definition": "Earliest feasible execution window in reference region",
        "power_assumptions": base_emissions["power_assumptions"],
        "baseline": {
            "execution_mode": "Immediate / Earliest Feasible",
            "region": effective_base_region,
            "time": baseline_time,
            "carbon_intensity_g_per_kwh": base_intensity_val,
            "energy_kwh": base_emissions["energy_kwh"],
            "co2_grams": base_co2,
            "cost_usd": base_cost,
            "delay_minutes": 0,
            "available": base_emissions["carbon_intensity_available"],
            "is_estimate": True,
        },
        "carbon_aware": {
            "execution_mode": "Scheduled",
            "region": region,
            "time": scheduled_time,
            "carbon_intensity_g_per_kwh": sched_intensity_val,
            "energy_kwh": sched_emissions["energy_kwh"],
            "co2_grams": sched_co2,
            "cost_usd": sched_cost,
            "delay_minutes": delay_minutes,
            "available": sched_emissions["carbon_intensity_available"],
            "is_estimate": True,
        },
        "comparison": {
            "comparison_available": comparison_available,
            "co2_saved_grams": co2_saved,
            "co2_reduction_percent": reduction_pct,
            "delay_minutes": delay_minutes,
            "cost_saved_usd": cost_diff["cost_saved_usd"],
            "cost_difference_usd": cost_diff["cost_difference_usd"],
            "cost_savings_percent": cost_diff["cost_savings_percent"],
            "summary_statement": summary_statement,
        },
    }
