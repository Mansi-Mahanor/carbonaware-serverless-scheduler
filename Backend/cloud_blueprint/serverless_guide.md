# AWS Cloud Serverless Architecture Blueprint (Module 14)

> **Verification Status:** Blueprint only (`Implemented and locally verified with SAM YAML syntax parsing, Lambda handler contract tests, and mocked boto3 DynamoDB/Step Functions adapters`). **Not deployed to a live AWS account** and `sam validate` CLI was not executed locally because AWS SAM CLI is not installed in this environment.

---

## 1. Cloud Architecture Overview

```text
                 React Vite Frontend (S3 + CloudFront)
                                   │
                                   ▼
                       Amazon API Gateway (HTTP API)
         ┌─────────────┬───────────┼───────────┬─────────────┐
         ▼             ▼           ▼           ▼             ▼
    HealthFn     RegionsFn   ForecastFn   ScheduleFn     Jobs/AnalyticsFn
                                               │
                                    ┌──────────┴──────────┐
                                    ▼                     ▼
                                DynamoDB             AWS Step Functions
                        (CarbonAwareWorkloadJobs    (WaitForOptimalSlot)
                         & CarbonForecastCache)           │
                                                          ▼
                                               MarkRunning -> ExecuteWorkload
                                                    └─(Catch)─► MarkFailed
```

---

## 2. Persistence Abstraction & DynamoDB Schema

Application persistence in [`Backend/persistence.py`](../persistence.py) separates storage adapters cleanly:
- **Local Development / Tests:** `SQLiteJobRepository` and `SQLiteCarbonCacheRepository` (`Backend/data/scheduler.db`).
- **AWS Lambda Deployment:** `DynamoDBJobRepository` and `DynamoDBCarbonCacheRepository` selected automatically when `STORAGE_BACKEND=dynamodb` (set in `template.yaml` Globals). Zero local SQLite or `/var/task` writes occur in AWS mode; transient demonstration outputs write to `/tmp/carbon_scheduler_outputs/`.

### DynamoDB Tables & Access Patterns

1. **`CarbonAwareWorkloadJobs`**
   - **Partition Key:** `job_id` (`S`)
   - **GSI (`StatusIndex`):** `status` (`S`), Projection `ALL`
   - **Access Patterns:**
     - `GetItem` by `job_id` (`GET /api/jobs/{id}`, `MarkRunning`, `ExecuteWorkload`, `MarkFailed`)
     - `PutItem` for job creation and atomic updates
     - `Query` on `StatusIndex` by `status` or `Scan` for analytics aggregation
2. **`CarbonForecastCache`**
   - **Partition Key:** `region` (`S`)
   - **Sort Key:** `timestamp` (`S`, ISO-8601 UTC)
   - **TTL:** `ttl` (`N`, 7-day retention)
   - **Access Pattern:** Batch-written every 5 minutes by `CarbonSyncFunction` (`EventBridge`) and queried by `region` + `timestamp` range.

---

## 3. Step Functions Workflow & Lambda Contracts

`WorkloadExecutionStateMachine` executes:
1. **`WaitForOptimalSlot` (`Wait`)**: Waits until `$.selectedTimeUtc` (`TimestampPath`).
2. **`MarkRunning` (`Task`)**: Invokes `MarkRunningFunction` with `{"job_id": "..."}` (2 retries, Catch -> `MarkFailed`).
3. **`ExecuteWorkload` (`Task`)**: Invokes `ExecuteWorkloadFunction` with `{"job_id": "..."}` (60s timeout, 1 retry, Catch -> `MarkFailed`).
4. **`MarkCompleted` (`Pass`)**: Completes state machine cleanly.
5. **`MarkFailed` (`Task`) -> `WorkflowFailed` (`Fail`)**: Records `Failed` status and error payload in DynamoDB.

---

## 4. Environment Variables

| Variable | Required In | Description |
|---|---|---|
| `STORAGE_BACKEND` | AWS Lambda | `dynamodb` in SAM template (`sqlite` locally) |
| `JOBS_TABLE` | AWS Lambda | DynamoDB Jobs table name (`!Ref JobsDynamoDBTable`) |
| `CARBON_CACHE_TABLE` | AWS Lambda | DynamoDB Forecast cache table name |
| `STATE_MACHINE_ARN` | `ScheduleWorkloadFunction` | Step Functions ARN for async delayed execution |
| `WATTTIME_USERNAME` | Forecast/Schedule/Sync | WattTime API v3 username (`NoEcho` SAM parameter) |
| `WATTTIME_PASSWORD` | Forecast/Schedule/Sync | WattTime API v3 password (`NoEcho` SAM parameter) |
| `SYNC_REGIONS` | `CarbonSyncFunction` | Comma-separated WattTime regions to sync (default `CAISO_NORTH`) |
| `LOG_LEVEL` | All Lambdas | `DEBUG`, `INFO`, `WARNING`, or `ERROR` |

---

## 5. SAM Packaging & Deployment Prerequisites

- `template.yaml` uses `CodeUri: ../` (`Backend/`) paired with `Backend/.samignore` so all shared modules (`config.py`, `persistence.py`, `services/`, `workloads/`, `requirements.txt`) are packaged into each Lambda while excluding local SQLite DBs, uploads, tests, and experiment outputs.

### Prerequisites
- AWS Account with IAM permissions for CloudFormation, API Gateway, Lambda, DynamoDB, Step Functions, and EventBridge
- AWS CLI configured (`aws configure`)
- AWS SAM CLI installed (`sam --version`)
- Valid WattTime API v3 credentials

### Validation & Deployment Commands
```bash
cd Backend/cloud_blueprint

# 1. Validate SAM template
sam validate -t template.yaml

# 2. Build deployment package
sam build -t template.yaml

# 3. Deploy with parameter overrides (never commit credentials)
sam deploy --guided \
  --stack-name carbon-aware-scheduler \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides WattTimeUsername=<USER> WattTimePassword=<PASS>
```
