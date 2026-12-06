import os
import threading
import time
from flask import Flask, jsonify, request
from flask_cors import CORS

from config import SUPPORTED_REGIONS
from database import init_db, get_db_connection
from routes.schedule_routes import schedule_bp
from routes.jobs import jobs_bp
from routes.carbon import carbon_bp
from routes.analytics import analytics_bp
from services.watttime_service import check_watttime_status, get_live_forecast
from services.workload_executor import process_due_workloads


app = Flask(__name__)

# Allow React frontend to communicate with Flask
CORS(app)


# Initialize database
init_db()


# Register API routes
app.register_blueprint(schedule_bp, url_prefix="/api")
app.register_blueprint(jobs_bp, url_prefix="/api")
app.register_blueprint(carbon_bp, url_prefix="/api")
app.register_blueprint(analytics_bp, url_prefix="/api")


def start_due_job_worker(interval_seconds=15):
    """
    Start a background daemon thread that executes due Scheduled/Waiting jobs
    once their selected_time is reached.
    """
    def _worker():
        while True:
            try:
                process_due_workloads()
            except Exception as exc:
                print(f"[DueJobWorker] Error checking due jobs: {exc}")
            time.sleep(interval_seconds)

    thread = threading.Thread(target=_worker, daemon=True, name="DueJobWorker")
    thread.start()
    return thread


@app.route("/api/health", methods=["GET"])
def health():
    db_ok = False
    db_error = None
    try:
        conn = get_db_connection()
        conn.execute("SELECT 1").fetchone()
        conn.close()
        db_ok = True
    except Exception as exc:
        db_error = str(exc)

    wt_status = check_watttime_status()
    check_live = str(request.args.get("check_live", "")).lower() in ("1", "true", "yes")
    wt_live_ok = None
    wt_live_message = None

    if check_live:
        if not wt_status["configured"]:
            wt_live_ok = False
            wt_live_message = wt_status["message"]
        else:
            try:
                probe = get_live_forecast(region="CAISO_NORTH", horizon_hours=1)
                wt_live_ok = len(probe.get("data", [])) > 0
                wt_live_message = (
                    f"Verified live WattTime forecast ({len(probe.get('data', []))} points for CAISO_NORTH)"
                )
            except Exception as exc:
                wt_live_ok = False
                wt_live_message = str(exc)

    return jsonify({
        "success": True,
        "message": "Carbon-Aware Scheduler Backend is running",
        "database": {
            "connected": db_ok,
            "engine": "SQLite",
            "error": db_error,
        },
        "watttime": {
            **wt_status,
            "liveVerified": wt_live_ok,
            "liveMessage": wt_live_message,
        },
        "supportedRegionsCount": len(SUPPORTED_REGIONS),
    })


if __name__ == "__main__":
    # Avoid duplicate threads under Flask reloader
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true" or not app.debug:
        start_due_job_worker(interval_seconds=15)
    app.run(debug=True, port=5000)
