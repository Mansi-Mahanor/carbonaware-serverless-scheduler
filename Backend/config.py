"""
Centralized Configuration for Carbon-Aware Serverless Workload Scheduler.

Single source of truth for:
1. Hardware Power & Energy Estimation Model (Module 8)
2. Serverless Pricing & Cost Estimation Assumptions (Module 10)
3. Multi-Objective Optimization Weights (Module 12)
4. Supported Cloud & Grid Balancing Authority Regions (Module 11)
5. Forecasting & Execution Defaults
"""

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# ==============================================================================
# 1. POWER & ENERGY ESTIMATION MODEL
# ==============================================================================
# Component-derived serverless compute power model:
#   P_total (W) = BASE_PLATFORM_OVERHEAD_WATTS
#                 + (cpu_cores * VCPU_ACTIVE_WATTS)
#                 + (memory_gb * RAM_PER_GB_WATTS)
#
# Reasoning:
# - Serverless functions run on shared multi-tenant hosts; attributing a full
#   physical server (e.g., 500 W or 1500 W) to a single 2-GB container inflates
#   energy and CO2 by 8x-25x and conflicts with 2-GB serverless cost assumptions.
# - Using documented per-vCPU, per-GB DRAM, and proportional platform overhead
#   aligns the energy model directly with the serverless resource profile
#   (default: 2 vCPU, 2 GB RAM -> 10.0 + 50.0 + 0.76 = 60.76 W).
# - Callers may override cpu_cores, memory_gb, or explicit power_watts per job,
#   and the exact assumptions used are recorded alongside every calculation.

CALCULATION_MODEL_VERSION = "2.0-component-power"

BASE_PLATFORM_OVERHEAD_WATTS = float(os.getenv("BASE_PLATFORM_OVERHEAD_WATTS", "10.0"))
VCPU_ACTIVE_WATTS = float(os.getenv("VCPU_ACTIVE_WATTS", "25.0"))
RAM_PER_GB_WATTS = float(os.getenv("RAM_PER_GB_WATTS", "0.38"))

DEFAULT_CPU_CORES = float(os.getenv("DEFAULT_CPU_CORES", "2.0"))
DEFAULT_MEMORY_GB = float(os.getenv("DEFAULT_MEMORY_GB", "2.0"))

DEFAULT_WORKLOAD_POWER_WATTS = round(
    BASE_PLATFORM_OVERHEAD_WATTS
    + (DEFAULT_CPU_CORES * VCPU_ACTIVE_WATTS)
    + (DEFAULT_MEMORY_GB * RAM_PER_GB_WATTS),
    2,
)

# ==============================================================================
# 2. SERVERLESS COST ESTIMATION MODEL (AWS LAMBDA X86 REFERENCE)
# ==============================================================================
# Standard AWS Lambda x86 reference pricing:
# - Compute: $0.0000166667 per GB-second ($0.001 per GB-minute) in us-east-1
# - Requests: $0.0000002 per invocation ($0.20 per 1M requests)
# - Regional pricing multipliers reflect documented AWS Lambda regional tier
#   differences (e.g., us-west-1 N. California Tier-2 compute pricing is ~1.11x
#   us-east-1 Tier-1 pricing; eu-west-1 / ap-south-1 match Tier-1 compute base).
# - Note: AWS Lambda does NOT provide a grid-carbon or off-peak discount. Cost
#   is strictly independent of grid carbon intensity.

BASE_GB_SECOND_RATE_USD = float(os.getenv("BASE_GB_SECOND_RATE_USD", "0.0000166667"))
REQUEST_FEE_USD = float(os.getenv("REQUEST_FEE_USD", "0.0000002"))

REGIONAL_COST_MULTIPLIERS = {
    "CAISO_NORTH": 1.11,     # AWS us-west-1 (N. California) reference tier
    "us-west-1": 1.11,
    "US_WEST_2": 1.00,       # AWS us-west-2 (Oregon)
    "us-west-2": 1.00,
    "PJM_ROANOKE": 1.00,     # AWS us-east-1 (N. Virginia)
    "us-east-1": 1.00,
    "US East": 1.00,
    "ERCOT_EASTTX": 1.00,    # Texas grid reference
    "NYISO_NYC": 1.00,
    "IE": 1.00,              # AWS eu-west-1 (Ireland)
    "eu-west-1": 1.00,
    "Europe": 1.00,
    "ap-south-1": 1.00,      # AWS ap-south-1 (Mumbai)
    "Mumbai": 1.00,
    "ap-southeast-1": 1.00,  # AWS ap-southeast-1 (Singapore)
    "Singapore": 1.00,
    "ap-northeast-1": 1.00,  # AWS ap-northeast-1 (Tokyo)
    "Tokyo": 1.00,
}

# ==============================================================================
# 3. MULTI-OBJECTIVE OPTIMIZATION WEIGHTS
# ==============================================================================
OBJECTIVE_WEIGHTS = {
    "Carbon": {"carbon": 0.70, "cost": 0.15, "delay": 0.15},
    "Cost": {"carbon": 0.15, "cost": 0.70, "delay": 0.15},
    "Balanced": {"carbon": 0.40, "cost": 0.40, "delay": 0.20},
}

OBJECTIVE_ALIASES = {
    "carbon": "Carbon",
    "carbon priority": "Carbon",
    "cost": "Cost",
    "cost priority": "Cost",
    "balanced": "Balanced",
}


def normalize_objective_name(objective):
    """Map canonical and legacy objective names to ('Carbon' | 'Cost' | 'Balanced')."""
    if not objective or not isinstance(objective, str):
        return "Carbon"
    cleaned = " ".join(objective.strip().lower().split())
    return OBJECTIVE_ALIASES.get(cleaned, "Balanced")


# ==============================================================================
# 4. SUPPORTED CLOUD & WATTTIME GRID REGIONS
# ==============================================================================
# Maps region identifiers used in API/UI to WattTime Balancing Authority codes,
# AWS cloud regions, network latency assumptions, and cross-region transfer costs.
SUPPORTED_REGIONS = {
    "CAISO_NORTH": {
        "id": "CAISO_NORTH",
        "watttime_region": "CAISO_NORTH",
        "name": "Northern California (CAISO_NORTH)",
        "cloud_region": "us-west-1",
        "timezone": "America/Los_Angeles",
        "latency_ms": 20,
        "transfer_cost_per_gb": 0.00,
        "cost_multiplier": REGIONAL_COST_MULTIPLIERS["CAISO_NORTH"],
        "live_capable": True,
    },
    "PJM_ROANOKE": {
        "id": "PJM_ROANOKE",
        "watttime_region": "PJM_ROANOKE",
        "name": "US East — Virginia (PJM_ROANOKE / us-east-1)",
        "cloud_region": "us-east-1",
        "timezone": "America/New_York",
        "latency_ms": 65,
        "transfer_cost_per_gb": 0.02,
        "cost_multiplier": REGIONAL_COST_MULTIPLIERS["us-east-1"],
        "live_capable": True,
    },
    "ERCOT_EASTTX": {
        "id": "ERCOT_EASTTX",
        "watttime_region": "ERCOT_EASTTX",
        "name": "US South — Texas (ERCOT_EASTTX)",
        "cloud_region": "us-east-2",
        "timezone": "America/Chicago",
        "latency_ms": 55,
        "transfer_cost_per_gb": 0.02,
        "cost_multiplier": REGIONAL_COST_MULTIPLIERS["ERCOT_EASTTX"],
        "live_capable": True,
    },
    "IE": {
        "id": "IE",
        "watttime_region": "IE",
        "name": "Europe — Ireland (IE / eu-west-1)",
        "cloud_region": "eu-west-1",
        "timezone": "Europe/Dublin",
        "latency_ms": 140,
        "transfer_cost_per_gb": 0.02,
        "cost_multiplier": REGIONAL_COST_MULTIPLIERS["eu-west-1"],
        "live_capable": True,
    },
}

# Backward-compatible aliases accepted by API callers
REGION_ID_ALIASES = {
    "CAISO_NORTH": "CAISO_NORTH",
    "us-west-1": "CAISO_NORTH",
    "PJM_ROANOKE": "PJM_ROANOKE",
    "us-east-1": "PJM_ROANOKE",
    "US East": "PJM_ROANOKE",
    "US East (us-east-1)": "PJM_ROANOKE",
    "ERCOT_EASTTX": "ERCOT_EASTTX",
    "us-east-2": "ERCOT_EASTTX",
    "IE": "IE",
    "eu-west-1": "IE",
    "Europe": "IE",
}

DEFAULT_REGION = os.getenv("DEFAULT_REGION", "CAISO_NORTH")
DEFAULT_FORECAST_INTERVAL_SECONDS = int(os.getenv("DEFAULT_FORECAST_INTERVAL_SECONDS", "300"))
DEFAULT_FORECAST_HORIZON_HOURS = int(os.getenv("DEFAULT_FORECAST_HORIZON_HOURS", "24"))
