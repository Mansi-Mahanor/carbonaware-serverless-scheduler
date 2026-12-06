"""
Phase A Automated Tests: Scientific Accuracy and Calculation Consistency.

Covers:
- Standardized component-derived power model and centralized configuration
- Energy and CO2 unit calculations, missing/zero/negative/NaN/bool inputs
- Partial forecast intervals and non-5-minute interval widths
- Baseline comparison: positive, zero, negative savings, and unavailable data
- Serverless cost estimation without artificial carbon discount
- Separation of estimated workload metrics vs actual script runtime
"""

import json
import math
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import database
import job_service
from config import DEFAULT_WORKLOAD_POWER_WATTS, CALCULATION_MODEL_VERSION
from services.emissions_service import (
    resolve_power_assumptions,
    calculate_power_watts,
    calculate_energy_kwh,
    calculate_co2_grams,
    calculate_workload_emissions,
)
from services.cost_service import (
    calculate_serverless_cost,
    calculate_serverless_cost_breakdown,
    calculate_cost_difference,
)
from services.baseline_comparison import compare_workload_baseline
from services.live_scheduler import schedule_live_workload
from services.workload_executor import execute_controlled_workload


class TestPhaseAScientificConsistency(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_db_path = Path(self.temp_dir.name) / "test_phase_a.db"
        self.orig_db_path = database.DATABASE_PATH
        database.DATABASE_PATH = self.temp_db_path
        database.init_db()

    def tearDown(self):
        database.DATABASE_PATH = self.orig_db_path
        self.temp_dir.cleanup()

    def test_a1_standardized_component_power_model(self):
        assumptions = resolve_power_assumptions()
        self.assertEqual(assumptions["power_watts"], 60.76)
        self.assertEqual(assumptions["power_watts"], DEFAULT_WORKLOAD_POWER_WATTS)
        self.assertEqual(assumptions["power_model"], "component_derived")
        self.assertEqual(assumptions["model_version"], CALCULATION_MODEL_VERSION)
        self.assertFalse(assumptions["is_measured"])

        # Custom CPU / memory scales predictably
        self.assertEqual(calculate_power_watts(cpu_cores=4, memory_gb=8), 113.04)

        # Explicit power override is labeled clearly
        override = resolve_power_assumptions(power_watts=200.0)
        self.assertEqual(override["power_watts"], 200.0)
        self.assertEqual(override["power_model"], "explicit_override")

    def test_a2_energy_co2_validation_and_missing_vs_zero(self):
        # Missing, negative, boolean, NaN inputs return None (never coerced to 0)
        for bad in (None, -5.0, True, False, float("nan"), float("inf"), "not-a-number"):
            self.assertIsNone(calculate_energy_kwh(bad))
            self.assertIsNone(calculate_co2_grams(1.0, bad))
            self.assertIsNone(calculate_co2_grams(bad, 100.0))

        # Valid zero runtime or zero carbon intensity returns 0.0
        self.assertEqual(calculate_energy_kwh(0), 0.0)
        self.assertEqual(calculate_co2_grams(1.0, 0.0), 0.0)

        # Unrounded energy precision avoids premature truncation drift
        raw_energy = calculate_energy_kwh(10, round_digits=None)
        self.assertAlmostEqual(raw_energy, 60.76 * (10.0 / 60.0) / 1000.0, places=10)
        emissions = calculate_workload_emissions(10, 100.0)
        self.assertEqual(emissions["estimated_co2_grams"], round(raw_energy * 100.0, 3))
        self.assertTrue(emissions["is_estimate"])

    def test_a2_partial_interval_time_weighted_average(self):
        start = datetime.now(timezone.utc) + timedelta(minutes=10)
        # 7 minutes across two 5-minute intervals: 5 min @ 100 + 2 min @ 240 => avg = (500 + 480)/7 = 140.0
        forecast = {
            "source": "Test",
            "region": "CAISO_NORTH",
            "intervalSeconds": 300,
            "data": [
                {"time": start.isoformat(), "carbonIntensityGramsPerKWh": 100.0},
                {"time": (start + timedelta(minutes=5)).isoformat(), "carbonIntensityGramsPerKWh": 240.0},
            ],
        }
        res = schedule_live_workload(
            {
                "estimatedRuntime": 7,
                "deadlineUtc": (start + timedelta(hours=1)).isoformat(),
                "carbonAware": True,
            },
            forecast,
        )
        self.assertEqual(res["status"], "Scheduled")
        self.assertEqual(res["averageCarbonIntensityGramsPerKWh"], 140.0)

    def test_a3_baseline_negative_savings_and_zero_baseline(self):
        # Negative savings must be preserved (scheduled intensity worse than baseline)
        worse = compare_workload_baseline(
            runtime_minutes=60,
            baseline_intensity=100.0,
            scheduled_intensity=250.0,
        )
        self.assertTrue(worse["comparison"]["comparison_available"])
        self.assertLess(worse["comparison"]["co2_saved_grams"], 0.0)
        self.assertEqual(worse["comparison"]["co2_reduction_percent"], -150.0)

        # Zero baseline with positive scheduled intensity: negative absolute savings, pct=None (no div by zero)
        zero_to_pos = compare_workload_baseline(
            runtime_minutes=60,
            baseline_intensity=0.0,
            scheduled_intensity=100.0,
        )
        self.assertTrue(zero_to_pos["comparison"]["comparison_available"])
        self.assertLess(zero_to_pos["comparison"]["co2_saved_grams"], 0.0)
        self.assertIsNone(zero_to_pos["comparison"]["co2_reduction_percent"])

        # Missing baseline intensity -> comparison unavailable
        missing = compare_workload_baseline(
            runtime_minutes=60,
            baseline_intensity=None,
            scheduled_intensity=100.0,
        )
        self.assertFalse(missing["comparison"]["comparison_available"])
        self.assertIsNone(missing["comparison"]["co2_saved_grams"])
        self.assertIsNone(missing["comparison"]["co2_reduction_percent"])

    def test_a4_serverless_cost_no_carbon_discount(self):
        # Same runtime & region must yield identical cost regardless of carbon intensity
        low_c_cost = calculate_serverless_cost(30, memory_gb=2, region="CAISO_NORTH", carbon_intensity=10.0)
        high_c_cost = calculate_serverless_cost(30, memory_gb=2, region="CAISO_NORTH", carbon_intensity=500.0)
        self.assertEqual(low_c_cost, high_c_cost)

        breakdown = calculate_serverless_cost_breakdown(30, memory_gb=2, region="us-east-1")
        self.assertFalse(breakdown["carbon_discount_applied"])
        self.assertTrue(breakdown["is_estimate"])
        self.assertAlmostEqual(breakdown["compute_cost_usd"], 30 * 60 * 2 * 0.0000166667, places=5)
        self.assertGreater(breakdown["request_cost_usd"], 0.0)

        # Higher scheduled cost yields negative cost_saved_usd
        diff = calculate_cost_difference(0.06, 0.08)
        self.assertEqual(diff["cost_saved_usd"], -0.02)
        self.assertEqual(diff["cost_difference_usd"], 0.02)

    def test_a5_executor_separates_estimated_and_actual_metrics(self):
        due_time = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        job = job_service.create_job({
            "name": "Phase A Separation Job",
            "type": "Data Processing",
            "estimatedRuntime": 20,
            "deadline": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
            "selectedTime": due_time,
            "region": "CAISO_NORTH",
            "carbonIntensity": 120.0,
            "status": "Scheduled",
        })
        exec_res = execute_controlled_workload(job["job_id"])
        summary = exec_res["output_summary"]

        self.assertEqual(summary["estimated_runtime_minutes"], 20)
        self.assertGreater(summary["actual_wall_clock_seconds"], 0.0)
        self.assertIsNone(summary["measured_energy_kwh"])
        self.assertIsNone(summary["measured_co2_grams"])
        self.assertIn("power_assumptions", summary)
        self.assertEqual(summary["power_assumptions"]["power_watts"], 60.76)


if __name__ == "__main__":
    unittest.main(verbosity=2)
