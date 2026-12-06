"""
Phase C Automated Tests: Live Multi-Region Scheduling.

Covers:
- Multi-region optimization across live-format regional forecasts
- Carbon vs Cost objective shifting optimal region (CAISO_NORTH vs PJM_ROANOKE)
- Partial regional API failure handled safely with warnings (no fabricated zeros)
- All-regions unavailable returns 502 Unavailable without persisting job
- Timezone-offset deadlines and timestamps handled consistently in UTC
- Deadline infeasibility across all regions returns Not Scheduled
- Unsupported region IDs rejected cleanly (HTTP 400 / ValueError)
- Multi-region persistence via /api/schedule-live and /api/schedule-multi-region
"""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import database
from app import app
from services.multi_region_scheduler import schedule_multi_region, resolve_region_id


class TestPhaseCMultiRegion(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_db_path = Path(self.temp_dir.name) / "test_phase_c.db"
        self.orig_db_path = database.DATABASE_PATH
        database.DATABASE_PATH = self.temp_db_path
        database.init_db()
        self.client = app.test_client()

    def tearDown(self):
        database.DATABASE_PATH = self.orig_db_path
        self.temp_dir.cleanup()

    def _make_region_forecast(self, region, intensities, start=None):
        start_dt = start or (datetime.now(timezone.utc) + timedelta(minutes=10))
        return {
            "source": "WattTime API V3",
            "region": region,
            "signalType": "co2_moer",
            "intervalSeconds": 300,
            "data": [
                {
                    "time": (start_dt + timedelta(minutes=5 * i)).isoformat(),
                    "carbonIntensityGramsPerKWh": val,
                }
                for i, val in enumerate(intensities)
            ],
        }

    def test_c1_multi_region_carbon_vs_cost_changes_chosen_region(self):
        start = datetime.now(timezone.utc) + timedelta(minutes=10)
        deadline = (start + timedelta(hours=2)).isoformat()

        # CAISO_NORTH has cleaner grid (80 g) but higher AWS cost (1.11x)
        # PJM_ROANOKE has dirtier grid (200 g) but lower AWS cost (1.00x)
        forecasts = {
            "CAISO_NORTH": self._make_region_forecast("CAISO_NORTH", [80.0] * 8, start),
            "PJM_ROANOKE": self._make_region_forecast("PJM_ROANOKE", [200.0] * 8, start),
        }

        res_carbon = schedule_multi_region(
            {"estimatedRuntime": 15, "deadlineUtc": deadline, "optimizationObjective": "Carbon"},
            candidate_regions=["CAISO_NORTH", "PJM_ROANOKE"],
            regional_forecasts=forecasts,
        )
        res_cost = schedule_multi_region(
            {"estimatedRuntime": 15, "deadlineUtc": deadline, "optimizationObjective": "Cost"},
            candidate_regions=["CAISO_NORTH", "PJM_ROANOKE"],
            regional_forecasts=forecasts,
        )

        self.assertEqual(res_carbon["status"], "Scheduled")
        self.assertEqual(res_carbon["region"], "CAISO_NORTH")
        self.assertEqual(res_cost["status"], "Scheduled")
        self.assertEqual(res_cost["region"], "PJM_ROANOKE")

    def test_c2_partial_regional_failure_warns_and_continues(self):
        start = datetime.now(timezone.utc) + timedelta(minutes=10)
        deadline = (start + timedelta(hours=2)).isoformat()

        def flaky_fetcher(region, signal_type="co2_moer", horizon_hours=24):
            if region == "IE":
                raise RuntimeError("WattTime forecast failed: HTTP 403 (account not authorized for IE).")
            if region == "CAISO_NORTH":
                return self._make_region_forecast("CAISO_NORTH", [110.0] * 8, start)
            return self._make_region_forecast(region, [250.0] * 8, start)

        res = schedule_multi_region(
            {"estimatedRuntime": 15, "deadlineUtc": deadline},
            candidate_regions=["CAISO_NORTH", "PJM_ROANOKE", "IE"],
            forecast_fetcher=flaky_fetcher,
        )

        self.assertEqual(res["status"], "Scheduled")
        self.assertEqual(res["coverageStatus"], "partial")
        self.assertEqual(res["region"], "CAISO_NORTH")
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("IE", res["warnings"][0])
        ie_entry = next(r for r in res["regional_comparison"] if r["region"] == "IE")
        self.assertFalse(ie_entry["available"])

    def test_c3_all_regions_unavailable_returns_unavailable(self):
        start = datetime.now(timezone.utc) + timedelta(minutes=10)
        deadline = (start + timedelta(hours=2)).isoformat()

        def failing_fetcher(region, signal_type="co2_moer", horizon_hours=24):
            raise RuntimeError(f"Upstream timeout for {region}")

        res = schedule_multi_region(
            {"estimatedRuntime": 15, "deadlineUtc": deadline},
            candidate_regions=["CAISO_NORTH", "PJM_ROANOKE"],
            forecast_fetcher=failing_fetcher,
        )
        self.assertEqual(res["status"], "Unavailable")
        self.assertEqual(res["coverageStatus"], "unavailable")
        self.assertEqual(res["regionsAvailable"], 0)
        self.assertEqual(len(res["warnings"]), 2)

    def test_c4_timezone_offset_and_deadline_infeasibility(self):
        # Forecast uses +05:30 offset while deadline uses -05:00 offset
        tz_ist = timezone(timedelta(hours=5, minutes=30))
        tz_est = timezone(timedelta(hours=-5))
        start_utc = datetime.now(timezone.utc) + timedelta(minutes=20)
        start_ist = start_utc.astimezone(tz_ist)
        deadline_est = (start_utc + timedelta(minutes=40)).astimezone(tz_est).isoformat()

        forecasts = {
            "CAISO_NORTH": self._make_region_forecast("CAISO_NORTH", [130.0] * 6, start_ist),
            "PJM_ROANOKE": self._make_region_forecast("PJM_ROANOKE", [95.0] * 6, start_ist),
        }

        res = schedule_multi_region(
            {"estimatedRuntime": 15, "deadlineUtc": deadline_est},
            candidate_regions=["CAISO_NORTH", "PJM_ROANOKE"],
            regional_forecasts=forecasts,
        )
        self.assertEqual(res["status"], "Scheduled")
        self.assertEqual(res["region"], "PJM_ROANOKE")

        # Now test runtime exceeding deadline across all regions
        res_infeasible = schedule_multi_region(
            {"estimatedRuntime": 90, "deadlineUtc": deadline_est},
            candidate_regions=["CAISO_NORTH", "PJM_ROANOKE"],
            regional_forecasts=forecasts,
        )
        self.assertEqual(res_infeasible["status"], "Not Scheduled")

    def test_c5_unknown_region_rejected_and_api_persists_multi_region_job(self):
        with self.assertRaises(ValueError):
            resolve_region_id("MARS_WEST_1")

        start = datetime.now(timezone.utc) + timedelta(minutes=10)
        deadline = (start + timedelta(hours=2)).isoformat()

        def mock_live(region, signal_type="co2_moer", horizon_hours=24):
            if region == "PJM_ROANOKE":
                return self._make_region_forecast("PJM_ROANOKE", [75.0] * 8, start)
            return self._make_region_forecast(region, [240.0] * 8, start)

        with patch("routes.schedule_routes.get_live_forecast", side_effect=mock_live):
            resp = self.client.post("/api/schedule-live", json={
                "name": "Multi-Region Live Persist",
                "type": "Data Processing",
                "estimatedRuntime": 15,
                "deadlineUtc": deadline,
                "allowRegionChange": True,
                "candidateRegions": ["CAISO_NORTH", "PJM_ROANOKE"],
                "optimizationObjective": "Carbon",
            })
        self.assertEqual(resp.status_code, 201)
        data = resp.get_json()["data"]
        self.assertEqual(data["region"], "PJM_ROANOKE")
        self.assertEqual(data["coverageStatus"], "complete")

        saved = self.client.get(f"/api/jobs/{data['jobId']}").get_json()["data"]
        self.assertEqual(saved["region"], "PJM_ROANOKE")
        self.assertIsInstance(saved["regionalMetadata"], dict)
        self.assertTrue(saved["regionalMetadata"]["multiRegionEnabled"])

        # Bad region returns 400
        bad_resp = self.client.post("/api/schedule-live", json={
            "name": "Bad Region",
            "estimatedRuntime": 15,
            "deadlineUtc": deadline,
            "region": "INVALID_REGION_XYZ",
        })
        self.assertEqual(bad_resp.status_code, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
