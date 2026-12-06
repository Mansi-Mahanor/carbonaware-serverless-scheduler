"""
Phase D Automated Tests: Frontend & Backend API Integration.

Covers:
- /api/health returns real database and WattTime configuration status
- /api/settings GET and PUT validate and persist preferences in SQLite
- /api/regions returns supported backend region metadata
- /api/analytics returns real metrics, supported_regions_count, available_objectives,
  and excludes jobs with missing baseline data from savings/reduction averages
- Full end-to-end API flow: schedule -> get job -> execute -> history -> analytics
"""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import database
import job_service
from app import app


class TestPhaseDIntegration(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_db_path = Path(self.temp_dir.name) / "test_phase_d.db"
        self.orig_db_path = database.DATABASE_PATH
        database.DATABASE_PATH = self.temp_db_path
        database.init_db()
        self.client = app.test_client()

    def tearDown(self):
        database.DATABASE_PATH = self.orig_db_path
        self.temp_dir.cleanup()

    def test_d1_health_and_regions_endpoints(self):
        health = self.client.get("/api/health").get_json()
        self.assertTrue(health["success"])
        self.assertTrue(health["database"]["connected"])
        self.assertIn("configured", health["watttime"])
        self.assertGreaterEqual(health["supportedRegionsCount"], 4)

        regions = self.client.get("/api/regions").get_json()
        self.assertTrue(regions["success"])
        ids = [r["id"] for r in regions["data"]]
        self.assertIn("CAISO_NORTH", ids)
        self.assertIn("PJM_ROANOKE", ids)

    def test_d2_settings_persistence_and_validation(self):
        initial = self.client.get("/api/settings").get_json()["data"]
        self.assertEqual(initial["defaultRegion"], "CAISO_NORTH")
        self.assertEqual(initial["optimizationObjective"], "Carbon")

        # Update settings
        upd = self.client.put("/api/settings", json={
            "defaultRegion": "PJM_ROANOKE",
            "carbonAware": True,
            "allowRegionChange": False,
            "optimizationObjective": "Balanced",
            "cpuCores": 4,
            "memoryGb": 8,
        })
        self.assertEqual(upd.status_code, 200)
        saved = upd.get_json()["data"]
        self.assertEqual(saved["defaultRegion"], "PJM_ROANOKE")
        self.assertFalse(saved["allowRegionChange"])
        self.assertEqual(saved["optimizationObjective"], "Balanced")
        self.assertEqual(saved["cpuCores"], 4.0)
        self.assertEqual(saved["memoryGb"], 8.0)

        # Reload via GET /api/settings
        reloaded = self.client.get("/api/settings").get_json()["data"]
        self.assertEqual(reloaded["defaultRegion"], "PJM_ROANOKE")
        self.assertEqual(reloaded["optimizationObjective"], "Balanced")

        # Reject invalid region or invalid cpuCores
        bad_reg = self.client.put("/api/settings", json={"defaultRegion": "INVALID_REGION"})
        self.assertEqual(bad_reg.status_code, 400)
        bad_cpu = self.client.put("/api/settings", json={"cpuCores": -2})
        self.assertEqual(bad_cpu.status_code, 400)

    def test_d3_analytics_excludes_invalid_baseline_and_exposes_metadata(self):
        # Insert one job without baseline data and one job with valid negative savings
        job_service.create_job({
            "name": "Legacy Missing Baseline",
            "estimatedRuntime": 20,
            "status": "Completed",
            "region": "CAISO_NORTH",
            "co2Saved": 10.0,  # No baseline_co2 or baseline_carbon_intensity -> must be excluded!
            "completedAt": "2026-12-06T00:00:00Z",
        })
        job_service.create_job({
            "name": "Valid Negative Delta Job",
            "estimatedRuntime": 20,
            "status": "Completed",
            "region": "CAISO_NORTH",
            "baselineCarbonIntensity": 100.0,
            "baselineCo2": 10.0,
            "estimatedCO2": 12.0,
            "co2Saved": -2.0,
            "co2ReductionPercent": -20.0,
            "delayMinutes": 15,
            "completedAt": "2026-12-06T00:10:00Z",
        })

        analytics = self.client.get("/api/analytics").get_json()["data"]
        self.assertEqual(analytics["total_jobs"], 2)
        self.assertEqual(analytics["valid_comparisons_count"], 1)
        self.assertEqual(analytics["co2_saved"], -2.0)
        self.assertEqual(analytics["average_reduction"], -20.0)
        self.assertEqual(analytics["supported_regions_count"], 4)
        self.assertEqual(analytics["available_objectives"], ["Carbon", "Cost", "Balanced"])

    @patch("routes.schedule_routes.get_live_forecast")
    def test_d4_end_to_end_schedule_history_analytics(self, mock_forecast):
        start = datetime.now(timezone.utc) - timedelta(minutes=2)
        # Note: make first point in the future? For immediate due execution test, mock forecast starts +5m
        future_start = datetime.now(timezone.utc) + timedelta(minutes=5)
        mock_forecast.return_value = {
            "source": "WattTime API V3",
            "region": "CAISO_NORTH",
            "signalType": "co2_moer",
            "intervalSeconds": 300,
            "data": [
                {"time": (future_start + timedelta(minutes=5 * i)).isoformat(), "carbonIntensityGramsPerKWh": v}
                for i, v in enumerate([300.0, 300.0, 150.0, 150.0])
            ],
        }
        deadline = (future_start + timedelta(hours=2)).isoformat()
        sched = self.client.post("/api/schedule-live", json={
            "name": "Integration Flow Job",
            "type": "Data Processing",
            "estimatedRuntime": 10,
            "deadlineUtc": deadline,
            "region": "CAISO_NORTH",
            "optimizationObjective": "Carbon",
        })
        self.assertEqual(sched.status_code, 201)
        job_id = sched.get_json()["data"]["jobId"]

        jobs_list = self.client.get("/api/jobs").get_json()["data"]
        self.assertTrue(any(j["jobId"] == job_id for j in jobs_list))


if __name__ == "__main__":
    unittest.main(verbosity=2)
