import sqlite3
from pathlib import Path
from datetime import datetime
from config import DEFAULT_WORKLOAD_POWER_WATTS, DEFAULT_REGION, DEFAULT_CPU_CORES, DEFAULT_MEMORY_GB

# Database file will be created inside backend/data
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

DATABASE_PATH = DATA_DIR / "scheduler.db"

JOBS_TABLE_COLUMNS_SQL = """
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    job_id TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    type TEXT NOT NULL,

    estimated_runtime INTEGER NOT NULL,
    actual_runtime REAL,
    actual_runtime_seconds REAL,

    deadline TEXT NOT NULL,
    selected_time TEXT NOT NULL,
    completion_time TEXT,

    region TEXT NOT NULL,
    carbon_intensity REAL,

    power_watts REAL DEFAULT 60.76,
    power_assumptions TEXT,
    estimated_energy REAL,
    estimated_co2 REAL,
    co2_saved REAL,

    baseline_carbon_intensity REAL,
    baseline_energy REAL,
    baseline_co2 REAL,
    baseline_cost_usd REAL,
    cost_usd REAL,
    co2_reduction_percent REAL,
    delay_minutes INTEGER,

    status TEXT NOT NULL,
    priority TEXT NOT NULL,

    file_name TEXT,
    stored_file_name TEXT,
    file_size_bytes INTEGER,
    file_type TEXT,

    optimization_objective TEXT DEFAULT 'Carbon',
    optimization_metadata TEXT,
    regional_metadata TEXT,
    execution_output TEXT,

    created_at TEXT NOT NULL,
    completed_at TEXT
"""


def get_db_connection():
    """
    Create and return a SQLite database connection.
    """
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def _migrate_jobs_table_if_needed(connection):
    """
    Safely migrate existing jobs table so measurement columns
    (carbon_intensity, estimated_energy, estimated_co2, actual_runtime)
    allow NULL for missing/pending values without losing existing rows.
    """
    cursor = connection.execute("PRAGMA table_info(jobs)")
    col_info = {row["name"]: dict(row) for row in cursor.fetchall()}

    # Add any newly introduced columns first
    columns_to_add = [
        ("actual_runtime_seconds", "REAL"),
        ("power_watts", f"REAL DEFAULT {DEFAULT_WORKLOAD_POWER_WATTS}"),
        ("power_assumptions", "TEXT"),
        ("baseline_carbon_intensity", "REAL"),
        ("baseline_energy", "REAL"),
        ("file_name", "TEXT"),
        ("stored_file_name", "TEXT"),
        ("file_size_bytes", "INTEGER"),
        ("file_type", "TEXT"),
        ("cost_usd", "REAL"),
        ("baseline_co2", "REAL"),
        ("baseline_cost_usd", "REAL"),
        ("co2_reduction_percent", "REAL"),
        ("delay_minutes", "INTEGER"),
        ("optimization_objective", "TEXT DEFAULT 'Carbon'"),
        ("optimization_metadata", "TEXT"),
        ("regional_metadata", "TEXT"),
        ("execution_output", "TEXT"),
    ]

    for col_name, col_type in columns_to_add:
        if col_name not in col_info:
            connection.execute(f"ALTER TABLE jobs ADD COLUMN {col_name} {col_type}")

    # Refresh column info after additions
    cursor = connection.execute("PRAGMA table_info(jobs)")
    col_info = {row["name"]: dict(row) for row in cursor.fetchall()}

    needs_nullable_migration = any(
        col_info.get(c, {}).get("notnull", 0) == 1
        for c in ("carbon_intensity", "estimated_energy", "estimated_co2")
    )

    if needs_nullable_migration:
        ordered_cols = [
            "id", "job_id", "name", "type",
            "estimated_runtime", "actual_runtime", "actual_runtime_seconds",
            "deadline", "selected_time", "completion_time",
            "region", "carbon_intensity",
            "power_watts", "power_assumptions", "estimated_energy", "estimated_co2", "co2_saved",
            "baseline_carbon_intensity", "baseline_energy", "baseline_co2",
            "baseline_cost_usd", "cost_usd", "co2_reduction_percent", "delay_minutes",
            "status", "priority",
            "file_name", "stored_file_name", "file_size_bytes", "file_type",
            "optimization_objective", "optimization_metadata", "regional_metadata", "execution_output",
            "created_at", "completed_at"
        ]
        old_count = connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]

        connection.execute("DROP TABLE IF EXISTS jobs_migrated")
        connection.execute(f"CREATE TABLE jobs_migrated ({JOBS_TABLE_COLUMNS_SQL})")

        cols_csv = ", ".join(ordered_cols)
        connection.execute(
            f"INSERT INTO jobs_migrated ({cols_csv}) SELECT {cols_csv} FROM jobs"
        )

        new_count = connection.execute("SELECT COUNT(*) FROM jobs_migrated").fetchone()[0]
        if new_count != old_count:
            connection.rollback()
            raise RuntimeError(
                f"Non-destructive migration aborted: row count mismatch ({new_count} != {old_count})."
            )

        connection.execute("DROP TABLE jobs")
        connection.execute("ALTER TABLE jobs_migrated RENAME TO jobs")


def init_db():
    """
    Create jobs and carbon_data tables if they do not already exist.
    Perform non-destructive migrations for additional columns and nullable measurements.
    """
    connection = get_db_connection()

    # 1. Jobs Table
    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS jobs (
            {JOBS_TABLE_COLUMNS_SQL}
        )
    """)

    # 2. Carbon Data Table (Module 4)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS carbon_data (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            region TEXT NOT NULL,
            carbon_intensity REAL NOT NULL,
            source TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_carbon_data_region_time
        ON carbon_data (region, timestamp)
    """)

    # 3. Persistent User Preferences / Settings Table
    connection.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            default_region TEXT NOT NULL,
            carbon_aware INTEGER NOT NULL DEFAULT 1,
            allow_region_change INTEGER NOT NULL DEFAULT 1,
            optimization_objective TEXT NOT NULL DEFAULT 'Carbon',
            runtime_safety_margin TEXT NOT NULL DEFAULT '10%',
            cpu_cores REAL NOT NULL DEFAULT 2.0,
            memory_gb REAL NOT NULL DEFAULT 2.0,
            updated_at TEXT NOT NULL
        )
    """)

    existing_settings = connection.execute("SELECT id FROM settings WHERE id = 1").fetchone()
    if existing_settings is None:
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        connection.execute(
            """
            INSERT INTO settings (
                id, default_region, carbon_aware, allow_region_change,
                optimization_objective, runtime_safety_margin,
                cpu_cores, memory_gb, updated_at
            )
            VALUES (1, ?, 1, 1, 'Carbon', '10%', ?, ?, ?)
            """,
            (DEFAULT_REGION, DEFAULT_CPU_CORES, DEFAULT_MEMORY_GB, now_iso),
        )

    _migrate_jobs_table_if_needed(connection)

    connection.commit()
    connection.close()


def record_carbon_data(timestamp, region, carbon_intensity, source):
    """
    Store or update a carbon intensity reading in the carbon_data table.
    """
    if carbon_intensity is None:
        return False

    try:
        conn = get_db_connection()
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        existing = conn.execute(
            "SELECT id FROM carbon_data WHERE region = ? AND timestamp = ?",
            (region, timestamp)
        ).fetchone()

        if existing:
            conn.execute(
                """UPDATE carbon_data
                   SET carbon_intensity = ?, source = ?, created_at = ?
                   WHERE id = ?""",
                (carbon_intensity, source, now, existing["id"])
            )
        else:
            conn.execute(
                """INSERT INTO carbon_data (timestamp, region, carbon_intensity, source, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (timestamp, region, carbon_intensity, source, now)
            )
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        print(f"Error recording carbon data: {e}")
        return False


def get_carbon_history(region=None, limit=100):
    """
    Retrieve historical carbon records from the database.
    """
    conn = get_db_connection()
    if region:
        rows = conn.execute(
            """SELECT * FROM carbon_data
               WHERE region = ?
               ORDER BY timestamp DESC
               LIMIT ?""",
            (region, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT * FROM carbon_data
               ORDER BY timestamp DESC
               LIMIT ?""",
            (limit,)
        ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_settings():
    """Retrieve persisted scheduler preferences from the settings table."""
    init_db()
    conn = get_db_connection()
    row = conn.execute("SELECT * FROM settings WHERE id = 1").fetchone()
    conn.close()
    if row is None:
        return {
            "defaultRegion": DEFAULT_REGION,
            "carbonAware": True,
            "allowRegionChange": True,
            "optimizationObjective": "Carbon",
            "runtimeSafetyMargin": "10%",
            "cpuCores": DEFAULT_CPU_CORES,
            "memoryGb": DEFAULT_MEMORY_GB,
            "updatedAt": None,
        }
    d = dict(row)
    return {
        "defaultRegion": d["default_region"],
        "carbonAware": bool(d["carbon_aware"]),
        "allowRegionChange": bool(d["allow_region_change"]),
        "optimizationObjective": d["optimization_objective"],
        "runtimeSafetyMargin": d["runtime_safety_margin"],
        "cpuCores": float(d["cpu_cores"]),
        "memoryGb": float(d["memory_gb"]),
        "updatedAt": d["updated_at"],
    }


def update_settings(payload):
    """Persist updated scheduler preferences into the settings table."""
    current = get_settings()
    now_iso = datetime.now().astimezone().isoformat(timespec="seconds")

    default_region = payload.get("defaultRegion", current["defaultRegion"])
    carbon_aware = bool(payload.get("carbonAware", current["carbonAware"]))
    allow_region_change = bool(payload.get("allowRegionChange", current["allowRegionChange"]))
    optimization_objective = payload.get("optimizationObjective", current["optimizationObjective"])
    runtime_safety_margin = str(payload.get("runtimeSafetyMargin", current["runtimeSafetyMargin"]))
    cpu_cores = float(payload.get("cpuCores", current["cpuCores"]))
    memory_gb = float(payload.get("memoryGb", current["memoryGb"]))

    conn = get_db_connection()
    conn.execute(
        """
        UPDATE settings
        SET
            default_region = ?,
            carbon_aware = ?,
            allow_region_change = ?,
            optimization_objective = ?,
            runtime_safety_margin = ?,
            cpu_cores = ?,
            memory_gb = ?,
            updated_at = ?
        WHERE id = 1
        """,
        (
            default_region,
            1 if carbon_aware else 0,
            1 if allow_region_change else 0,
            optimization_objective,
            runtime_safety_margin,
            cpu_cores,
            memory_gb,
            now_iso,
        ),
    )
    conn.commit()
    conn.close()
    return get_settings()


if __name__ == "__main__":
    init_db()
    print("Database initialized successfully.")
    print(f"Database location: {DATABASE_PATH}")
