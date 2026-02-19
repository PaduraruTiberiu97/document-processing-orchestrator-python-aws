# Document Processing Orchestrator (Python + AWS CDK)

A production-style learning project for Python + AWS focused on invoice processing.

## Current status

- Step 1 complete: foundational infra
- Step 2 complete: ingestion API with presigned S3 upload URL

## Infrastructure in place

- Encrypted S3 bucket for raw invoice files
- Encrypted DynamoDB table for job state tracking
- Encrypted SQS queue + DLQ for async processing
- KMS key for encryption at rest
- API Gateway HTTP API for ingestion
- Lambda functions:
  - `POST /jobs` create a job and return a presigned upload URL
  - `GET /jobs/{jobId}` retrieve current job status

## Prerequisites

- Python 3.11+ (3.12 recommended for Lambda runtime)
- Node.js 18+
- AWS CLI profile configured
- AWS CDK CLI (`npm install -g aws-cdk`)

## Setup

```bash
cd doc-orchestrator
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt -r requirements-dev.txt
```

## Deploy

```bash
export AWS_PROFILE=doc-orchestrator-dev
export AWS_REGION=eu-central-1
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

cdk bootstrap aws://${ACCOUNT_ID}/${AWS_REGION}
cdk synth
cdk deploy --context stage=dev
```

## Quick API test

After deployment, copy `IngestionApiBaseUrl` from CloudFormation Outputs.

```bash
API_BASE_URL="https://<api-id>.execute-api.eu-central-1.amazonaws.com"

CREATE_RESPONSE=$(curl -sS -X POST "${API_BASE_URL}/jobs" \
  -H "Content-Type: application/json" \
  -d '{"filename":"invoice-001.pdf","contentType":"application/pdf"}')

echo "$CREATE_RESPONSE"
```

Use the returned `upload.url` to upload a file:

```bash
UPLOAD_URL="<paste upload.url>"

curl -sS -X PUT "$UPLOAD_URL" \
  -H "Content-Type: application/pdf" \
  --data-binary @/path/to/invoice.pdf
```

Query job status:

```bash
JOB_ID="<paste jobId>"

curl -sS "${API_BASE_URL}/jobs/${JOB_ID}"
```

## Destroy (dev only)

```bash
cdk destroy --context stage=dev
```
