# AWS Cloud Serverless Implementation Blueprint (Module 14)

This blueprint documents the production-ready migration of the **Carbon-Aware Serverless Workload Scheduler** to Amazon Web Services (AWS) using native serverless primitives.

---

## 1. Cloud Architecture Overview

```text
                 React Vite Frontend (S3 + CloudFront)
                                   │
                                   ▼
                       Amazon API Gateway (HTTP API)
                                   │
                     ┌─────────────┴─────────────┐
                     ▼                           ▼
          ScheduleWorkload Lambda        Analytics Lambda
                     │                           │
          ┌──────────┼──────────┐                │
          ▼          ▼          ▼                ▼
      DynamoDB    WattTime    AWS Step       DynamoDB
     Jobs Table    API v3     Functions      Jobs Table
                                │
                    ┌───────────┴───────────┐
                    │ Wait until selected   │
                    │ optimal carbon slot   │
                    └───────────┬───────────┘
                                ▼
                     ExecuteWorkload Lambda
                                │
                                ▼
                       DynamoDB / S3 Output
```

---

## 2. Serverless Component Breakdown

| AWS Service | Role in Architecture |
|---|---|
| **API Gateway HTTP API** | Low-latency, cost-effective REST endpoint routing `/api/*` to Lambda functions with built-in CORS. |
| **AWS Lambda** | Stateless compute for scheduling logic, execution dispatches, WattTime sync, and analytics aggregation. |
| **Amazon DynamoDB** | Highly scalable NoSQL database for jobs (`CarbonAwareWorkloadJobs`) and carbon cache (`CarbonForecastCache`). |
| **AWS Step Functions** | Durable workflow execution using `Wait` state until the scheduled timestamp, eliminating polling servers. |
| **Amazon EventBridge** | 5-minute scheduled rule (`rate(5 minutes)`) triggering `CarbonSyncFunction` to keep the carbon cache updated. |
| **Amazon CloudWatch** | Centralized logging, alarms on execution failures, and carbon emissions dashboard widgets. |

---

## 3. Step Functions Workflow Definition

The execution workflow is modeled as an AWS Step Functions State Machine:

1. **WaitForOptimalSlot (`Wait`)**: Reads `$.selectedTimeUtc` and pauses execution until that exact timestamp.
2. **MarkRunning (`Task`)**: Invokes `ExecuteWorkloadFunction` with `action: START` to update job status to `Running`.
3. **ExecuteWorkload (`Task`)**: Executes the controlled Python workload (CSV processing, ML training, or file compression), recording execution metrics.
4. **MarkCompleted (`Pass`)**: Sets terminal state to `Completed` and publishes carbon savings metrics to CloudWatch.

---

## 4. Deployment Instructions (AWS SAM)

### Prerequisites
- AWS CLI configured with administrator credentials (`aws configure`)
- AWS SAM CLI installed (`sam --version`)
- Python 3.11+

### Step-by-Step Deployment
```bash
cd Backend/cloud_blueprint

# 1. Validate SAM template syntax
sam validate -t template.yaml

# 2. Build deployment package
sam build -t template.yaml

# 3. Deploy to your AWS account
sam deploy --guided \
  --stack-name carbon-aware-scheduler \
  --capabilities CAPABILITY_IAM
```

---

## 5. Cost & Carbon Efficiency Analysis

- **Lambda Execution**: Typical scheduling and workload executions run well within the AWS Free Tier (1,000,000 free requests/month, 3.2M seconds of compute).
- **DynamoDB**: On-Demand capacity mode (`PAY_PER_REQUEST`) incurs zero cost during idle periods.
- **Estimated Operating Cost**: $<\$0.50/\text{month}$ for typical demonstration workloads.
