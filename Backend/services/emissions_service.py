"""
Emissions and Energy Calculation Service (Module 8).

Scientific Formulas:
    Power (W)  = BASE_PLATFORM_OVERHEAD_WATTS
                 + (cpu_cores * VCPU_ACTIVE_WATTS)
                 + (memory_gb * RAM_PER_GB_WATTS)
    Energy (kWh) = Power (W) * Runtime (hours) / 1000
    Estimated CO2 (g) = Energy (kWh) * Carbon Intensity (gCO2/kWh)

All intermediate arithmetic keeps full floating-point precision; rounding is
applied only at presentation/serialization boundaries. Missing or invalid inputs
return None rather than being silently coerced to zero.
"""

from math import isfinite

from config import (
    BASE_PLATFORM_OVERHEAD_WATTS,
    CALCULATION_MODEL_VERSION,
    DEFAULT_CPU_CORES,
    DEFAULT_MEMORY_GB,
    DEFAULT_WORKLOAD_POWER_WATTS,
    RAM_PER_GB_WATTS,
    VCPU_ACTIVE_WATTS,
)

# Unified default power reference (kept as alias for backward compatibility).
DEFAULT_SERVERLESS_POWER_WATTS = DEFAULT_WORKLOAD_POWER_WATTS


def _to_valid_nonnegative_float(value):
    """Parse value as a finite non-negative float, returning None if missing or invalid."""
    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not isfinite(numeric) or numeric < 0:
        return None
    return numeric


def _to_valid_positive_float(value):
    """Parse value as a finite strictly-positive float, returning None if invalid."""
    numeric = _to_valid_nonnegative_float(value)
    if numeric is None or numeric <= 0:
        return None
    return numeric


def resolve_power_assumptions(cpu_cores=None, memory_gb=None, power_watts=None):
    """
    Resolve workload power assumptions consistently and explicitly.

    - If an explicit positive `power_watts` is supplied, record it as an explicit
      override.
    - Otherwise derive power from `cpu_cores`, `memory_gb`, and documented
      platform overhead (`config.py` defaults: 2 vCPU, 2 GB RAM -> 60.76 W).
    """
    explicit_power = _to_valid_positive_float(power_watts)
    resolved_cpu = _to_valid_positive_float(cpu_cores)
    resolved_mem = _to_valid_positive_float(memory_gb)

    effective_cpu = resolved_cpu if resolved_cpu is not None else DEFAULT_CPU_CORES
    effective_mem = resolved_mem if resolved_mem is not None else DEFAULT_MEMORY_GB

    if explicit_power is not None:
        effective_power = float(explicit_power)
        model_name = "explicit_override"
    else:
        effective_power = (
            BASE_PLATFORM_OVERHEAD_WATTS
            + (effective_cpu * VCPU_ACTIVE_WATTS)
            + (effective_mem * RAM_PER_GB_WATTS)
        )
        model_name = "component_derived"

    return {
        "power_watts": round(effective_power, 4),
        "cpu_cores": effective_cpu,
        "memory_gb": effective_mem,
        "power_model": model_name,
        "base_platform_overhead_watts": BASE_PLATFORM_OVERHEAD_WATTS,
        "vcpu_active_watts": VCPU_ACTIVE_WATTS,
        "ram_per_gb_watts": RAM_PER_GB_WATTS,
        "model_version": CALCULATION_MODEL_VERSION,
        "is_measured": False,
    }


def calculate_power_watts(cpu_cores=None, memory_gb=None, power_watts=None):
    """
    Calculate server or serverless instance power consumption in Watts.
    """
    assumptions = resolve_power_assumptions(
        cpu_cores=cpu_cores,
        memory_gb=memory_gb,
        power_watts=power_watts,
    )
    return round(assumptions["power_watts"], 2)


def calculate_energy_kwh(
    runtime_minutes,
    power_watts=None,
    cpu_cores=None,
    memory_gb=None,
    round_digits=None,
):
    """
    Energy (kWh) = Power (W) * Runtime (hours) / 1000.
    Returns None if runtime_minutes is missing or negative.
    Keeps full floating-point precision unless round_digits is specified.
    """
    runtime_val = _to_valid_nonnegative_float(runtime_minutes)
    if runtime_val is None:
        return None
    if runtime_val == 0:
        return 0.0

    assumptions = resolve_power_assumptions(
        cpu_cores=cpu_cores,
        memory_gb=memory_gb,
        power_watts=power_watts,
    )
    runtime_hours = runtime_val / 60.0
    energy_kwh = (assumptions["power_watts"] * runtime_hours) / 1000.0
    if round_digits is not None:
        return round(energy_kwh, round_digits)
    return energy_kwh


def calculate_co2_grams(energy_kwh, carbon_intensity_g_per_kwh, round_digits=3):
    """
    Estimated CO2 (g) = Energy (kWh) * Carbon Intensity (gCO2/kWh).
    Preserves valid 0.0 carbon intensity as 0.0 g CO2.
    Returns None when energy or carbon intensity is missing/invalid.
    """
    energy_val = _to_valid_nonnegative_float(energy_kwh)
    intensity_val = _to_valid_nonnegative_float(carbon_intensity_g_per_kwh)

    if energy_val is None or intensity_val is None:
        return None

    co2_grams = energy_val * intensity_val
    if round_digits is not None:
        return round(co2_grams, round_digits)
    return co2_grams


def calculate_workload_emissions(
    runtime_minutes,
    carbon_intensity,
    cpu_cores=None,
    memory_gb=None,
    power_watts=None,
):
    """
    Complete estimated emissions profile for a workload.
    Uses unrounded energy internally before computing CO2, and explicitly records
    the power assumptions and estimation basis.
    Distinguishes missing/unavailable carbon intensity (None) from a valid 0.0 reading.
    """
    assumptions = resolve_power_assumptions(
        cpu_cores=cpu_cores,
        memory_gb=memory_gb,
        power_watts=power_watts,
    )
    raw_energy = calculate_energy_kwh(
        runtime_minutes=runtime_minutes,
        power_watts=assumptions["power_watts"],
        round_digits=None,
    )
    intensity_val = _to_valid_nonnegative_float(carbon_intensity)
    co2 = calculate_co2_grams(raw_energy, intensity_val, round_digits=3)

    return {
        "runtime_minutes": runtime_minutes,
        "power_watts": assumptions["power_watts"],
        "power_assumptions": assumptions,
        "energy_kwh": round(raw_energy, 6) if raw_energy is not None else None,
        "raw_energy_kwh": raw_energy,
        "carbon_intensity": round(intensity_val, 3) if intensity_val is not None else None,
        "carbon_intensity_available": intensity_val is not None,
        "estimated_co2_grams": co2,
        "is_estimate": True,
        "estimation_basis": "component_power_model_and_grid_intensity",
    }
