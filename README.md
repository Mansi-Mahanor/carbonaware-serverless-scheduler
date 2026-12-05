# Carbon-Aware Serverless Workload Scheduler

A comprehensive full-stack engineering system that schedules deferrable serverless cloud workloads based on real-time marginal carbon intensity forecasts (WattTime API v3), balancing user runtime constraints, execution deadlines, multi-region placement, serverless cost, and grid emission optimization.

---

## 1. System Architecture

```text
┌────────────────────────────────────────────────────────────────────────┐
│                        React + Vite Frontend (SPA)                     │
│  - Dashboard: Real-time metrics, active 5-min gauge, system highlights │
│  - Schedule Workload: Workload parameters, file upload, multi-objective│
│  - Workload Jobs: Unified jobs state, search, status filtering         │
│  - Job Details: Workload file card, baseline comparison, execution run │
│  - Carbon Forecast: Recharts trajectory, dynamic Y-axis, slot table    │
│  - Execution History: Scientific comparison (Immediate vs Scheduled)   │
└────────────────────────────────────▲───────────────────────────────────┘
                                     │ HTTP REST (JSON / Multipart)
┌────────────────────────────────────▼───────────────────────────────────┐
│                          Flask Backend (Python 3)                      │
│  - routes/schedule_routes.py : /api/schedule-live, /api/schedule       │
│  - routes/jobs.py            : /api/jobs, /jobs/<id>/execute, /cancel  │
│  - routes/analytics.py       : /api/analytics, /carbon/history, /regions│
│  - services/watttime_service : Auth session, token caching, fetch MOER │
│  - services/live_scheduler   : 5-minute continuous window minimization │
│  - services/workload_executor: Real controlled workload execution      │
│  - services/emissions_service: Scientific Energy (kWh) & CO2 (g) model │
│  - services/cost_service     : Cloud serverless GB-second pricing      │
│  - services/baseline_comp    : Immediate vs Carbon-Aware comparison    │
│  - services/multi_region     : Carbon + Latency + Transfer Cost score  │
│  - services/multi_objective  : Carbon Priority, Cost Priority, Balanced│
│  - database.py               : SQLite persistence (jobs & carbon_data) │
└────────────────────────────────────▲───────────────────────────────────┘
                                     │
           ┌─────────────────────────┴─────────────────────────┐
           ▼                                                   ▼
┌──────────────────────────┐                       ┌──────────────────────┐
│        SQLite DB         │                       │   WattTime API v3    │
│  - jobs (metadata & cost)│                       │ /v3/forecast (MOER)  │
│  - carbon_data (history) │                       │ Region: CAISO_NORTH  │
└──────────────────────────┘                       └──────────────────────┘
```

---

## 2. Complete Modules Implementation (Modules 0 to 15)

| Module | Title | Primary Components & Implementation Highlights |
|---|---|---|
| **Module 0** | **Frontend API Contract** | Formalized REST specifications for `/api/schedule`, `/api/schedule-live`, `/api/jobs`, error codes, and payload schema. |
| **Module 1** | **Backend Scaffold** | Modular Flask REST application with CORS, environment configuration, and health check. |
| **Module 2** | **Frontend Integration** | Connected React frontend with live Flask API endpoints; synchronized state across pages. |
| **Module 3** | **Job Model & SQLite DB** | Robust SQLite schema with non-destructive migrations storing execution parameters, file metadata, cost, and lifecycle states. |
| **Module 4** | **Carbon Data Service** | `carbon_data` table storing timestamped regional intensities; integrated with WattTime API v3 with caching and query endpoints. |
| **Module 5** | **Carbon-Aware Algorithm** | Dynamic continuous 5-minute window minimization; selects lowest-emission feasible slot before user deadline. |
| **Module 6** | **Job Queue & Status** | Full state machine: `Submitted` → `Scheduled` → `Waiting` → `Running` → `Completed`, with `Cancelled` and `Failed` handlers. |
| **Module 7** | **Workload Execution ⭐** | Real controlled workload implementations in `Backend/workloads/`: `data_processing.py`, `ml_training.py`, `file_processing.py`. Executes workloads, records output summaries and actual runtimes. |
| **Module 8** | **Energy & CO₂ Engine ⭐⭐⭐** | Scientific hardware power model: $E = (P 	imes t)/1000\text{ kWh}$ and $CO_2 = E 	imes I\text{ g}$. Implemented in `services/emissions_service.py`. |
| **Module 9** | **Baseline Comparison ⭐⭐⭐** | Controlled paired evaluation between Immediate Unscheduled Execution vs Carbon-Aware Scheduled Execution; computes $CO_2$ saved, % reduction, and delay. |
| **Module 10** | **Serverless Cost Calculation** | Cloud serverless pricing model based on GB-seconds ($0.0000166667/GB-s) with regional multipliers and off-peak clean grid discounts. |
| **Module 11** | **Multi-Region Scheduling ⭐⭐⭐** | Evaluates placement across candidate cloud regions using composite penalty: $\text{Score} = \text{Carbon} + \text{Latency penalty} + \text{Transfer cost penalty}$. |
| **Module 12** | **Multi-Objective Scheduler ⭐⭐⭐** | Multi-attribute decision optimization supporting `Carbon Priority` (70/15/15), `Cost Priority` (15/70/15), and `Balanced` (40/40/20) weights. |
| **Module 13** | **Analytics APIs** | `GET /api/analytics`, `GET /api/carbon/history`, `GET /api/jobs/history`, and `GET /api/regions`. |
| **Module 14** | **AWS Serverless Implementation** | AWS SAM template (`template.yaml`), Lambda event handlers (`lambda_handlers.py`), Step Functions state machine, and cloud deployment guide (`serverless_guide.md`). |
| **Module 15** | **Testing & Experimentation ⭐⭐⭐** | 40-workload empirical simulation suite (`run_experimentation.py`); generated `experiment_results.csv`, `experiment_results.json`, and academic report (`experiment_report.md`). |

---

## 3. Technology Stack

- **Frontend**: React 18, Vite, React Router 6, Recharts, Lucide Icons, CSS3.
- **Backend**: Python 3.10+, Flask, Flask-CORS, Requests.
- **Database**: SQLite 3 (with automatic non-destructive column migrations).
- **Carbon Data**: WattTime API v3 (`co2_moer` marginal emissions rate).
- **Cloud Blueprint**: AWS SAM, Lambda, DynamoDB, Step Functions, EventBridge.

---

## 4. Setup and Installation

### Prerequisites
- Python 3.10 or higher
- Node.js 18 or higher with npm
- Git

### 1. Clone the repository
```bash
git clone https://github.com/Mansi-Mahanor/carbonaware-serverless-scheduler.git
cd Carbon-Aware-Scheduler
```

### 2. Configure Backend Environment
Create or verify `Backend/.env`:
```env
WATTTIME_USER=your_watttime_username
WATTTIME_PASSWORD=your_watttime_password
FLASK_ENV=development
PORT=5000
```

### 3. Run Backend Server
```bash
cd Backend
pip install -r requirements.txt
python app.py
```
The Flask API starts at `http://127.0.0.1:5000`.

### 4. Run Frontend Application
Open a new terminal window:
```bash
cd Frontend
npm install
npm run dev
```
Open your browser at `http://localhost:5173`.

---

## 5. Automated Testing & Verification

Run the comprehensive test suites from the repository root:

### All Modules Test Suite (Modules 0 through 15)
```powershell
$env:PYTHONPATH="Backend"; python -m unittest Backend/test_all_modules.py
```

### Full Verification (All 31 Unit & Integration Tests)
```powershell
$env:PYTHONPATH="Backend"; python -m unittest Backend/test_all_modules.py Backend/test_phases_suite.py Backend/test_live_scheduler.py
```

### Run Module 15 Empirical Experimentation Suite (40 Workloads)
```powershell
python Backend/experimentation/run_experimentation.py
```

### Production Frontend Build Verification
```powershell
npm --prefix Frontend run build
```

---

## 6. Key Empirical Findings (Module 15 Experiment)

- **Workloads Evaluated:** 40 heterogeneous cloud workloads
- **Overall Carbon Reduction:** **52.0%** (1,942.36 g CO₂ saved across 40 workloads)
- **Overall Cost Savings:** **9.84%** reduction in serverless execution costs
- **Average Scheduling Deferral:** **276.0 minutes** (feasible within all workload deadlines)
- **Feasibility Success Rate:** **100.0%** (0 deadline violations)

---

## 7. API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health` | Backend health check |
| `GET` | `/api/carbon/live-forecast` | Normalized WattTime 5-minute forecast points |
| `POST` | `/api/schedule-live` | Carbon-aware live scheduling (accepts JSON or `multipart/form-data`) |
| `POST` | `/api/schedule` | Legacy regional scheduler |
| `GET` | `/api/jobs` | Retrieve all submitted workloads with file metadata |
| `GET` | `/api/jobs/<job_id>` | Retrieve workload details by ID |
| `POST` | `/api/jobs/<job_id>/status` | Update workload status with lifecycle transition validation |
| `POST` | `/api/jobs/<job_id>/execute` | Run controlled workload execution (data processing, ML training, file processing) |
| `POST` | `/api/jobs/<job_id>/cancel` | Cancel a scheduled, waiting, or pending workload |
| `GET` | `/api/analytics` | Aggregated carbon, cost, and scheduling analytics |
| `GET` | `/api/carbon/history` | Historical carbon intensity records from SQLite |
| `GET` | `/api/jobs/history` | Historical completed workloads with baseline metrics |
| `GET` | `/api/regions` | Regional cloud & grid telemetry profiles |
| `POST` | `/api/schedule-multi-region` | Multi-region placement optimization |
| `POST` | `/api/schedule-multi-objective` | Multi-objective scheduling (Carbon, Cost, Delay) |

---

## 8. License & Academic Attribution
Developed as a final-year engineering project on Carbon-Aware Cloud Computing and Serverless Workload Scheduling.
