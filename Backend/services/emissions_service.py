"""
Emissions and Energy Calculation Service (Module 8).

Scientific Formula:
    Energy (kWh) = Power (W) * Runtime (hours) / 1000
    Estimated CO2 (g) = Energy (kWh) * Carbon Intensity (gCO2/kWh)
"""

from math import isfinite

# Hardware power consumption reference constants
BASE_PLATFORM_OVERHEAD_WATTS = 10.0      # Server motherboard / network interface
VCPU_ACTIVE_WATTS = 25.0                 # Per active vCPU core (modern x86_64 server)
RAM_PER_GB_WATTS = 0.38                  # DDR4/DDR5 enterprise memory per GB
DEFAULT_SERVERLESS_POWER_WATTS = 500.0   # Compact container baseline (0.5 kW)
DEFAULT_WORKLOAD_POWER_WATTS = 1500.0    # Scheduler workload baseline (1.5 kW)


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


def calculate_power_watts(cpu_cores=2, memory_gb=2, power_watts=None):
    """
    Calculate server or serverless instance power consumption in Watts.
    """
    if power_watts is not None and power_watts > 0:
        return float(power_watts)

    # Dynamic hardware component power model
    return round(
        BASE_PLATFORM_OVERHEAD_WATTS
        + (float(cpu_cores) * VCPU_ACTIVE_WATTS)
        + (float(memory_gb) * RAM_PER_GB_WATTS),
        2
    )


def calculate_energy_kwh(runtime_minutes, power_watts=None, cpu_cores=2, memory_gb=2):
    """
    Energy (kWh) = Power (W) * Runtime (hours) / 1000.
    Returns None if runtime_minutes is missing or negative.
    """
    runtime_val = _to_valid_nonnegative_float(runtime_minutes)
    if runtime_val is None:
        return None
    if runtime_val == 0:
        return 0.0

    power_w = calculate_power_watts(
        cpu_cores=cpu_cores,
        memory_gb=memory_gb,
        power_watts=power_watts
    )
    runtime_hours = runtime_val / 60.0
    energy_kwh = (power_w * runtime_hours) / 1000.0
    return round(energy_kwh, 4)


def calculate_co2_grams(energy_kwh, carbon_intensity_g_per_kwh):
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
    return round(co2_grams, 3)


def calculate_workload_emissions(
    runtime_minutes,
    carbon_intensity,
    cpu_cores=2,
    memory_gb=2,
    power_watts=500.0
):
    """
    Complete emissions profile for a workload.
    Distinguishes missing/unavailable carbon intensity (None) from a valid 0.0 reading.
    """
    energy = calculate_energy_kwh(
        runtime_minutes=runtime_minutes,
        power_watts=power_watts,
        cpu_cores=cpu_cores,
        memory_gb=memory_gb
    )
    intensity_val = _to_valid_nonnegative_float(carbon_intensity)
    co2 = calculate_co2_grams(energy, intensity_val)

    return {
        "runtime_minutes": runtime_minutes,
        "power_watts": power_watts,
        "energy_kwh": energy,
        "carbon_intensity": round(intensity_val, 3) if intensity_val is not None else None,
        "carbon_intensity_available": intensity_val is not None,
        "estimated_co2_grams": co2
    }
