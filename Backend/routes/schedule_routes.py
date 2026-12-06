import json
import os
import uuid
from pathlib import Path
from werkzeug.utils import secure_filename
from config import DEFAULT_WORKLOAD_POWER_WATTS, SUPPORTED_REGIONS
from services.live_scheduler import schedule_live_workload
from services.multi_region_scheduler import schedule_multi_region, resolve_region_id
from services.watttime_service import get_live_forecast

from flask import Blueprint, request, jsonify
from datetime import datetime, timedelta, timezone
from math import isfinite

from services.scheduler import schedule_workload
from job_service import create_job



def get_forecast_coverage(forecast):
    """Report forecast span and validate continuous five-minute coverage."""
    from datetime import datetime, timedelta, timezone
    from math import isfinite

    data = forecast.get("data", [])
    interval_seconds = forecast.get("intervalSeconds", 300)

    try:
        interval_seconds = float(interval_seconds)
        if not isfinite(interval_seconds) or interval_seconds <= 0:
            interval_seconds = 300
    except (TypeError, ValueError):
        interval_seconds = 300

    if not isinstance(data, list):
        data = []

    timestamps = []
    invalid_points = 0

    for point in data:
        if not isinstance(point, dict):
            invalid_points += 1
            continue

        raw_time = point.get("time")
        raw_intensity = point.get("carbonIntensityGramsPerKWh")

        if raw_time is None or raw_intensity is None:
            invalid_points += 1
            continue

        try:
            timestamp = datetime.fromisoformat(
                str(raw_time).replace("Z", "+00:00")
            )

            if timestamp.tzinfo is None:
                invalid_points += 1
                continue

            intensity = float(raw_intensity)

            if not isfinite(intensity) or intensity < 0:
                invalid_points += 1
                continue

            timestamps.append(timestamp.astimezone(timezone.utc))

        except (TypeError, ValueError, OverflowError):
            invalid_points += 1

    timestamps.sort()

    duplicates = sum(
        1 for index in range(1, len(timestamps))
        if timestamps[index] == timestamps[index - 1]
    )

    unique_timestamps = sorted(set(timestamps))

    missing_intervals = 0

    for index in range(1, len(unique_timestamps)):
        elapsed = (
            unique_timestamps[index] - unique_timestamps[index - 1]
        ).total_seconds()

        if elapsed > interval_seconds:
            missing_intervals += max(
                1, round(elapsed / interval_seconds) - 1
            )
        elif elapsed < interval_seconds:
            # A shorter interval indicates irregular forecast spacing.
            missing_intervals += 1

    continuous = (
        len(unique_timestamps) > 0
        and duplicates == 0
        and missing_intervals == 0
        and invalid_points == 0
    )

    if not unique_timestamps:
        coverage_start = None
        coverage_end = None
        coverage_hours = 0.0
    else:
        coverage_start_dt = unique_timestamps[0]
        coverage_end_dt = (
            unique_timestamps[-1]
            + timedelta(seconds=interval_seconds)
        )

        coverage_start = coverage_start_dt.isoformat()
        coverage_end = coverage_end_dt.isoformat()
        coverage_hours = (
            coverage_end_dt - coverage_start_dt
        ).total_seconds() / 3600

    return {
        "requestedHorizonHours": None,
        "availableForecastPoints": len(data),
        "usableForecastPoints": len(timestamps),
        "coverageStartUtc": coverage_start,
        "coverageEndUtc": coverage_end,
        "availableCoverageHours": round(coverage_hours, 3),
        "duplicateTimestamps": duplicates,
        "missingIntervals": missing_intervals,
        "invalidPoints": invalid_points,
        "continuousCoverage": continuous,
        "coversRequestedHorizon": False,
    }



schedule_bp = Blueprint("schedule", __name__)


@schedule_bp.route("/schedule", methods=["POST"])
def schedule():
    try:
        job = request.get_json()

        # Check request data
        if not job:
            return jsonify({
                "success": False,
                "message": "No job data provided"
            }), 400

        # Get carbon forecast from request
        carbon_forecast = job.get("carbonForecast", [])

        # Run scheduling algorithm
        result = schedule_workload(job, carbon_forecast)

        if result.get("status") != "Scheduled":
            return jsonify({
                "success": True,
                "message": result.get("reason", "No feasible scheduling window was found."),
                "data": result,
                "saved": False
            }), 200

        # Prepare data for database
        job_to_save = {
            "name": job.get("job_name", job.get("name", "Unnamed Job")),
            "type": job.get("type", "Data Processing"),

            "estimatedRuntime": result.get(
                "estimatedRuntime",
                job.get("estimatedRuntime", 30)
            ),

            "deadline": result.get(
                "deadline",
                job.get("deadline", "18:00")
            ),

            "selectedTime": result.get("selectedTime", ""),
            "completionTime": result.get("completionTime"),

            "selectedRegion": result.get(
                "selectedRegion",
                job.get("preferredRegion", "")
            ),

            "carbonIntensity": result.get("carbonIntensity"),
            "powerWatts": result.get("powerWatts", DEFAULT_WORKLOAD_POWER_WATTS),
            "powerAssumptions": result.get("powerAssumptions"),
            "estimatedEnergy": result.get("estimatedEnergy"),
            "estimatedCO2": result.get("estimatedCO2"),
            "baselineCarbonIntensity": result.get("baselineCarbonIntensity"),
            "baselineEnergy": result.get("baselineEnergy"),
            "baselineCo2": result.get("baselineCO2"),
            "co2Saved": result.get("co2Saved"),
            "co2ReductionPercent": result.get("co2ReductionPercent"),
            "delayMinutes": result.get("delayMinutes"),
            "costUsd": result.get("costUsd"),
            "baselineCostUsd": result.get("baselineCostUsd"),
            "optimizationObjective": job.get("optimizationObjective", "Carbon Priority"),

            "status": result.get("status", "Scheduled"),
            "priority": job.get("priority", "Normal"),

            "createdAt": job.get(
                "createdAt",
                datetime.now().strftime("%Y-%m-%d %H:%M")
            ),

            "actualRuntime": None,
            "actualRuntimeSeconds": None,
            "completedAt": None
        }

        # Save scheduled job into database
        saved_job = create_job(job_to_save)

        # Return scheduling result + database record
        return jsonify({
            "success": True,
            "message": "Job scheduled and saved successfully",
            "data": saved_job
        }), 200

    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


@schedule_bp.route("/schedule-live", methods=["POST"])
def schedule_live():
    try:
        uploaded_file = None
        file_metadata = {
            "file_name": None,
            "stored_file_name": None,
            "file_size_bytes": None,
            "file_type": None
        }

        # Support both multipart/form-data and application/json
        if request.content_type and "multipart/form-data" in request.content_type:
            if "job" in request.form:
                try:
                    job = json.loads(request.form["job"])
                except Exception:
                    job = {}
            else:
                job = request.form.to_dict()

            if "file" in request.files:
                uploaded_file = request.files["file"]
        else:
            job = request.get_json(silent=True)

        if not isinstance(job, dict):
            return jsonify({
                "success": False,
                "message": "A JSON or form-encoded job object is required."
            }), 400

        # Type conversion for form submissions
        if isinstance(job.get("carbonAware"), str):
            job["carbonAware"] = job["carbonAware"].lower() in ("true", "1", "yes")
        if isinstance(job.get("allowRegionChange"), str):
            job["allowRegionChange"] = job["allowRegionChange"].lower() in ("true", "1", "yes")
        if isinstance(job.get("estimatedRuntime"), str):
            try:
                job["estimatedRuntime"] = int(job["estimatedRuntime"])
            except ValueError:
                pass
        if isinstance(job.get("candidateRegions"), str):
            try:
                parsed_cr = json.loads(job["candidateRegions"])
                if isinstance(parsed_cr, list):
                    job["candidateRegions"] = parsed_cr
            except Exception:
                job["candidateRegions"] = [r.strip() for r in job["candidateRegions"].split(",") if r.strip()]

        # Validate and process uploaded workload file if attached
        if uploaded_file and uploaded_file.filename:
            raw_filename = uploaded_file.filename
            safe_name = secure_filename(raw_filename) or "workload_file.bin"

            # Calculate actual file size in bytes from the server-side stream
            uploaded_file.seek(0, os.SEEK_END)
            actual_size_bytes = uploaded_file.tell()
            uploaded_file.seek(0)

            MAX_UPLOAD_SIZE = 15 * 1024 * 1024  # 15 MB
            if actual_size_bytes > MAX_UPLOAD_SIZE:
                return jsonify({
                    "success": False,
                    "message": f"Uploaded file exceeds the maximum limit of {MAX_UPLOAD_SIZE // (1024 * 1024)} MB."
                }), 400

            upload_dir = Path(__file__).resolve().parent.parent / "data" / "uploads"
            upload_dir.mkdir(parents=True, exist_ok=True)
            unique_token = uuid.uuid4().hex[:8]
            saved_filename = f"{int(datetime.now(timezone.utc).timestamp())}_{unique_token}_{safe_name}"
            uploaded_file.save(upload_dir / saved_filename)

            file_metadata["file_name"] = raw_filename
            file_metadata["stored_file_name"] = saved_filename
            file_metadata["file_size_bytes"] = actual_size_bytes
            file_metadata["file_type"] = uploaded_file.content_type or "application/octet-stream"

        # Strictly validate the requested forecast horizon.
        raw_horizon = job.get("horizonHours", 24)

        if isinstance(raw_horizon, bool):
            return jsonify({
                "success": False,
                "message": "horizonHours must be a whole number from 1 to 72."
            }), 400

        try:
            numeric_horizon = float(raw_horizon)
        except (TypeError, ValueError, OverflowError):
            return jsonify({
                "success": False,
                "message": "horizonHours must be a whole number from 1 to 72."
            }), 400

        if (
            not isfinite(numeric_horizon)
            or not numeric_horizon.is_integer()
            or not 1 <= numeric_horizon <= 72
        ):
            return jsonify({
                "success": False,
                "message": "horizonHours must be a whole number from 1 to 72."
            }), 400

        horizon_hours = int(numeric_horizon)
        job["horizonHours"] = horizon_hours

        allow_region_change = bool(job.get("allowRegionChange", False))
        raw_region = job.get("region") or job.get("preferredRegion") or "CAISO_NORTH"
        candidate_regions = job.get("candidateRegions")
        is_auto_region = isinstance(raw_region, str) and raw_region.strip().upper() in ("AUTO", "MULTI_REGION", "MULTI-REGION")

        use_multi_region = (
            allow_region_change
            or is_auto_region
            or (isinstance(candidate_regions, list) and len(candidate_regions) > 1)
        )

        if use_multi_region:
            data_size_gb = job.get("dataSizeGb", 0.0)
            result = schedule_multi_region(
                job=job,
                candidate_regions=candidate_regions,
                data_size_gb=data_size_gb,
                forecast_fetcher=get_live_forecast,
            )
            coverage = {
                "requestedHorizonHours": horizon_hours,
                "coverageStatus": result.get("coverageStatus"),
                "regionsEvaluated": result.get("regionsEvaluated"),
                "regionsAvailable": result.get("regionsAvailable"),
            }
            if result.get("status") == "Unavailable":
                return jsonify({
                    "success": False,
                    "message": result.get("reason", "Live regional forecasts unavailable."),
                    "data": result,
                    "warnings": result.get("warnings", []),
                    "saved": False,
                }), 502

            if result.get("status") != "Scheduled":
                return jsonify({
                    "success": True,
                    "message": result.get("reason", "No feasible scheduling window was found."),
                    "data": result,
                    "forecastCoverage": coverage,
                    "saved": False,
                }), 200
        else:
            single_region_id = resolve_region_id(raw_region) or "CAISO_NORTH"
            region_profile = SUPPORTED_REGIONS[single_region_id]
            watttime_code = region_profile["watttime_region"]

            try:
                forecast = get_live_forecast(
                    region=watttime_code,
                    signal_type="co2_moer",
                    horizon_hours=horizon_hours,
                )
            except Exception as forecast_err:
                return jsonify({
                    "success": False,
                    "message": f"Failed to retrieve live forecast for {single_region_id}: {forecast_err}",
                    "region": single_region_id,
                    "saved": False,
                }), 502

            coverage = get_forecast_coverage(forecast)
            coverage["requestedHorizonHours"] = horizon_hours
            coverage["coversRequestedHorizon"] = (
                coverage["availableCoverageHours"] >= horizon_hours
                and coverage["continuousCoverage"]
            )

            result = schedule_live_workload(job, forecast)
            if result.get("status") == "Scheduled":
                result["region"] = single_region_id
                result["cloudRegion"] = region_profile["cloud_region"]
                result["coverageStatus"] = "complete"
                result["warnings"] = []
                result["regionalMetadata"] = {
                    "multiRegionEnabled": False,
                    "coverageStatus": "complete",
                    "regionsRequested": [single_region_id],
                    "regionsAvailable": 1,
                    "selectedRegion": single_region_id,
                    "selectedCloudRegion": region_profile["cloud_region"],
                    "warnings": [],
                }

            if result.get("status") != "Scheduled":
                return jsonify({
                    "success": True,
                    "message": "No feasible scheduling window was found.",
                    "data": result,
                    "forecastCoverage": coverage,
                    "saved": False,
                }), 200

        now = datetime.now().astimezone().isoformat(timespec="seconds")

        job_to_save = {
            "name": job.get(
                "job_name",
                job.get("name", "Unnamed Job")
            ),
            "type": job.get("type", "Data Processing"),
            "estimatedRuntime": result["estimatedRuntime"],
            "actualRuntime": None,
            "actualRuntimeSeconds": None,
            "deadline": result["deadlineUtc"],
            "selectedTime": result["selectedTimeUtc"],
            "completionTime": result["completionTimeUtc"],
            "selectedRegion": result["region"],
            "carbonIntensity": result["averageCarbonIntensityGramsPerKWh"],
            "powerWatts": result.get("powerWatts", DEFAULT_WORKLOAD_POWER_WATTS),
            "powerAssumptions": result.get("powerAssumptions"),
            "estimatedEnergy": result["estimatedEnergyKWh"],
            "estimatedCO2": result["estimatedCO2Grams"],
            "baselineCarbonIntensity": result.get("baselineCarbonIntensityGramsPerKWh"),
            "baselineEnergy": result.get("baselineEnergyKWh"),
            "baselineCo2": result.get("baselineCO2Grams"),
            "co2Saved": result["co2SavedGramsVsEarliest"],
            "co2ReductionPercent": result.get("co2ReductionPercent"),
            "delayMinutes": result.get("delayMinutes"),
            "costUsd": result.get("costUsd"),
            "baselineCostUsd": result.get("baselineCostUsd"),
            "optimizationObjective": result.get(
                "optimizationObjective",
                job.get("optimizationObjective", "Carbon"),
            ),
            "optimizationMetadata": result.get("optimizationMetadata"),
            "regionalMetadata": result.get("regionalMetadata"),
            "status": "Scheduled",
            "priority": job.get("priority", "Normal"),
            "file_name": file_metadata["file_name"],
            "stored_file_name": file_metadata["stored_file_name"],
            "file_size_bytes": file_metadata["file_size_bytes"],
            "file_type": file_metadata["file_type"],
            "createdAt": now,
            "completedAt": None
        }

        # Persist only a successfully scheduled workload.
        saved_job = create_job(job_to_save)

        response_data = {
            **result,
            "jobId": saved_job["job_id"],
            "saved": True,
            "savedJob": saved_job,
            "forecastCoverage": coverage
        }

        return jsonify({
            "success": True,
            "message": "Live workload scheduled and saved successfully.",
            "data": response_data
        }), 201

    except ValueError as error:
        return jsonify({
            "success": False,
            "message": str(error)
        }), 400

    except Exception:
        import traceback
        traceback.print_exc()

        return jsonify({
            "success": False,
            "message": (
                "Live scheduling or database saving failed. "
                "Check the backend terminal."
            )
        }), 500
