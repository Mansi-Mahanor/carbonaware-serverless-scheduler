"""
Cloud Serverless Cost Estimation Service (Module 10).

Industry Standard Pricing (AWS Lambda x86 Reference):
    - Compute cost: $0.0000166667 per GB-second ($0.001 per GB-minute) in us-east-1
    - Request invocation cost: $0.0000002 per invocation
    - Documented regional pricing multipliers (e.g. us-west-1 Tier-2 = 1.11x)
    - Optional inter-region data transfer fee ($/GB) when moving data cross-region

Important Scientific Policy:
    AWS Lambda does NOT provide a carbon-based or off-peak discount.
    Cost estimation is strictly independent of grid carbon intensity.
"""

from math import isfinite

from config import (
    BASE_GB_SECOND_RATE_USD,
    DEFAULT_MEMORY_GB,
    REGIONAL_COST_MULTIPLIERS,
    REQUEST_FEE_USD,
)


def _parse_valid_cost(value):
    """Parse cost as a finite float; return None when missing or invalid."""
    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not isfinite(numeric):
        return None
    return numeric


def _parse_valid_nonnegative(value):
    parsed = _parse_valid_cost(value)
    if parsed is None or parsed < 0:
        return None
    return parsed


def calculate_serverless_cost_breakdown(
    runtime_minutes,
    memory_gb=None,
    region="CAISO_NORTH",
    data_size_gb=0.0,
    transfer_cost_per_gb=0.0,
):
    """
    Calculate detailed estimated cloud serverless execution cost in USD.
    Separates compute, invocation request, and cross-region transfer fees.
    Returns None-valued breakdown if runtime_minutes is invalid/negative.
    """
    runtime_val = _parse_valid_nonnegative(runtime_minutes)
    if runtime_val is None:
        return {
            "compute_cost_usd": None,
            "request_cost_usd": None,
            "transfer_cost_usd": None,
            "total_cost_usd": None,
            "regional_multiplier": REGIONAL_COST_MULTIPLIERS.get(region, 1.0),
            "memory_gb": memory_gb if memory_gb is not None else DEFAULT_MEMORY_GB,
            "gb_seconds": None,
            "is_estimate": True,
            "pricing_model": "aws_lambda_x86_reference",
            "carbon_discount_applied": False,
        }

    mem_val = _parse_valid_nonnegative(memory_gb)
    if mem_val is None or mem_val <= 0:
        mem_val = DEFAULT_MEMORY_GB

    multiplier = REGIONAL_COST_MULTIPLIERS.get(region, 1.0)
    data_gb = _parse_valid_nonnegative(data_size_gb) or 0.0
    egress_rate = _parse_valid_nonnegative(transfer_cost_per_gb) or 0.0
    transfer_cost = data_gb * egress_rate

    if runtime_val == 0:
        return {
            "compute_cost_usd": 0.0,
            "request_cost_usd": 0.0,
            "transfer_cost_usd": round(transfer_cost, 6),
            "total_cost_usd": round(transfer_cost, 6),
            "regional_multiplier": multiplier,
            "memory_gb": mem_val,
            "gb_seconds": 0.0,
            "is_estimate": True,
            "pricing_model": "aws_lambda_x86_reference",
            "carbon_discount_applied": False,
        }

    runtime_seconds = runtime_val * 60.0
    gb_seconds = runtime_seconds * mem_val
    compute_cost = gb_seconds * BASE_GB_SECOND_RATE_USD * multiplier
    request_cost = REQUEST_FEE_USD * multiplier
    total_cost = compute_cost + request_cost + transfer_cost

    return {
        "compute_cost_usd": round(compute_cost, 6),
        "request_cost_usd": round(request_cost, 7),
        "transfer_cost_usd": round(transfer_cost, 6),
        "total_cost_usd": round(total_cost, 6),
        "regional_multiplier": multiplier,
        "memory_gb": mem_val,
        "gb_seconds": round(gb_seconds, 2),
        "is_estimate": True,
        "pricing_model": "aws_lambda_x86_reference",
        "carbon_discount_applied": False,
    }


def calculate_serverless_cost(
    runtime_minutes,
    memory_gb=None,
    region="CAISO_NORTH",
    carbon_intensity=None,
    data_size_gb=0.0,
    transfer_cost_per_gb=0.0,
):
    """
    Calculate the estimated cloud serverless execution cost in USD.
    `carbon_intensity` is accepted only for backward signature compatibility and
    does NOT alter the cost (no synthetic carbon discount).
    """
    _ = carbon_intensity  # Explicitly unused: cost is independent of grid carbon intensity.
    breakdown = calculate_serverless_cost_breakdown(
        runtime_minutes=runtime_minutes,
        memory_gb=memory_gb,
        region=region,
        data_size_gb=data_size_gb,
        transfer_cost_per_gb=transfer_cost_per_gb,
    )
    return breakdown["total_cost_usd"]


def calculate_cost_difference(baseline_cost, scheduled_cost):
    """
    Compare baseline immediate cost vs scheduled cost.
    Handles None / invalid costs cleanly without turning missing inputs into 0.0.
    Preserves signed savings (negative cost_saved_usd indicates higher scheduled cost).
    """
    b = _parse_valid_nonnegative(baseline_cost)
    s = _parse_valid_nonnegative(scheduled_cost)

    if b is None or s is None:
        return {
            "baseline_cost_usd": b,
            "scheduled_cost_usd": s,
            "cost_saved_usd": None,
            "cost_difference_usd": None,
            "cost_savings_percent": None,
            "cost_comparison_available": False,
        }

    saved = round(b - s, 6)
    diff = round(s - b, 6)
    if b > 0:
        pct = round(((b - s) / b * 100.0), 2)
    elif s == 0:
        pct = 0.0
    else:
        pct = None

    return {
        "baseline_cost_usd": b,
        "scheduled_cost_usd": s,
        "cost_saved_usd": saved,
        "cost_difference_usd": diff,
        "cost_savings_percent": pct,
        "cost_comparison_available": True,
    }
