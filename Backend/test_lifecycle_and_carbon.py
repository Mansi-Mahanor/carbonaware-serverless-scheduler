"""
Comprehensive Tests for Execution Lifecycle, Carbon Calculation, Baseline Savings,
and Database Consistency.
"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch, MagicMock

import database
import job_service
from app import app
from services.emissions_service import (
    DEFAULT_WORKLOAD_POWER_WATTS,
    calculate_energy_kwh,
    calculate_co2_grams,
    calculate_workload_emissions,
)
from services.baseline_comparison import compare_workload_baseline
from services.live_scheduler import schedule_live_workload
from services.watttime_service import get_live_forecast
from services.workload_executor import (
    execute_controlled_workload,
    process_due_workloads,
    ScheduledTimeNotReachedError,
)


class TestLifecycleAndCarbon(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_db_path = Path(self.temp_dir.name) / "test_scheduler.db"
        self.orig_db_path = database.DATABASE_PATH
        database.DATABASE_PATH = self.temp_db_path
        database.init_db()
        self.client = app.test_client()

    def tearDown(self):
        database.DATABASE_PATH = self.orig_db_path
        self.temp_dir.cleanup()

    def _make_future_forecast(self, intensities, start_offset_minutes=30):
        now = datetime.now(timezone.utc)
        start = now + timedelta(minutes=start_offset_minutes)
        points = []
        for idx, val in enumerate(intensities):
            t = start + timedelta(minutes=5 * idx)
            points.append({
                "time": t.isoformat(),
                "carbonIntensity": val,
                "carbonIntensityGramsPerKWh": val,
            })
        return {
            "source": "WattTime API V3",
            "region": "CAISO_NORTH",
            "signalType": "co2_moer",
            "intervalSeconds": 300,
            "data": points,
        }

    # 1. Future scheduled workload does not execute immediately
    @patch("routes.schedule_routes.get_live_forecast")
    def test_future_workload_does_not_execute_immediately(self, mock_forecast):
        mock_forecast.return_value = self._make_future_forecast(
            [250.0, 250.0, 100.0, 100.0, 150.0, 150.0],
            start_offset_minutes=30
        )
        deadline = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()

        res = self.client.post("/api/schedule-live", json={
            "name": "Future Batch Job",
            "type": "Data Processing",
            "estimatedRuntime": 10,
            "deadlineUtc": deadline,
            "carbonAware": True,
        })
        self.assertEqual(res.status_code, 201)
        payload = res.get_json()["data"]
        saved_job = payload["savedJob"]
        job_id = saved_job["job_id"]

        # Verify status stays Scheduled and no completed_at or actual_runtime is set
        self.assertEqual(saved_job["status"], "Scheduled")
        self.assertIsNone(saved_job["completed_at"])
        self.assertIsNone(saved_job["completedAt"])
        self.assertIsNone(saved_job["actual_runtime"])
        self.assertIsNone(saved_job["actualRuntime"])

        # Attempting to execute before scheduled time must fail with 409
        exec_res = self.client.post(f"/api/jobs/{job_id}/execute")
        self.assertEqual(exec_res.status_code, 409)
        exec_json = exec_res.get_json()
        self.assertFalse(exec_json["success"])

        # Attempting to transition status directly to Completed before scheduled time must fail
        status_res = self.client.post(
            f"/api/jobs/{job_id}/status",
            json={"status": "Completed"}
        )
        self.assertEqual(status_res.status_code, 409)

        # Processing due workloads right now must leave the job Scheduled
        due_summary = process_due_workloads(now=datetime.now(timezone.utc))
        self.assertEqual(due_summary["executed_count"], 0)
        self.assertIn(job_id, due_summary["waiting_job_ids"])

        # Reload from DB to verify no premature mutation occurred
        reloaded = job_service.get_job_by_id(job_id)
        self.assertEqual(reloaded["status"], "Scheduled")
        self.assertIsNone(reloaded["completed_at"])
        self.assertIsNone(reloaded["actual_runtime"])

    # 2 & 3. Workload executes at selected time and records real actual runtime
    @patch("routes.schedule_routes.get_live_forecast")
    def test_workload_executes_when_scheduled_time_reached_and_records_runtime(self, mock_forecast):
        mock_forecast.return_value = self._make_future_forecast(
            [300.0, 300.0, 100.0, 100.0, 200.0, 200.0],
            start_offset_minutes=20
        )
        deadline = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()

        res = self.client.post("/api/schedule-live", json={
            "name": "Due Execution Job",
            "type": "CSV Processing",
            "estimatedRuntime": 10,
            "deadlineUtc": deadline,
            "carbonAware": True,
        })
        self.assertEqual(res.status_code, 201)
        saved_job = res.get_json()["data"]["savedJob"]
        job_id = saved_job["job_id"]
        selected_dt = datetime.fromisoformat(saved_job["selected_time"])

        # Before scheduled time -> ScheduledTimeNotReachedError
        with self.assertRaises(ScheduledTimeNotReachedError):
            execute_controlled_workload(job_id, now=selected_dt - timedelta(seconds=10))

        # At scheduled time -> executes and transitions to Completed
        due_res = process_due_workloads(now=selected_dt)
        self.assertEqual(due_res["executed_count"], 1)
        self.assertIn(job_id, due_res["executed_job_ids"])

        completed = job_service.get_job_by_id(job_id)
        self.assertEqual(completed["status"], "Completed")
        self.assertIsNotNone(completed["completed_at"])
        self.assertIsNotNone(completed["completion_time"])

        # completed_at must be >= selected_time
        completed_dt = datetime.fromisoformat(completed["completed_at"])
        self.assertGreaterEqual(completed_dt, selected_dt)

        # actual_runtime must reflect real sub-minute wall-clock runtime, not hardcoded 1 or 10
        self.assertIsNotNone(completed["actual_runtime"])
        self.assertIsNotNone(completed["actual_runtime_seconds"])
        self.assertGreater(completed["actual_runtime_seconds"], 0)
        self.assertAlmostEqual(
            completed["actual_runtime"],
            round(completed["actual_runtime_seconds"] / 60.0, 6),
            places=5
        )
        self.assertNotEqual(completed["actual_runtime"], 1)
        self.assertNotEqual(completed["actual_runtime"], 10)

        # Simulated vs actual wall-clock time must be clearly distinguished in execution_output
        out = json.loads(completed["execution_output"])
        self.assertEqual(out["simulated_runtime_minutes"], 10)
        self.assertEqual(out["actual_wall_clock_seconds"], completed["actual_runtime_seconds"])
        self.assertIn("Simulated Demonstration", out["execution_mode"])

        # Planned energy & emissions must stay consistent with standardized component power (10 min @ 60.76W = 0.010127 kWh)
        self.assertEqual(completed["power_watts"], 60.76)
        self.assertEqual(completed["estimated_energy"], 0.010127)
        self.assertEqual(completed["estimated_co2"], 1.013)

    # 4. Zero carbon intensity is handled correctly end-to-end
    @patch("routes.schedule_routes.get_live_forecast")
    def test_zero_carbon_intensity_preserved_through_execution(self, mock_forecast):
        mock_forecast.return_value = self._make_future_forecast(
            [200.0, 200.0, 0.0, 0.0, 150.0, 150.0],
            start_offset_minutes=15
        )
        deadline = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()

        res = self.client.post("/api/schedule-live", json={
            "name": "Zero Carbon Solar Curtailment Job",
            "type": "Data Processing",
            "estimatedRuntime": 10,
            "deadlineUtc": deadline,
            "carbonAware": True,
        })
        self.assertEqual(res.status_code, 201)
        saved_job = res.get_json()["data"]["savedJob"]
        job_id = saved_job["job_id"]

        # Verify 0.0 carbon intensity was selected and preserved
        self.assertEqual(saved_job["carbon_intensity"], 0.0)
        self.assertEqual(saved_job["carbonIntensity"], 0.0)
        self.assertEqual(saved_job["estimated_energy"], 0.010127)
        self.assertEqual(saved_job["estimated_co2"], 0.0)
        self.assertEqual(saved_job["estimatedCO2"], 0.0)
        # Earliest was 200.0 => baseline CO2 = 0.010126667 * 200 = 2.025 g => saved 2.025 g (100%)
        self.assertEqual(saved_job["baseline_co2"], 2.025)
        self.assertEqual(saved_job["co2_saved"], 2.025)
        self.assertEqual(saved_job["co2_reduction_percent"], 100.0)

        # Execute when due and ensure estimated_co2 stays 0.0 (NOT overwritten with 100.0 fallback)
        selected_dt = datetime.fromisoformat(saved_job["selected_time"])
        exec_res = execute_controlled_workload(job_id, now=selected_dt)
        completed = exec_res["job"]
        self.assertEqual(completed["carbon_intensity"], 0.0)
        self.assertEqual(completed["estimated_energy"], 0.010127)
        self.assertEqual(completed["estimated_co2"], 0.0)
        self.assertEqual(completed["co2_saved"], 2.025)

    # 5. Missing carbon intensity handled differently from zero
    def test_missing_carbon_intensity_distinguished_from_zero(self):
        # emissions_service
        zero_profile = calculate_workload_emissions(30, 0.0, power_watts=1500.0)
        missing_profile = calculate_workload_emissions(30, None, power_watts=1500.0)

        self.assertEqual(zero_profile["energy_kwh"], 0.75)
        self.assertEqual(zero_profile["carbon_intensity"], 0.0)
        self.assertTrue(zero_profile["carbon_intensity_available"])
        self.assertEqual(zero_profile["estimated_co2_grams"], 0.0)

        self.assertEqual(missing_profile["energy_kwh"], 0.75)
        self.assertIsNone(missing_profile["carbon_intensity"])
        self.assertFalse(missing_profile["carbon_intensity_available"])
        self.assertIsNone(missing_profile["estimated_co2_grams"])

        # job_service + SQLite DB stores NULL for missing, 0.0 for zero
        missing_job = job_service.create_job({
            "name": "Missing Carbon Job",
            "estimatedRuntime": 30,
            "status": "Pending",
            "region": "CAISO_NORTH",
        })
        self.assertIsNone(missing_job["carbon_intensity"])
        self.assertIsNone(missing_job["carbonIntensity"])
        self.assertIsNone(missing_job["estimated_co2"])
        self.assertIsNone(missing_job["baseline_co2"])

        zero_job = job_service.create_job({
            "name": "Zero Carbon Job",
            "estimatedRuntime": 30,
            "status": "Scheduled",
            "region": "CAISO_NORTH",
            "carbonIntensity": 0.0,
            "estimatedEnergy": 0.75,
            "estimatedCO2": 0.0,
        })
        self.assertEqual(zero_job["carbon_intensity"], 0.0)
        self.assertEqual(zero_job["carbonIntensity"], 0.0)
        self.assertEqual(zero_job["estimated_co2"], 0.0)

        # live_scheduler rejects forecast containing only None intensities
        empty_forecast = self._make_future_forecast([None, None, None], start_offset_minutes=10)
        with self.assertRaisesRegex(ValueError, "No usable forecast"):
            schedule_live_workload({
                "estimatedRuntime": 10,
                "deadlineUtc": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
            }, empty_forecast)

    # 6 & 7. Baseline comparison, zero baseline, missing baseline, and savings percentage
    def test_baseline_and_savings_edge_cases(self):
        # Standard savings: 60 min @ 1500W = 1.5 kWh; base=400 (600g), sched=100 (150g) => saved 450g (75%)
        res = compare_workload_baseline(
            runtime_minutes=60,
            baseline_intensity=400.0,
            scheduled_intensity=100.0,
            power_watts=1500.0
        )
        self.assertEqual(res["baseline"]["energy_kwh"], 1.5)
        self.assertEqual(res["carbon_aware"]["energy_kwh"], 1.5)
        self.assertEqual(res["baseline"]["co2_grams"], 600.0)
        self.assertEqual(res["carbon_aware"]["co2_grams"], 150.0)
        self.assertEqual(res["comparison"]["co2_saved_grams"], 450.0)
        self.assertEqual(res["comparison"]["co2_reduction_percent"], 75.0)

        # Zero baseline CO2 => never positive savings, percentage is 0.0
        zero_base = compare_workload_baseline(
            runtime_minutes=60,
            baseline_intensity=0.0,
            scheduled_intensity=0.0,
            power_watts=1500.0
        )
        self.assertEqual(zero_base["baseline"]["co2_grams"], 0.0)
        self.assertEqual(zero_base["comparison"]["co2_saved_grams"], 0.0)
        self.assertEqual(zero_base["comparison"]["co2_reduction_percent"], 0.0)

        # Missing baseline intensity => savings and percentage must be None (unavailable), not 0
        missing_base = compare_workload_baseline(
            runtime_minutes=60,
            baseline_intensity=None,
            scheduled_intensity=100.0,
            power_watts=1500.0
        )
        self.assertIsNone(missing_base["baseline"]["co2_grams"])
        self.assertIsNone(missing_base["comparison"]["co2_saved_grams"])
        self.assertIsNone(missing_base["comparison"]["co2_reduction_percent"])
        self.assertFalse(missing_base["comparison"]["comparison_available"])

        # live_scheduler with all-zero forecast => baseline_co2 = 0 => co2_saved = 0, reduction = 0
        zero_forecast = self._make_future_forecast([0.0, 0.0, 0.0, 0.0], start_offset_minutes=10)
        sched_zero = schedule_live_workload({
            "estimatedRuntime": 10,
            "deadlineUtc": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
            "carbonAware": True,
        }, zero_forecast)
        self.assertEqual(sched_zero["baselineCO2Grams"], 0.0)
        self.assertEqual(sched_zero["estimatedCO2Grams"], 0.0)
        self.assertEqual(sched_zero["co2SavedGramsVsEarliest"], 0.0)
        self.assertEqual(sched_zero["co2ReductionPercent"], 0.0)

    # 8. API response & database consistency (snake_case == camelCase, analytics without fake numbers)
    @patch("routes.schedule_routes.get_live_forecast")
    def test_api_database_and_analytics_consistency(self, mock_forecast):
        # Empty DB analytics must NOT return fabricated 28.5% or 35.0 min
        empty_analytics = self.client.get("/api/analytics").get_json()["data"]
        self.assertEqual(empty_analytics["total_jobs"], 0)
        self.assertIsNone(empty_analytics["average_reduction"])
        self.assertIsNone(empty_analytics["average_delay"])

        mock_forecast.return_value = self._make_future_forecast(
            [400.0, 400.0, 400.0, 400.0, 100.0, 100.0],
            start_offset_minutes=15
        )
        deadline = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
        sched_res = self.client.post("/api/schedule-live", json={
            "name": "Consistency Check Job",
            "type": "Data Analysis",
            "estimatedRuntime": 10,
            "deadlineUtc": deadline,
            "carbonAware": True,
        })
        self.assertEqual(sched_res.status_code, 201)
        job_id = sched_res.get_json()["data"]["jobId"]

        fetched = self.client.get(f"/api/jobs/{job_id}").get_json()["data"]
        pairs = [
            ("job_id", "jobId"),
            ("estimated_runtime", "estimatedRuntime"),
            ("actual_runtime", "actualRuntime"),
            ("selected_time", "selectedTime"),
            ("completion_time", "completionTime"),
            ("region", "selectedRegion"),
            ("carbon_intensity", "carbonIntensity"),
            ("estimated_energy", "estimatedEnergy"),
            ("estimated_co2", "estimatedCO2"),
            ("baseline_co2", "baselineCo2"),
            ("co2_saved", "co2Saved"),
            ("co2_reduction_percent", "co2ReductionPercent"),
            ("delay_minutes", "delayMinutes"),
            ("cost_usd", "costUsd"),
            ("baseline_cost_usd", "baselineCostUsd"),
            ("completed_at", "completedAt"),
        ]
        for snake, camel in pairs:
            self.assertEqual(fetched[snake], fetched[camel], f"Mismatch between {snake} and {camel}")

        # Verify analytics matches persisted job data (75% reduction, 20 min delay, 3.038 g saved)
        analytics = self.client.get("/api/analytics").get_json()["data"]
        self.assertEqual(analytics["total_jobs"], 1)
        self.assertEqual(analytics["co2_saved"], 3.04)
        self.assertEqual(analytics["average_reduction"], 75.0)
        self.assertEqual(analytics["average_delay"], 20.0)

    # 9. WattTime forecast integration still works properly
    @patch("services.watttime_service.requests.Session")
    def test_watttime_forecast_preserves_zeros_and_excludes_invalid(self, mock_session_cls):
        mock_session = MagicMock()
        mock_session_cls.return_value = mock_session

        login_resp = MagicMock(ok=True)
        login_resp.json.return_value = {"token": "fake-token"}

        forecast_resp = MagicMock(ok=True)
        forecast_resp.json.return_value = {
            "data": [
                {"point_time": "2026-12-05T15:00:00+00:00", "value": 0},
                {"point_time": "2026-12-05T15:05:00+00:00", "value": 500},
                {"point_time": "2026-12-05T15:10:00+00:00", "value": None},
                {"point_time": "2026-12-05T15:15:00+00:00", "value": -10},
            ],
            "meta": {"signal_type": "co2_moer"}
        }
        mock_session.get.side_effect = [login_resp, forecast_resp]

        with patch.dict(os.environ, {"WATTTIME_USERNAME": "u", "WATTTIME_PASSWORD": "p"}):
            result = get_live_forecast(region="CAISO_NORTH", horizon_hours=1)

        self.assertEqual(result["region"], "CAISO_NORTH")
        self.assertEqual(len(result["data"]), 2)
        self.assertEqual(result["data"][0]["carbonIntensity"], 0.0)
        self.assertEqual(result["data"][0]["carbonIntensityGramsPerKWh"], 0.0)
        self.assertGreater(result["data"][1]["carbonIntensity"], 0.0)
        self.assertEqual(result["diagnostics"]["zeroValuePoints"], 1)
        self.assertEqual(result["diagnostics"]["invalidPoints"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
