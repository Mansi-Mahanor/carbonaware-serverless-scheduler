"""
Priority 1 Bug Fix Regression Tests (Phase 2.1).
Covers Bugs 1 through 5 with hermetic temp files/DBs.
"""

import io
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import database
import job_service
from app import app


class TestPriority1BugFixes(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_db_path = Path(self.temp_dir.name) / "test_p1.db"
        self.orig_db_path = database.DATABASE_PATH
        database.DATABASE_PATH = self.temp_db_path
        database.init_db()
        self.client = app.test_client()

    def tearDown(self):
        database.DATABASE_PATH = self.orig_db_path
        self.temp_dir.cleanup()

    # ------------------------------------------
    # Bug 1: Status Transition Capitalization
    # ------------------------------------------
    def test_bug1_status_transitions(self):
        # Multi-word "Not Scheduled" must transition cleanly to "Scheduled" & "Pending"
        self.assertTrue(job_service.validate_status_transition("Not Scheduled", "Scheduled"))
        self.assertTrue(job_service.validate_status_transition("not scheduled", "scheduled"))
        self.assertTrue(job_service.validate_status_transition("Not Scheduled", "Pending"))
        self.assertTrue(job_service.validate_status_transition("Scheduled", "Not Scheduled"))
        self.assertTrue(job_service.validate_status_transition("Scheduled", "not scheduled"))

        # Preserve existing valid lifecycle transitions
        self.assertTrue(job_service.validate_status_transition("Submitted", "Scheduled"))
        self.assertTrue(job_service.validate_status_transition("Scheduled", "Waiting"))
        self.assertTrue(job_service.validate_status_transition("Waiting", "Running"))
        self.assertTrue(job_service.validate_status_transition("Running", "Completed"))
        self.assertTrue(job_service.validate_status_transition("Scheduled", "Cancelled"))
        self.assertTrue(job_service.validate_status_transition("Failed", "Scheduled"))

        # Invalid transitions must remain rejected
        self.assertFalse(job_service.validate_status_transition("Completed", "Scheduled"))
        self.assertFalse(job_service.validate_status_transition("Completed", "Running"))
        self.assertFalse(job_service.validate_status_transition("Cancelled", "Running"))
        self.assertFalse(job_service.validate_status_transition("Not Scheduled", "Completed"))
        self.assertFalse(job_service.validate_status_transition("Not Scheduled", "InvalidState"))



    # ------------------------------------------
    # Bug 2: Uploaded File Lookup Collision
    # ------------------------------------------
    @patch("routes.schedule_routes.get_live_forecast")
    def test_bug2_multiple_same_name_and_secure_filename_uploads(self, mock_forecast):
        from services.workload_executor import execute_controlled_workload
        import json

        past_start = datetime.now(timezone.utc) + timedelta(seconds=1)
        # Forecast slightly in future for scheduling, then execute once due
        start_t = datetime.now(timezone.utc) + timedelta(minutes=1)
        mock_forecast.return_value = {
            "source": "WattTime API V3",
            "region": "CAISO_NORTH",
            "signalType": "co2_moer",
            "intervalSeconds": 300,
            "data": [
                {"time": (start_t + timedelta(minutes=5 * i)).isoformat(), "carbonIntensity": 100.0, "carbonIntensityGramsPerKWh": 100.0}
                for i in range(6)
            ],
        }
        deadline = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()

        uploads_dir = Path(__file__).resolve().parent / "data" / "uploads"
        created_upload_paths = []
        created_output_dirs = []

        try:
            # 1. Two jobs with IDENTICAL original filename "identical payload.txt" (spaces altered by secure_filename)
            payload_1 = b"First job unique line\nAlpha data\n"
            payload_2 = b"Second job distinct content\nBeta line 1\nBeta line 2\n"

            r1 = self.client.post(
                "/api/schedule-live",
                data={
                    "job": json.dumps({
                        "name": "Upload Job One",
                        "type": "Report Generation",
                        "estimatedRuntime": 10,
                        "deadlineUtc": deadline,
                        "carbonAware": True,
                    }),
                    "file": (io.BytesIO(payload_1), "identical payload (v1).txt"),
                },
                content_type="multipart/form-data",
            )
            r2 = self.client.post(
                "/api/schedule-live",
                data={
                    "job": json.dumps({
                        "name": "Upload Job Two",
                        "type": "Report Generation",
                        "estimatedRuntime": 10,
                        "deadlineUtc": deadline,
                        "carbonAware": True,
                    }),
                    "file": (io.BytesIO(payload_2), "identical payload (v1).txt"),
                },
                content_type="multipart/form-data",
            )

            self.assertEqual(r1.status_code, 201)
            self.assertEqual(r2.status_code, 201)
            job1 = r1.get_json()["data"]["savedJob"]
            job2 = r2.get_json()["data"]["savedJob"]

            self.assertNotEqual(job1["stored_file_name"], job2["stored_file_name"])
            self.assertEqual(job1["stored_file_name"], job1["storedFileName"])
            created_upload_paths.append(uploads_dir / job1["stored_file_name"])
            created_upload_paths.append(uploads_dir / job2["stored_file_name"])

            # Verify both distinct files exist on disk
            self.assertTrue((uploads_dir / job1["stored_file_name"]).is_file())
            self.assertTrue((uploads_dir / job2["stored_file_name"]).is_file())

            # Execute both jobs at scheduled time
            due_dt1 = datetime.fromisoformat(job1["selected_time"])
            due_dt2 = datetime.fromisoformat(job2["selected_time"])

            res1 = execute_controlled_workload(job1["job_id"], now=due_dt1)
            res2 = execute_controlled_workload(job2["job_id"], now=due_dt2)

            created_output_dirs.append(Path(res1["output_directory"]))
            created_output_dirs.append(Path(res2["output_directory"]))

            out1 = res1["output_summary"]
            out2 = res2["output_summary"]

            # Each job must execute ONLY its own uploaded file & exact byte size
            self.assertEqual(out1["resolved_input_file"], job1["stored_file_name"])
            self.assertEqual(out2["resolved_input_file"], job2["stored_file_name"])
            self.assertEqual(out1["original_size_bytes"], len(payload_1))
            self.assertEqual(out2["original_size_bytes"], len(payload_2))
            self.assertNotEqual(out1["checksums"]["sha256"], out2["checksums"]["sha256"])

            # 2. Verify backward-compatible fallback for legacy job lacking stored_file_name
            legacy_file = uploads_dir / "legacy_compat_test.txt"
            legacy_bytes = b"legacy compatibility payload"
            legacy_file.write_bytes(legacy_bytes)
            created_upload_paths.append(legacy_file)

            legacy_job = job_service.create_job({
                "name": "Legacy File Job",
                "type": "Report Generation",
                "estimatedRuntime": 10,
                "selectedTime": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
                "status": "Scheduled",
                "carbonIntensity": 100.0,
                "fileName": "legacy_compat_test.txt",
                "fileSizeBytes": len(legacy_bytes),
            })
            res_legacy = execute_controlled_workload(legacy_job["job_id"])
            created_output_dirs.append(Path(res_legacy["output_directory"]))
            self.assertEqual(res_legacy["output_summary"]["resolved_input_file"], "legacy_compat_test.txt")
            self.assertEqual(res_legacy["output_summary"]["original_size_bytes"], len(legacy_bytes))
        finally:
            import shutil
            for p_up in created_upload_paths:
                if p_up.exists():
                    p_up.unlink()
            for p_out in created_output_dirs:
                if p_out.exists():
                    shutil.rmtree(p_out, ignore_errors=True)



    # ------------------------------------------
    # Bug 3: CSV Data Processing (diabetes.csv + sample CSV)
    # ------------------------------------------
    def test_bug3_csv_data_processing_real_and_sample(self):
        from workloads.data_processing import run_data_processing

        out_dir = Path(self.temp_dir.name) / "dp_outputs"

        # 1. Process synthetic multi-column numeric CSV dataset (hermetic, no external upload dependency)
        diabetes_path = Path(self.temp_dir.name) / "diabetes_fixture.csv"
        rows_csv = ["Pregnancies,Glucose,BloodPressure,BMI,Age,Outcome"]
        for idx in range(768):
            rows_csv.append(f"{idx % 10},{90 + (idx % 60)},{70 + (idx % 20)},{25.0 + (idx % 10)},{22 + (idx % 40)},{idx % 2}")
        diabetes_path.write_text("\n".join(rows_csv) + "\n", encoding="utf-8")

        res_diabetes = run_data_processing(
            input_file_path=str(diabetes_path),
            output_dir=out_dir / "diabetes"
        )
        self.assertEqual(res_diabetes["status"], "Success")
        self.assertEqual(res_diabetes["records_processed"], 768)
        for col in ("Pregnancies", "Glucose", "BloodPressure", "BMI", "Age", "Outcome"):
            self.assertIn(col, res_diabetes["numeric_columns_processed"])
            self.assertIn(col, res_diabetes["column_statistics"])
            self.assertEqual(res_diabetes["column_statistics"][col]["count"], 768)
        self.assertGreater(res_diabetes["column_statistics"]["Glucose"]["mean"], 100.0)
        self.assertGreater(res_diabetes["statistics"]["mean"], 0.0)

        # 2. Sample CSV with identifier columns, category/metric_value, custom column, missing & invalid cells
        sample_csv = Path(self.temp_dir.name) / "sample.csv"
        sample_csv.write_text(
            "id,patient_id,category,metric_value,temperature,label\n"
            "1,1001,Compute,10.0,36.5,alpha\n"
            "2,1002,Compute,20.0,NA,beta\n"
            "3,1003,Storage,bad_num,38.5,gamma\n"
            "4,1004,Storage,,40.0,delta\n"
            "5,1005,AI,30.0,NaN,epsilon\n",
            encoding="utf-8"
        )
        res_sample = run_data_processing(
            input_file_path=str(sample_csv),
            output_dir=out_dir / "sample"
        )
        self.assertEqual(res_sample["records_processed"], 5)
        self.assertEqual(res_sample["category_distribution"], {"Compute": 2, "Storage": 2, "AI": 1})
        self.assertIn("id", res_sample["excluded_identifier_columns"])
        self.assertIn("patient_id", res_sample["excluded_identifier_columns"])
        self.assertNotIn("id", res_sample["column_statistics"])
        self.assertNotIn("patient_id", res_sample["column_statistics"])
        self.assertNotIn("label", res_sample["column_statistics"])

        # metric_value valid values: [10.0, 20.0, 30.0] => mean 20.0, min 10.0, max 30.0, missing_or_invalid=2
        self.assertEqual(res_sample["primary_metric_column"], "metric_value")
        self.assertEqual(res_sample["statistics"]["mean"], 20.0)
        self.assertEqual(res_sample["statistics"]["min"], 10.0)
        self.assertEqual(res_sample["statistics"]["max"], 30.0)
        self.assertEqual(res_sample["column_statistics"]["metric_value"]["missing_or_invalid_count"], 2)

        # temperature valid values: [36.5, 38.5, 40.0] => sum 115.0, mean 38.33, missing_or_invalid=2
        self.assertIn("temperature", res_sample["column_statistics"])
        self.assertEqual(res_sample["column_statistics"]["temperature"]["count"], 3)
        self.assertEqual(res_sample["column_statistics"]["temperature"]["sum"], 115.0)
        self.assertEqual(res_sample["column_statistics"]["temperature"]["missing_or_invalid_count"], 2)



    # ------------------------------------------
    # Bug 4: Cost Difference Calculation (None, zero, normal)
    # ------------------------------------------
    def test_bug4_cost_difference_none_zero_and_normal(self):
        from services.cost_service import calculate_cost_difference

        # Missing baseline or scheduled cost must NOT become 0.0 savings/difference
        res_both_none = calculate_cost_difference(None, None)
        self.assertIsNone(res_both_none["baseline_cost_usd"])
        self.assertIsNone(res_both_none["scheduled_cost_usd"])
        self.assertIsNone(res_both_none["cost_saved_usd"])
        self.assertIsNone(res_both_none["cost_difference_usd"])
        self.assertIsNone(res_both_none["cost_savings_percent"])
        self.assertFalse(res_both_none["cost_comparison_available"])

        res_base_none = calculate_cost_difference(None, 0.012)
        self.assertIsNone(res_base_none["baseline_cost_usd"])
        self.assertEqual(res_base_none["scheduled_cost_usd"], 0.012)
        self.assertIsNone(res_base_none["cost_saved_usd"])
        self.assertIsNone(res_base_none["cost_difference_usd"])
        self.assertFalse(res_base_none["cost_comparison_available"])

        res_sched_none = calculate_cost_difference(0.015, None)
        self.assertEqual(res_sched_none["baseline_cost_usd"], 0.015)
        self.assertIsNone(res_sched_none["scheduled_cost_usd"])
        self.assertIsNone(res_sched_none["cost_saved_usd"])
        self.assertFalse(res_sched_none["cost_comparison_available"])

        # Legitimate zero costs
        res_zero = calculate_cost_difference(0.0, 0.0)
        self.assertTrue(res_zero["cost_comparison_available"])
        self.assertEqual(res_zero["cost_saved_usd"], 0.0)
        self.assertEqual(res_zero["cost_difference_usd"], 0.0)
        self.assertEqual(res_zero["cost_savings_percent"], 0.0)

        res_sched_zero = calculate_cost_difference(0.02, 0.0)
        self.assertTrue(res_sched_zero["cost_comparison_available"])
        self.assertEqual(res_sched_zero["cost_saved_usd"], 0.02)
        self.assertEqual(res_sched_zero["cost_difference_usd"], -0.02)
        self.assertEqual(res_sched_zero["cost_savings_percent"], 100.0)

        # Normal numeric inputs
        res_normal = calculate_cost_difference(0.020, 0.015)
        self.assertTrue(res_normal["cost_comparison_available"])
        self.assertEqual(res_normal["cost_saved_usd"], 0.005)
        self.assertEqual(res_normal["cost_difference_usd"], -0.005)
        self.assertEqual(res_normal["cost_savings_percent"], 25.0)



    # ------------------------------------------
    # Bug 5: Multi-Region Power Consumption Consistency
    # ------------------------------------------
    def test_bug5_multi_region_matches_main_scheduler_power(self):
        from services.multi_region_scheduler import schedule_multi_region
        from services.scheduler import schedule_workload
        from services.live_scheduler import schedule_live_workload
        from services.emissions_service import DEFAULT_WORKLOAD_POWER_WATTS
        from data.carbon_forecast import CARBON_FORECAST

        runtime = 30
        start_t = datetime.now(timezone.utc) + timedelta(minutes=10)
        live_forecast = {
            "source": "Test",
            "region": "PJM_ROANOKE",
            "signalType": "co2_moer",
            "intervalSeconds": 300,
            "data": [
                {"time": (start_t + timedelta(minutes=5 * i)).isoformat(), "carbonIntensityGramsPerKWh": 105.0}
                for i in range(10)
            ],
        }
        # 1. Multi-region constrained to us-east-1 (alias for PJM_ROANOKE)
        mr_res = schedule_multi_region(
            {"estimatedRuntime": runtime, "deadlineUtc": (start_t + timedelta(hours=2)).isoformat()},
            candidate_regions=["us-east-1"],
            regional_forecasts={"PJM_ROANOKE": live_forecast},
        )
        # Main legacy scheduler constrained to US East (us-east-1) with 22:00 deadline
        main_res = schedule_workload(
            {
                "estimatedRuntime": runtime,
                "deadline": "22:00",
                "preferredRegion": "US East (us-east-1)",
                "allowRegionChange": False,
                "carbonAware": True,
            },
            CARBON_FORECAST,
        )

        # Both must pick intensity 105.0, energy 0.03038 kWh (60.76 W * 0.5h / 1000)
        self.assertEqual(mr_res["power_watts"], DEFAULT_WORKLOAD_POWER_WATTS)
        self.assertEqual(mr_res["carbon_intensity"], main_res["carbonIntensity"])
        self.assertEqual(mr_res["estimated_energy_kwh"], main_res["estimatedEnergy"])
        self.assertEqual(mr_res["estimated_energy_kwh"], 0.03038)
        self.assertAlmostEqual(mr_res["estimated_co2_grams"], main_res["estimatedCO2"], delta=0.1)

        # 2. Also verify exact parity with live_scheduler for same runtime (30 min) and intensity (105.0)
        live_res = schedule_live_workload(
            {
                "estimatedRuntime": runtime,
                "deadlineUtc": (start_t + timedelta(hours=2)).isoformat(),
                "carbonAware": True,
            },
            live_forecast,
        )
        self.assertEqual(mr_res["power_watts"], live_res["powerWatts"])
        self.assertEqual(mr_res["estimated_energy_kwh"], live_res["estimatedEnergyKWh"])
        self.assertEqual(mr_res["estimated_co2_grams"], live_res["estimatedCO2Grams"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
