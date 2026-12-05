"""
Cloud Serverless Cost Calculation Service (Module 10).

Industry Standard Pricing (AWS Lambda Tier Benchmark):
    - Compute cost: $0.0000166667 per GB-second ($0.001 per GB-minute)
    - Request invocation cost: $0.0000002 per invocation
    - Regional variations reflecting cloud infrastructure cost differences
    - Off-peak / flexible spot scheduling discount (10-15%)
"""

from math import isfinite

REGIONAL_COST_MULTIPLIERS = {
    "us-east-1": 1.00,
    "US East": 1.00,
    "CAISO_NORTH": 1.05,
    "us-west-1": 1.05,
    "ap-south-1": 1.08,
    "Mumbai": 1.08,
    "eu-west-1": 1.10,
    "Europe": 1.10,
    "ap-southeast-1": 1.12,
    "Singapore": 1.12,
    "ap-northeast-1": 1.14,
    "Tokyo": 1.14,
}

BASE_GB_SECOND_RATE_USD = 0.0000166667
REQUEST_FEE_USD = 0.0000002


def _parse_valid_cost(value):
    """Parse cost as a finite non-negative float; return None when missing or invalid."""
    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not isfinite(numeric) or numeric < 0:
        return None
    return numeric


def calculate_serverless_cost(runtime_minutes, memory_gb=2, region="CAISO_NORTH", carbon_intensity=None):
    """
    Calculate the estimated cloud serverless execution cost in USD.
    Applies regional multiplier and dynamic off-peak grid discount.
    """
    if not runtime_minutes or runtime_minutes <= 0:
        return 0.0

    runtime_seconds = float(runtime_minutes) * 60.0
    gb_seconds = runtime_seconds * float(memory_gb)
    compute_cost = gb_seconds * BASE_GB_SECOND_RATE_USD

    multiplier = REGIONAL_COST_MULTIPLIERS.get(region, 1.05)
    total_cost = (compute_cost + REQUEST_FEE_USD) * multiplier

    # Optional off-peak / high renewable discount (up to 12% savings)
    if carbon_intensity is not None and carbon_intensity <= 135:
        total_cost *= 0.88

    return round(total_cost, 5)


def calculate_cost_difference(baseline_cost, scheduled_cost):
    """
    Compare baseline immediate cost vs scheduled carbon-aware cost.
    Handles None / invalid costs cleanly without turning missing inputs into 0.0.
    Returns:
        dict with baseline_cost_usd, scheduled_cost_usd, cost_saved_usd,
        cost_difference_usd, cost_savings_percent, cost_comparison_available
    """
    b = _parse_valid_cost(baseline_cost)
    s = _parse_valid_cost(scheduled_cost)

    if b is None or s is None:
        return {
            "baseline_cost_usd": b,
            "scheduled_cost_usd": s,
            "cost_saved_usd": None,
            "cost_difference_usd": None,
            "cost_savings_percent": None,
            "cost_comparison_available": False,
        }

    saved = round(max(0.0, b - s), 5)
    diff = round(s - b, 5)
    pct = round(((b - s) / b * 100.0), 2) if b > 0 else 0.0

    return {
        "baseline_cost_usd": b,
        "scheduled_cost_usd": s,
        "cost_saved_usd": saved,
        "cost_difference_usd": diff,
        "cost_savings_percent": pct,
        "cost_comparison_available": True,
    }
