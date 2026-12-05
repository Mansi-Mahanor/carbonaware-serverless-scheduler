from flask import Blueprint, request, jsonify

from datetime import datetime, timezone

from job_service import (
    create_job,
    get_all_jobs,
    get_job_by_id,
    update_job,
    delete_job,
    cancel_job,
    validate_status_transition
)
from services.workload_executor import (
    execute_controlled_workload,
    process_due_workloads,
    is_execution_due,
    ScheduledTimeNotReachedError,
)


jobs_bp = Blueprint("jobs", __name__)


# ==========================================
# GET ALL JOBS
# ==========================================

@jobs_bp.route("/jobs", methods=["GET"])
def get_jobs():

    try:
        jobs = get_all_jobs()

        return jsonify({
            "success": True,
            "data": jobs
        }), 200

    except Exception as e:

        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


# ==========================================
# GET SINGLE JOB
# ==========================================

@jobs_bp.route("/jobs/<job_id>", methods=["GET"])
def get_job(job_id):

    try:
        job = get_job_by_id(job_id)

        if job is None:
            return jsonify({
                "success": False,
                "message": "Job not found"
            }), 404

        return jsonify({
            "success": True,
            "data": job
        }), 200

    except Exception as e:

        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


# ==========================================
# CREATE JOB
# ==========================================

@jobs_bp.route("/jobs", methods=["POST"])
def add_job():

    try:
        job = request.get_json()

        if not job:
            return jsonify({
                "success": False,
                "message": "No job data provided"
            }), 400

        created_job = create_job(job)

        return jsonify({
            "success": True,
            "message": "Job created successfully",
            "data": created_job
        }), 201

    except Exception as e:

        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


# ==========================================
# UPDATE JOB
# ==========================================

@jobs_bp.route("/jobs/<job_id>", methods=["PUT"])
def edit_job(job_id):

    try:
        job = request.get_json()

        if not job:
            return jsonify({
                "success": False,
                "message": "No update data provided"
            }), 400

        updated_job = update_job(job_id, job)

        if updated_job is None:
            return jsonify({
                "success": False,
                "message": "Job not found"
            }), 404

        return jsonify({
            "success": True,
            "message": "Job updated successfully",
            "data": updated_job
        }), 200

    except Exception as e:

        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


# ==========================================
# DELETE JOB
# ==========================================

@jobs_bp.route("/jobs/<job_id>", methods=["DELETE"])
def remove_job(job_id):

    try:
        deleted = delete_job(job_id)

        if not deleted:
            return jsonify({
                "success": False,
                "message": "Job not found"
            }), 404

        return jsonify({
            "success": True,
            "message": "Job deleted successfully"
        }), 200

    except Exception as e:

        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


# ==========================================
# EXECUTE JOB (DEMONSTRATION SIMULATION)
# ==========================================

@jobs_bp.route("/jobs/<job_id>/execute", methods=["POST"])
def execute_job(job_id):
    """
    Controlled workload execution (Module 7).
    Executes only when the scheduled time (selected_time) has been reached.
    Refuses immediate execution of future-scheduled workloads (HTTP 409).
    """
    try:
        job = get_job_by_id(job_id)

        if job is None:
            return jsonify({
                "success": False,
                "message": "Job not found"
            }), 404

        if job.get("status") == "Completed":
            return jsonify({
                "success": True,
                "message": "Job is already completed.",
                "data": job,
                "executionMode": "Controlled Workload Execution (Simulated Demonstration)"
            }), 200

        # Execute the actual controlled workload only if scheduled time is reached
        res = execute_controlled_workload(job_id)

        return jsonify({
            "success": True,
            "message": res.get("message", "Workload executed successfully."),
            "data": res.get("job"),
            "executionSummary": res.get("output_summary"),
            "executionDurationSeconds": res.get("execution_duration_seconds"),
            "actualRuntimeMinutes": res.get("actual_runtime_minutes"),
            "simulatedRuntimeMinutes": res.get("simulated_runtime_minutes"),
            "executionMode": "Controlled Workload Execution (Simulated Demonstration)"
        }), 200

    except ScheduledTimeNotReachedError as e:
        return jsonify({
            "success": False,
            "message": str(e),
            "scheduledTime": e.scheduled_time,
            "currentTime": e.current_time,
            "status": job.get("status") if job else None,
        }), 409

    except ValueError as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 400

    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


@jobs_bp.route("/jobs/run-due", methods=["POST"])
def run_due_jobs():
    """
    Execute all Scheduled / Waiting workloads whose selected_time has been reached.
    Future workloads remain Scheduled / Waiting.
    """
    try:
        summary = process_due_workloads()
        return jsonify({
            "success": True,
            "data": summary
        }), 200
    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


@jobs_bp.route("/jobs/<job_id>/cancel", methods=["POST"])
def cancel_job_route(job_id):
    """
    Cancel a submitted, scheduled, or waiting workload (Module 6).
    """
    try:
        job = get_job_by_id(job_id)
        if job is None:
            return jsonify({
                "success": False,
                "message": "Job not found"
            }), 404

        cancelled = cancel_job(job_id)
        return jsonify({
            "success": True,
            "message": f"Job {job_id} cancelled successfully.",
            "data": cancelled
        }), 200
    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


# ==========================================
# UPDATE JOB STATUS (LIFECYCLE TRANSITION)
# ==========================================

@jobs_bp.route("/jobs/<job_id>/status", methods=["POST"])
def change_job_status(job_id):
    """
    Update job status with lifecycle transition and schedule-time validation.
    """
    try:
        data = request.get_json(silent=True) or {}
        new_status = data.get("status")

        if not new_status:
            return jsonify({
                "success": False,
                "message": "A 'status' field is required."
            }), 400

        job = get_job_by_id(job_id)

        if job is None:
            return jsonify({
                "success": False,
                "message": "Job not found"
            }), 404

        current_status = job.get("status", "Pending")

        if not validate_status_transition(current_status, new_status):
            return jsonify({
                "success": False,
                "message": f"Invalid status transition from '{current_status}' to '{new_status}'."
            }), 400

        if new_status in ("Running", "Completed"):
            due, scheduled_dt, reason = is_execution_due(job)
            if not due:
                code = 409 if scheduled_dt is not None else 400
                return jsonify({
                    "success": False,
                    "message": reason,
                    "scheduledTime": scheduled_dt.isoformat() if scheduled_dt else None,
                    "status": current_status,
                }), code

        if new_status == "Completed":
            # Execute the controlled workload or require explicit measured runtime
            actual_rt = data.get("actualRuntime", data.get("actual_runtime"))
            if actual_rt is None:
                res = execute_controlled_workload(job_id)
                updated_job = res["job"]
            else:
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                updated_job = update_job(job_id, {
                    "status": "Completed",
                    "actual_runtime": float(actual_rt),
                    "completed_at": now,
                })
        else:
            updated_job = update_job(job_id, {"status": new_status})

        return jsonify({
            "success": True,
            "message": f"Job status transitioned to '{new_status}' successfully.",
            "data": updated_job
        }), 200

    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500
