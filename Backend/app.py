import os
import threading
import time
from flask import Flask, jsonify
from flask_cors import CORS

from database import init_db
from routes.schedule_routes import schedule_bp
from routes.jobs import jobs_bp
from routes.carbon import carbon_bp
from routes.analytics import analytics_bp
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

    return jsonify({
        "success": True,
        "message": "Carbon-Aware Scheduler Backend is running"
    })


if __name__ == "__main__":
    # Avoid duplicate threads under Flask reloader
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true" or not app.debug:
        start_due_job_worker(interval_seconds=15)
    app.run(debug=True, port=5000)
