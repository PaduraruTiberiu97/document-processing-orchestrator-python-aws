# Step 2: Ingestion API + Presigned Upload

## Goal

Create an API that:

1. Creates a job record in DynamoDB
2. Returns a presigned S3 URL for invoice upload
3. Allows querying job status

## Added resources

- API Gateway HTTP API
- Lambda: `create_job`
- Lambda: `get_job_status`

## Data model used now

DynamoDB item (`pk = JOB#{jobId}`, `sk = METADATA`):

- `status`: `PENDING_UPLOAD`
- `sourceBucket`
- `sourceKey`
- timestamps (`createdAt`, `updatedAt`)

## Test flow

1. `POST /jobs`
2. Upload invoice with returned `upload.url`
3. `GET /jobs/{jobId}`

Step 3 will connect upload completion to SQS-based processing workers.
