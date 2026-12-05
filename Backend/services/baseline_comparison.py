"""
Baseline Comparison Service (Module 9).

Proves the core scientific hypothesis of the project:
    Comparing Immediate Unscheduled Execution vs Carbon-Aware Scheduled Execution.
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
    memory_gb=2,
    power_watts=500.0
):
    """
    Produce a rigorous side-by-side comparison between:
    A: Immediate Execution (Run immediately at baseline intensity)
    B: Carbon-Aware Scheduled Execution (Run at optimal low-carbon slot)

    Uses identical energy consumption for both options, preserves valid 0.0
    readings, and never converts missing baseline/scheduled intensity into 0.0.
    """
    # 1. Emissions (same power and runtime => same energy consumption)
    base_emissions = calculate_workload_emissions(
        runtime_minutes=runtime_minutes,
        carbon_intensity=baseline_intensity,
        power_watts=power_watts
    )
    sched_emissions = calculate_workload_emissions(
        runtime_minutes=runtime_minutes,
        carbon_intensity=scheduled_intensity,
        power_watts=power_watts
    )

    base_co2 = base_emissions["estimated_co2_grams"]
    sched_co2 = sched_emissions["estimated_co2_grams"]
    base_intensity_val = base_emissions["carbon_intensity"]
    sched_intensity_val = sched_emissions["carbon_intensity"]

    if base_co2 is None or sched_co2 is None:
        co2_saved = None
        reduction_pct = None
        comparison_available = False
    elif base_co2 <= 0:
        # Never report positive CO2 savings when baseline CO2 is zero
        co2_saved = 0.0
        reduction_pct = 0.0
        comparison_available = True
    else:
        co2_saved = round(max(0.0, base_co2 - sched_co2), 3)
        reduction_pct = round(max(0.0, ((base_co2 - sched_co2) / base_co2) * 100.0), 2)
        comparison_available = True

    # 2. Costs
    base_cost = calculate_serverless_cost(
        runtime_minutes=runtime_minutes,
        memory_gb=memory_gb,
        region=region,
        carbon_intensity=base_intensity_val
    )
    sched_cost = calculate_serverless_cost(
        runtime_minutes=runtime_minutes,
        memory_gb=memory_gb,
        region=region,
        carbon_intensity=sched_intensity_val
    )
    cost_diff = calculate_cost_difference(base_cost, sched_cost)

    # 3. Delay calculation
    delay_minutes = 0
    if baseline_time and scheduled_time:
        try:
            b_dt = datetime.fromisoformat(str(baseline_time).replace("Z", "+00:00"))
            s_dt = datetime.fromisoformat(str(scheduled_time).replace("Z", "+00:00"))
            diff_secs = (s_dt - b_dt).total_seconds()
            delay_minutes = max(0, int(round(diff_secs / 60.0)))
        except Exception:
            pass

    # 4. Human-readable thesis summary statement
    if not comparison_available:
        summary_statement = (
            "Baseline or scheduled carbon intensity is unavailable; carbon savings cannot be computed."
        )
    elif reduction_pct > 0:
        summary_statement = (
            f"Carbon-aware scheduling reduced estimated emissions by {reduction_pct}% "
            f"({co2_saved} g CO2 saved) for this workload with a {delay_minutes} min deferral."
        )
    else:
        summary_statement = (
            "Workload scheduled without emission reduction relative to baseline."
        )

    return {
        "baseline": {
            "execution_mode": "Immediate Unscheduled",
            "time": baseline_time,
            "carbon_intensity_g_per_kwh": base_intensity_val,
            "energy_kwh": base_emissions["energy_kwh"],
            "co2_grams": base_co2,
            "cost_usd": base_cost,
            "delay_minutes": 0,
            "available": base_emissions["carbon_intensity_available"],
        },
        "carbon_aware": {
            "execution_mode": "Carbon-Aware Scheduled",
            "time": scheduled_time,
            "carbon_intensity_g_per_kwh": sched_intensity_val,
            "energy_kwh": sched_emissions["energy_kwh"],
            "co2_grams": sched_co2,
            "cost_usd": sched_cost,
            "delay_minutes": delay_minutes,
            "available": sched_emissions["carbon_intensity_available"],
        },
        "comparison": {
            "comparison_available": comparison_available,
            "co2_saved_grams": co2_saved,
            "co2_reduction_percent": reduction_pct,
            "delay_minutes": delay_minutes,
            "cost_saved_usd": cost_diff["cost_saved_usd"],
            "cost_difference_usd": cost_diff["cost_difference_usd"],
            "summary_statement": summary_statement
        }
    }
