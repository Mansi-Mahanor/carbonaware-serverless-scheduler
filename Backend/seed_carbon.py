from datetime import datetime, timezone
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from data.carbon_forecast import CARBON_FORECAST
from database import record_carbon_data, get_carbon_history

def seed_carbon_data():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    count = 0
    for slot in CARBON_FORECAST:
        t = f"{today}T{slot['time']}:00Z"
        for r in ["Mumbai", "Singapore", "Tokyo", "US East", "CAISO_NORTH"]:
            val = slot.get(r)
            if val is None and r == "CAISO_NORTH":
                val = slot.get("US East", 120) * 0.85
            if val is not None:
                record_carbon_data(t, r, float(val), "Historical Baseline Feed")
                count += 1
    print(f"Seeded {count} carbon data records.")

if __name__ == "__main__":
    seed_carbon_data()
