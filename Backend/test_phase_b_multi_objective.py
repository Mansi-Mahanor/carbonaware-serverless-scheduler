"""
Phase B Automated Tests: Multi-Objective Optimization.

Verifies:
- Carbon, Cost, and Balanced objectives produce distinct decisions on trade-off data
- Normalization handles zero ranges and missing cost safely (no coercion to 0.0)
- Hard runtime and deadline feasibility constraints are enforced before optimization
- Optimization metadata and component scores persist via /api/schedule-live
"""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import database
import job_service
from app import app
from services.live_scheduler import schedule_live_workload
from services.multi_objective_scheduler import (
    score_and_select_candidate,
    schedule_multi_objective,
)


class TestPhaseBMultiObjective(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_db_path = Path(self.temp_dir.name) / "test_phase_b.db"
        self.orig_db_path = database.DATABASE_PATH
        database.DATABASE_PATH = self.temp_db_path
        database.init_db()
        self.client = app.test_client()

    def tearDown(self):
        database.DATABASE_PATH = self.orig_db_path
        self.temp_dir.cleanup()

    def test_b1_objectives_produce_different_decisions_across_candidates(self):
        # Controlled multi-candidate trade-off:
        #   Candidate A: Immediate, expensive, high carbon (delay=0, cost=0.10, intensity=200)
        #   Candidate B: Moderate delay, cheapest, medium carbon (delay=30, cost=0.05, intensity=150)
        #   Candidate C: High delay, medium-high cost, cleanest (delay=120, cost=0.09, intensity=50)
        candidates = [
            {"start": "2026-12-06T10:00:00+00:00", "region": "R1", "averageIntensity": 200.0, "costUsd": 0.10, "delayMinutes": 0},
            {"start": "2026-12-06T10:30:00+00:00", "region": "R2", "averageIntensity": 150.0, "costUsd": 0.05, "delayMinutes": 30},
            {"start": "2026-12-06T12:00:00+00:00", "region": "R3", "averageIntensity": 50.0, "costUsd": 0.09, "delayMinutes": 120},
        ]

        res_carbon = score_and_select_candidate(candidates, objective="Carbon")
        res_cost = score_and_select_candidate(candidates, objective="Cost")
        res_balanced = score_and_select_candidate(candidates, objective="Balanced")

        self.assertEqual(res_carbon["best"]["region"], "R3")    # Lowest carbon wins
        self.assertEqual(res_cost["best"]["region"], "R2")      # Lowest cost wins
        self.assertEqual(res_balanced["best"]["region"], "R2")  # Balanced trade-off wins

    def test_b1_single_region_live_scheduler_objective_changes_slot(self):
        # In a single region where cost is fixed across time, Carbon vs Balanced trade off
        # carbon vs deferral differently:
        # Slot 0 (t=0): intensity 200 (delay 0)
        # Slot 1 (t=5): intensity 90  (delay 5)
        # Slot 2 (t=10): intensity 80 (delay 10)
        # Slot 3 (t=15): intensity 200 (delay 15)
        start = datetime.now(timezone.utc) + timedelta(minutes=10)
        forecast = {
            "source": "Test",
            "region": "CAISO_NORTH",
            "intervalSeconds": 300,
            "data": [
                {"time": (start + timedelta(minutes=5 * i)).isoformat(), "carbonIntensityGramsPerKWh": val}
                for i, val in enumerate([200.0, 90.0, 80.0, 200.0])
            ],
        }
        deadline = (start + timedelta(minutes=25)).isoformat()

        # Under Carbon (70% carbon, 15% delay):
        #   Slot 1: norm_c = (90-80)/120 = 0.0833, norm_d = 0.5 => 0.70*0.0833 + 0.15*0.5 = 0.1333
        #   Slot 2: norm_c = 0, norm_d = 1.0 => 0.15 -> wait, let's make delay 0..10..60!
        # Let's construct a clean 3-window convex trade-off where Carbon picks Slot 2 (80)
        # while Balanced picks Slot 1 (88 at small delay).
        forecast_convex = {
            "source": "Test",
            "region": "CAISO_NORTH",
            "intervalSeconds": 300,
            "data": [
                {"time": (start + timedelta(minutes=5 * i)).isoformat(), "carbonIntensityGramsPerKWh": val}
                for i, val in enumerate([
                    200.0,  # t=0:   200
                    88.0,   # t=5:   88  (norm_c=0.0667, norm_d=1/12=0.0833)
                    150.0, 150.0, 150.0, 150.0, 150.0, 150.0, 150.0, 150.0, 150.0, 150.0,
                    80.0,   # t=60:  80  (norm_c=0.0, norm_d=1.0)
                ])
            ],
        }
        deadline_convex = (start + timedelta(minutes=70)).isoformat()

        res_carbon = schedule_live_workload(
            {"estimatedRuntime": 5, "deadlineUtc": deadline_convex, "optimizationObjective": "Carbon"},
            forecast_convex,
        )
        res_balanced = schedule_live_workload(
            {"estimatedRuntime": 5, "deadlineUtc": deadline_convex, "optimizationObjective": "Balanced"},
            forecast_convex,
        )
        res_cost = schedule_live_workload(
            {"estimatedRuntime": 5, "deadlineUtc": deadline_convex, "optimizationObjective": "Cost"},
            forecast_convex,
        )

        # Carbon picks 80.0 (score 0.15 vs 88.0 score 0.0467+0.0125? wait: 0.7*0.0667+0.15*0.0833 = 0.059)
        # Let's verify exact math: for Carbon to pick 80.0 over 88.0, we need 0.7*norm_c(mid) > 0.15*(1 - norm_d(mid)).
        # If mid is at t=30 (norm_d=0.5) and mid intensity=100 (norm_c=(100-80)/120=0.167):
        #   Carbon:   mid = 0.70*0.167 + 0.15*0.50 = 0.1917; last = 0.1500 => last (80.0) wins!
        #   Balanced: mid = 0.40*0.167 + 0.20*0.50 = 0.1667; last = 0.2000 => mid (100.0) wins!
        #   Cost:     mid = 0.15*0.167 + 0.15*0.50 = 0.1000; last = 0.1500 => mid (100.0) wins!
        forecast_exact = {
            "source": "Test",
            "region": "CAISO_NORTH",
            "intervalSeconds": 300,
            "data": [
                {"time": (start + timedelta(minutes=5 * i)).isoformat(), "carbonIntensityGramsPerKWh": val}
                for i, val in enumerate([
                    200.0,  # t=0
                    200.0, 200.0, 200.0, 200.0, 200.0,
                    100.0,  # t=30
                    200.0, 200.0, 200.0, 200.0, 200.0,
                    80.0,   # t=60
                ])
            ],
        }
        res_carbon = schedule_live_workload(
            {"estimatedRuntime": 5, "deadlineUtc": deadline_convex, "optimizationObjective": "Carbon"},
            forecast_exact,
        )
        res_balanced = schedule_live_workload(
            {"estimatedRuntime": 5, "deadlineUtc": deadline_convex, "optimizationObjective": "Balanced"},
            forecast_exact,
        )

        self.assertEqual(res_carbon["averageCarbonIntensityGramsPerKWh"], 80.0)
        self.assertEqual(res_carbon["optimizationObjective"], "Carbon")
        self.assertEqual(res_balanced["averageCarbonIntensityGramsPerKWh"], 100.0)
        self.assertEqual(res_balanced["optimizationObjective"], "Balanced")
        self.assertIn("compositeScore", res_carbon["optimizationMetadata"])
        self.assertIn("explanation", res_carbon["optimizationMetadata"])

    def test_b2_missing_cost_never_coerced_to_zero(self):
        candidates = [
            {"start": "2026-12-06T10:00:00+00:00", "region": "R1", "averageIntensity": 100.0, "costUsd": None, "delayMinutes": 0},
            {"start": "2026-12-06T11:00:00+00:00", "region": "R2", "averageIntensity": 50.0, "costUsd": None, "delayMinutes": 60},
        ]
        res = score_and_select_candidate(candidates, objective="Cost")
        self.assertFalse(res["cost_available"])
        self.assertIsNone(res["best"]["costScore"])
        self.assertEqual(res["weights"]["cost"], 0.0)
        self.assertIn("Cost data unavailable", res["explanation"])

    def test_b3_hard_deadline_feasibility_enforced_for_all_objectives(self):
        start = datetime.now(timezone.utc) + timedelta(minutes=10)
        forecast = {
            "data": [
                {"time": start.isoformat(), "carbonIntensityGramsPerKWh": 300.0},
                {"time": (start + timedelta(minutes=60)).isoformat(), "carbonIntensityGramsPerKWh": 10.0},
            ]
        }
        # Deadline allows only slot 0 (30 min runtime)
        deadline = (start + timedelta(minutes=40)).isoformat()
        for obj in ("Carbon", "Cost", "Balanced"):
            res = schedule_multi_objective(
                {"estimatedRuntime": 30, "deadlineUtc": deadline},
                forecast,
                objective=obj,
            )
            self.assertEqual(res["status"], "Scheduled")
            self.assertEqual(res["carbon_intensity"], 300.0)

        # Impossible deadline -> Not Scheduled
        too_tight = (start + timedelta(minutes=10)).isoformat()
        res_fail = schedule_multi_objective(
            {"estimatedRuntime": 30, "deadlineUtc": too_tight},
            forecast,
            objective="Carbon",
        )
        self.assertEqual(res_fail["status"], "Not Scheduled")

    @patch("routes.schedule_routes.get_live_forecast")
    def test_b4_persists_optimization_objective_and_metadata(self, mock_forecast):
        start = datetime.now(timezone.utc) + timedelta(minutes=10)
        mock_forecast.return_value = {
            "source": "WattTime API V3",
            "region": "CAISO_NORTH",
            "signalType": "co2_moer",
            "intervalSeconds": 300,
            "data": [
                {"time": (start + timedelta(minutes=5 * i)).isoformat(), "carbonIntensityGramsPerKWh": v}
                for i, v in enumerate([200.0, 200.0, 200.0, 200.0, 200.0, 200.0, 100.0, 200.0, 200.0, 200.0, 200.0, 200.0, 80.0])
            ],
        }
        deadline = (start + timedelta(minutes=70)).isoformat()
        resp = self.client.post("/api/schedule-live", json={
            "name": "MultiObj Balanced Persist",
            "type": "Data Analysis",
            "estimatedRuntime": 5,
            "deadlineUtc": deadline,
            "optimizationObjective": "Balanced",
        })
        self.assertEqual(resp.status_code, 201)
        payload = resp.get_json()["data"]
        self.assertEqual(payload["optimizationObjective"], "Balanced")
        self.assertEqual(payload["averageCarbonIntensityGramsPerKWh"], 100.0)

        fetched = self.client.get(f"/api/jobs/{payload['jobId']}").get_json()["data"]
        self.assertEqual(fetched["optimizationObjective"], "Balanced")
        self.assertIsInstance(fetched["optimizationMetadata"], dict)
        self.assertEqual(fetched["optimizationMetadata"]["objective"], "Balanced")
        self.assertIn("compositeScore", fetched["optimizationMetadata"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
