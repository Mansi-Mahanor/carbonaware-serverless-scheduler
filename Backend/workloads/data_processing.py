"""
Controlled Workload 1: Data Processing (Module 7).

Performs real end-to-end data processing:
    1. Ingests CSV dataset (uploaded or generated)
    2. Excludes identifier columns (e.g. id, *_id, uuid) from measurement statistics
    3. Handles missing/invalid cells and computes statistics across all numeric columns
    4. Preserves existing category and metric_value summary compatibility
    5. Writes structured output artifacts
"""

import os
import csv
import json
import math
import time
from pathlib import Path


MISSING_MARKERS = {"", "na", "n/a", "nan", "null", "none", "-", "--"}

EXACT_IDENTIFIER_NAMES = {
    "id",
    "_id",
    "uuid",
    "guid",
    "index",
    "idx",
    "row",
    "rowid",
    "row_id",
    "record_id",
    "job_id",
    "user_id",
    "patient_id",
    "customer_id",
    "order_id",
    "transaction_id",
    "serial",
    "serial_no",
    "sno",
    "sr_no",
    "srno",
    "row_num",
    "rownum",
    "key",
}


def is_identifier_column(column_name):
    """
    Detect identifier columns that should not be aggregated as physical measurements.
    """
    if not column_name or not isinstance(column_name, str):
        return True

    norm = column_name.strip().lower().replace("-", "_").replace(" ", "_")
    if norm in EXACT_IDENTIFIER_NAMES:
        return True
    if norm.endswith(("_id", "_uuid", "_guid", "_index", "_idx", "_key")):
        return True
    if norm.startswith(("id_", "uuid_", "guid_")):
        return True
    return False


def _try_parse_finite_float(raw_value):
    """
    Parse a CSV cell into (value, kind) where kind in {'valid', 'missing', 'invalid'}.
    """
    if raw_value is None:
        return None, "missing"

    text = str(raw_value).strip()
    if text.lower() in MISSING_MARKERS:
        return None, "missing"

    try:
        numeric = float(text)
    except (TypeError, ValueError, OverflowError):
        return None, "invalid"

    if not math.isfinite(numeric):
        return None, "invalid"

    return numeric, "valid"


def _compute_stats(values, missing_or_invalid_count=0):
    """Compute descriptive summary statistics for a non-empty list of finite floats."""
    count = len(values)
    if count == 0:
        return {
            "count": 0,
            "missing_or_invalid_count": missing_or_invalid_count,
            "sum": None,
            "mean": None,
            "std_dev": None,
            "min": None,
            "max": None,
        }

    sum_val = sum(values)
    mean_val = sum_val / count

    variance = 0.0
    if count > 1:
        variance = sum((x - mean_val) ** 2 for x in values) / (count - 1)
    std_dev = math.sqrt(variance)

    return {
        "count": count,
        "missing_or_invalid_count": missing_or_invalid_count,
        "sum": round(sum_val, 2),
        "mean": round(mean_val, 2),
        "std_dev": round(std_dev, 2),
        "min": round(min(values), 2),
        "max": round(max(values), 2),
    }


def run_data_processing(input_file_path=None, output_dir=None):
    """
    Execute CSV data processing workload.
    """
    start_time = time.time()

    if output_dir is None:
        output_dir = Path(__file__).resolve().parent.parent / "data" / "outputs"
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    fieldnames = []

    # If user uploaded an actual CSV file, process it
    if input_file_path and os.path.exists(input_file_path):
        try:
            with open(input_file_path, "r", encoding="utf-8", errors="replace") as f:
                reader = csv.DictReader(f)
                fieldnames = [fn for fn in (reader.fieldnames or []) if fn]
                rows = list(reader)
        except Exception as e:
            print(f"Warning: could not read {input_file_path}: {e}")

    # Fallback to generating a representative batch dataset if empty or no file
    if not rows:
        categories = ["Compute", "Storage", "Network", "Database", "AI"]
        for i in range(1, 1001):
            category = categories[i % len(categories)]
            val = round(10.0 + (i * 0.35) % 150.0, 2)
            rows.append({
                "record_id": f"REC-{i:05d}",
                "category": category,
                "metric_value": str(val),
                "energy_factor": str(round(val * 0.045, 3))
            })
        fieldnames = ["record_id", "category", "metric_value", "energy_factor"]

    if not fieldnames and rows:
        fieldnames = [k for k in rows[0].keys() if k]

    total_records = len(rows)
    category_counts = {}

    for row in rows:
        cat = row.get("category", "General")
        if cat is None or str(cat).strip() == "":
            cat = "General"
        category_counts[cat] = category_counts.get(cat, 0) + 1

    # Detect identifier vs measurement columns and compute per-column statistics
    excluded_identifier_columns = []
    column_statistics = {}

    for col in fieldnames:
        if is_identifier_column(col):
            excluded_identifier_columns.append(col)
            continue

        valid_values = []
        missing_count = 0
        invalid_count = 0

        for row in rows:
            num_val, kind = _try_parse_finite_float(row.get(col))
            if kind == "valid":
                valid_values.append(num_val)
            elif kind == "missing":
                missing_count += 1
            else:
                invalid_count += 1

        # Treat column as numeric if it has valid numbers and isn't predominantly non-numeric text
        if valid_values and len(valid_values) >= invalid_count:
            column_statistics[col] = _compute_stats(
                valid_values,
                missing_or_invalid_count=missing_count + invalid_count
            )

    # Preserve metric_value as primary statistics if present; otherwise first processed numeric column
    if "metric_value" in column_statistics:
        primary_col = "metric_value"
        primary_stats = dict(column_statistics["metric_value"])
    elif column_statistics:
        primary_col = next(iter(column_statistics))
        primary_stats = dict(column_statistics[primary_col])
    else:
        primary_col = None
        primary_stats = _compute_stats([], missing_or_invalid_count=0)

    # Maintain exact legacy keys on top-level statistics
    legacy_statistics = {
        "sum": primary_stats["sum"] if primary_stats["sum"] is not None else 0.0,
        "mean": primary_stats["mean"] if primary_stats["mean"] is not None else 0.0,
        "std_dev": primary_stats["std_dev"] if primary_stats["std_dev"] is not None else 0.0,
        "min": primary_stats["min"] if primary_stats["min"] is not None else 0.0,
        "max": primary_stats["max"] if primary_stats["max"] is not None else 0.0,
    }

    execution_duration_sec = round(time.time() - start_time, 4)

    summary = {
        "workload_type": "Data Processing",
        "records_processed": total_records,
        "category_distribution": category_counts,
        "primary_metric_column": primary_col,
        "numeric_columns_processed": list(column_statistics.keys()),
        "excluded_identifier_columns": excluded_identifier_columns,
        "statistics": legacy_statistics,
        "column_statistics": column_statistics,
        "execution_duration_seconds": execution_duration_sec,
        "status": "Success"
    }

    summary_file = output_dir / "processing_summary.json"
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    return summary


if __name__ == "__main__":
    res = run_data_processing()
    print("Data processing complete:", res)
