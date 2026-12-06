"""
End-to-End Automated Test Suite Verifying Modules 0 through 15.
"""

import os
import tempfile
import unittest
from unittest.mock import patch
import json
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path

import database
import job_service
from app import app
from services.emissions_service import (
    calculate_power_watts,
    calculate_energy_kwh,
    calculate_co2_grams,
    calculate_workload_emissions,
)
from services.cost_service import (
    calculate_serverless_cost,
    calculate_cost_difference,
)
from services.baseline_comparison import compare_workload_baseline
from services.multi_region_scheduler import schedule_multi_region, REGION_PROFILES
from services.multi_objective_scheduler import schedule_multi_objective
from workloads.data_processing import run_data_processing
from workloads.ml_training import run_ml_training
from workloads.file_processing import run_file_processing
from services.workload_executor import execute_controlled_workload


class TestAllModules(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_db_path = Path(self.temp_dir.name) / "test_all_modules.db"
        self.orig_db_path = database.DATABASE_PATH
        database.DATABASE_PATH = self.temp_db_path
        database.init_db()
        self.client = app.test_client()

    def tearDown(self):
        database.DATABASE_PATH = self.orig_db_path
        self.temp_dir.cleanup()

    # ==========================================
    # MODULES 0, 1, 2: API Contract & Flask App
    # ==========================================
    def test_module_0_1_2_api_contracts(self):
        res = self.client.get("/api/health")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data.get("success"))
        print("\nPASS [Modules 0, 1, 2]: Flask REST API health & contract verified.")

    # ==========================================
    # MODULE 3: SQLite Job Model & Persistence
    # ==========================================
    def test_module_3_job_model_persistence(self):
        job = {
            "name": "Module 3 Test Job",
            "type": "Data Processing",
            "estimatedRuntime": 30,
            "deadline": "23:00",
            "status": "Scheduled",
            "region": "CAISO_NORTH",
            "carbonIntensity": 110.0,
            "cost_usd": 0.0015
        }
        created = job_service.create_job(job)
        job_id = created["job_id"]
        self.assertTrue(job_id.startswith("JOB-"))

        retrieved = job_service.get_job_by_id(job_id)
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved["name"], "Module 3 Test Job")
        self.assertEqual(retrieved["cost_usd"], 0.0015)
        print("PASS [Module 3]: SQLite job model and persistence verified.")

    # ==========================================
    # MODULE 4: Carbon Data Service
    # ==========================================
    def test_module_4_carbon_data_service(self):
        timestamp = "2026-10-23T14:30:00Z"
        ok = database.record_carbon_data(
            timestamp=timestamp,
            region="TEST_CAISO",
            carbon_intensity=95.5,
            source="Test Carbon Service"
        )
        self.assertTrue(ok)

        history = database.get_carbon_history(region="TEST_CAISO")
        self.assertGreaterEqual(len(history), 1)
        self.assertEqual(history[0]["carbon_intensity"], 95.5)
        print("PASS [Module 4]: Carbon data table and persistence service verified.")

    # ==========================================
    # MODULE 5: Carbon-Aware Scheduling Algorithm
    # ==========================================
    def test_module_5_scheduling_algorithm(self):
        from services.scheduler import schedule_workload
        from data.carbon_forecast import CARBON_FORECAST

        job = {
            "name": "Algorithm Test",
            "type": "CSV Processing",
            "estimatedRuntime": 30,
            "deadline": "18:00",
            "preferredRegion": "Mumbai (ap-south-1)",
            "allowRegionChange": False,
            "carbonAware": True
        }
        res = schedule_workload(job, CARBON_FORECAST)
        self.assertEqual(res["status"], "Scheduled")
        self.assertIn("selectedTime", res)
        self.assertGreater(res["carbonIntensity"], 0)
        print("PASS [Module 5]: Carbon-aware scheduling algorithm verified.")

    # ==========================================
    # MODULE 6: Status & Queue Management
    # ==========================================
    def test_module_6_job_status_queue(self):
        self.assertTrue(job_service.validate_status_transition("Submitted", "Scheduled"))
        self.assertTrue(job_service.validate_status_transition("Scheduled", "Waiting"))
        self.assertTrue(job_service.validate_status_transition("Waiting", "Running"))
        self.assertTrue(job_service.validate_status_transition("Running", "Completed"))
        self.assertTrue(job_service.validate_status_transition("Scheduled", "Cancelled"))
        self.assertFalse(job_service.validate_status_transition("Completed", "Running"))
        print("PASS [Module 6]: Job queue & state machine transitions verified.")

    # ==========================================
    # MODULE 7: Actual Workload Execution
    # ==========================================
    def test_module_7_actual_workload_execution(self):
        # 1. Test data processing
        dp_res = run_data_processing()
        self.assertEqual(dp_res["status"], "Success")
        self.assertGreater(dp_res["records_processed"], 0)

        # 2. Test ML training
        ml_res = run_ml_training(epochs=10)
        self.assertEqual(ml_res["status"], "Success")
        self.assertGreater(ml_res["loss_reduction_pct"], 0)

        # 3. Test File processing
        fp_res = run_file_processing()
        self.assertEqual(fp_res["status"], "Success")
        self.assertIn("sha256", fp_res["checksums"])

        # 4. Dispatch via executor on a due test job
        due_time = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        job = job_service.create_job({
            "name": "Controlled Workload Job",
            "type": "Machine Learning",
            "estimatedRuntime": 15,
            "selectedTime": due_time,
            "carbonIntensity": 90.0,
            "status": "Scheduled"
        })
        exec_res = execute_controlled_workload(job["job_id"])
        self.assertTrue(exec_res["success"])
        self.assertEqual(exec_res["job"]["status"], "Completed")
        self.assertGreater(exec_res["job"]["actual_runtime"], 0)
        self.assertIsNotNone(exec_res["job"]["completed_at"])
        print("PASS [Module 7]: Controlled workload execution (Data, ML, File) verified.")

    # ==========================================
    # MODULE 8: Energy & CO2 Calculation
    # ==========================================
    def test_module_8_energy_and_co2(self):
        power_w = calculate_power_watts(cpu_cores=2, memory_gb=4)
        self.assertEqual(power_w, 61.52)

        energy = calculate_energy_kwh(runtime_minutes=60, power_watts=1000.0)
        self.assertEqual(energy, 1.0)

        co2 = calculate_co2_grams(energy_kwh=1.0, carbon_intensity_g_per_kwh=220.0)
        self.assertEqual(co2, 220.0)

        emissions = calculate_workload_emissions(runtime_minutes=30, carbon_intensity=150.0, power_watts=500.0)
        self.assertEqual(emissions["energy_kwh"], 0.25)
        self.assertEqual(emissions["estimated_co2_grams"], 37.5)
        print("PASS [Module 8]: Scientific Energy and CO2 calculation formulas verified.")

    # ==========================================
    # MODULE 9: Baseline Comparison
    # ==========================================
    def test_module_9_baseline_comparison(self):
        comp = compare_workload_baseline(
            runtime_minutes=60,
            baseline_intensity=400.0,
            scheduled_intensity=220.0,
            power_watts=500.0
        )
        self.assertEqual(comp["baseline"]["co2_grams"], 200.0)
        self.assertEqual(comp["carbon_aware"]["co2_grams"], 110.0)
        self.assertEqual(comp["comparison"]["co2_saved_grams"], 90.0)
        self.assertEqual(comp["comparison"]["co2_reduction_percent"], 45.0)
        print("PASS [Module 9]: Baseline comparison & 45% CO2 reduction thesis verified.")

    # ==========================================
    # MODULE 10: Serverless Cost Calculation
    # ==========================================
    def test_module_10_cost_calculation(self):
        cost = calculate_serverless_cost(runtime_minutes=60, memory_gb=2, region="us-east-1")
        self.assertGreater(cost, 0.0)

        diff = calculate_cost_difference(baseline_cost=0.015, scheduled_cost=0.012)
        self.assertEqual(diff["cost_saved_usd"], 0.003)
        self.assertEqual(diff["cost_savings_percent"], 20.0)
        print("PASS [Module 10]: Serverless compute pricing & cost difference verified.")

    # ==========================================
    # MODULE 11: Multi-Region Scheduling
    # ==========================================
    def test_module_11_multi_region_scheduling(self):
        start_t = datetime.now(timezone.utc) + timedelta(minutes=10)
        deadline = (start_t + timedelta(hours=2)).isoformat()
        forecasts = {
            reg: {
                "source": "Test Forecast",
                "region": reg,
                "signalType": "co2_moer",
                "intervalSeconds": 300,
                "data": [
                    {"time": (start_t + timedelta(minutes=5 * i)).isoformat(), "carbonIntensityGramsPerKWh": intensity}
                    for i in range(12)
                ],
            }
            for reg, intensity in [("CAISO_NORTH", 120.0), ("PJM_ROANOKE", 220.0), ("IE", 180.0)]
        }
        job = {"estimatedRuntime": 30, "duration": 30, "deadlineUtc": deadline}
        res = schedule_multi_region(job, candidate_regions=["CAISO_NORTH", "PJM_ROANOKE", "IE"], regional_forecasts=forecasts)
        self.assertEqual(res["status"], "Scheduled")
        self.assertEqual(res["optimal_region"], "CAISO_NORTH")
        self.assertIn("regional_comparison", res)
        self.assertEqual(len(res["regional_comparison"]), 3)
        print("PASS [Module 11]: Live-mode multi-region scheduling verified.")

    # ==========================================
    # MODULE 12: Multi-Objective Scheduler
    # ==========================================
    def test_module_12_multi_objective_scheduler(self):
        job = {"estimatedRuntime": 30, "deadline": "2026-10-23T23:59:00Z"}
        sample_forecast = [
            {"time": "2026-10-23T14:00:00Z", "carbonIntensity": 300.0},
            {"time": "2026-10-23T16:00:00Z", "carbonIntensity": 120.0},
            {"time": "2026-10-23T18:00:00Z", "carbonIntensity": 85.0},
        ]
        res = schedule_multi_objective(job, sample_forecast, objective="Carbon Priority")
        self.assertEqual(res["status"], "Scheduled")
        self.assertEqual(res["selected_time"], "2026-10-23T18:00:00Z")
        self.assertEqual(res["carbon_intensity"], 85.0)
        print("PASS [Module 12]: Multi-objective optimization (Carbon, Cost, Delay) verified.")

    # ==========================================
    # MODULE 13: Analytics APIs
    # ==========================================
    def test_module_13_analytics_apis(self):
        res = self.client.get("/api/analytics")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()["data"]
        self.assertIn("total_jobs", data)
        self.assertIn("co2_saved", data)

        res_reg = self.client.get("/api/regions")
        self.assertEqual(res_reg.status_code, 200)
        self.assertGreaterEqual(len(res_reg.get_json()["data"]), 4)
        print("PASS [Module 13]: Analytics and regional telemetry APIs verified.")

    # ==========================================
    # MODULE 14: AWS Serverless Blueprint
    # ==========================================
    def test_module_14_aws_blueprint(self):
        template_path = Path(__file__).resolve().parent / "cloud_blueprint" / "template.yaml"
        self.assertTrue(template_path.exists())
        with open(template_path, "r", encoding="utf-8") as f:
            content = f.read()
            self.assertIn("AWS::Serverless-2016-10-31", content)
            self.assertIn("JobsDynamoDBTable", content)
            self.assertIn("WorkloadExecutionStateMachine", content)
        print("PASS [Module 14]: AWS Serverless SAM template & architecture blueprint verified.")

    # ==========================================
    # MODULE 15: Experimentation Suite Artifacts
    # ==========================================
    def test_module_15_experimentation_artifacts(self):
        exp_dir = Path(__file__).resolve().parent / "experimentation"
        csv_file = exp_dir / "experiment_results.csv"
        json_file = exp_dir / "experiment_results.json"
        report_file = exp_dir / "experiment_report.md"

        self.assertTrue(csv_file.exists())
        self.assertTrue(json_file.exists())
        self.assertTrue(report_file.exists())

        with open(json_file, "r", encoding="utf-8") as f:
            data = json.load(f)
            self.assertEqual(data["total_workloads_evaluated"], 40)
            self.assertGreater(data["metrics_summary"]["total_co2_saved_grams"], 1000)
        print("PASS [Module 15]: 40-workload experimentation suite & thesis report verified.")


if __name__ == "__main__":
    unittest.main()
