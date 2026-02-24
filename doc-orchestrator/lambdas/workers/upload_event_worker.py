from __future__ import annotations

import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import unquote_plus

import boto3

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

dynamo_db = boto3.resource("dynamodb")
step_functions = boto3.client("stepfunctions")

jobs_table = dynamo_db.Table(os.environ["TABLE_NAME"])
state_machine_arn = os.environ["STATE_MACHINE_ARN"]


# Returns UTC timestamp in ISO format.
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

# Extracts and validates a UUID job ID from S3 object keys such as uploads/<jobId>/file.pdf.
def extract_job_id_from_key(object_key: str) -> str:
    match = re.match(r"^uploads/([^/]+)/.+$", object_key)
    if not match:
        raise ValueError(f"Unexpected S3 key format: {object_key}")

    job_id = match.group(1)
    uuid.UUID(job_id)
    return job_id


# Applies the UPLOADED transition in DynamoDB for a single job metadata record.
def mark_uploaded(job_id: str, bucket: str, object_key: str) -> None:
    now = utc_now_iso()

    jobs_table.update_item(
        Key={"pk": f"JOB#{job_id}", "sk": "METADATA"},
        UpdateExpression=(
            "SET #status = :status, "
            "updatedAt = :updatedAt, "
            "gsi1pk = :gsi1pk, "
            "gsi1sk = :gsi1sk, "
            "sourceBucket = :sourceBucket, "
            "sourceKey = :sourceKey"
        ),
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":status": "UPLOADED",
            ":updatedAt": now,
            ":gsi1pk": "STATUS#UPLOADED",
            ":gsi1sk": f"{now}#{job_id}",
            ":sourceBucket": bucket,
            ":sourceKey": object_key,
        },
        ConditionExpression="attribute_exists(pk) AND attribute_exists(sk)",
    )

    write_event(
        job_id=job_id,
        event_type="UPLOADED",
        event_at=now,
        details={"bucket": bucket, "key": object_key},
    )

# Starts Step Functions for one uploaded job.
def start_processing_workflow(job_id: str, bucket: str, object_key: str) -> None:
    step_functions.start_execution(
        stateMachineArn=state_machine_arn,
        name=f"job-{job_id[:8]}-{uuid.uuid4().hex[:12]}",
        input=json.dumps(
            {
                "jobId": job_id,
                "bucket": bucket,
                "key": object_key,
                "uploadedAt": utc_now_iso(),
            }
        ),
    )

# Writes immutable timeline event row for one job.
def write_event(job_id: str, event_type: str, event_at: str, details: dict[str, Any]) -> None:
    jobs_table.put_item(
        Item={
            "pk": f"JOB#{job_id}",
            "sk": f"EVENT#{event_at}#{event_type}",
            "entityType": "EVENT",
            "jobId": job_id,
            "eventType": event_type,
            "eventAt": event_at,
            "details": details,
        },
        ConditionExpression="attribute_not_exists(pk) AND attribute_not_exists(sk)",
    )


# Processes SQS records and returns partial failures for retry.
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    batch_failures: list[dict[str, str]] = []

    for sqs_record in event.get("Records", []):
        message_id = sqs_record.get("messageId", "unknown-message-id")
        try:
            body = json.loads(sqs_record["body"])
            s3_records = body.get("Records", [])
            if not s3_records:
                raise ValueError("SQS message body does not contain S3 Records.")

            for s3_record in s3_records:
                bucket = s3_record["s3"]["bucket"]["name"]
                object_key = unquote_plus(s3_record["s3"]["object"]["key"])
                job_id = extract_job_id_from_key(object_key)

                mark_uploaded(job_id=job_id, bucket=bucket, object_key=object_key)
                start_processing_workflow(job_id=job_id, bucket=bucket, object_key=object_key)

                logger.info("Started processing workflow", extra={"jobId": job_id, "key": object_key})
        except Exception:
            logger.exception("Failed to process SQS upload event", extra={"messageId": message_id})
            batch_failures.append({"itemIdentifier": message_id})

    return {"batchItemFailures": batch_failures}