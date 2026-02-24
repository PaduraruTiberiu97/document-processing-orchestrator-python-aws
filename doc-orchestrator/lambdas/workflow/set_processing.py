from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

import boto3

dynamoDB = boto3.resource("dynamodb")
jobs_table = dynamoDB.Table(os.environ["TABLE_NAME"])


# Returns UTC timestamp used for status transitions
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

# Writes immutable processing-start event row.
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


# Marks a job as PROCESSING at workflow start.
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    job_id = event["jobId"]
    now = utc_now_iso()

    jobs_table.update_item(
        Key={"pk": f"JOB#{job_id}", "sk": "METADATA"},
        UpdateExpression=(
            "SET #status = :status, updatedAt = :updatedAt, processingStartAt = :processingStartAt, "
            "gsi1pk = :gsi1pk, gsi1sk = :gsi1sk"
        ),
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":status": "PROCESSING",
            ":updatedAt": now,
            ":processingStartAt": now,
            ":gsi1pk": "STATUS#PROCESSING",
            ":gsi1sk": f"{now}#{job_id}",
        },
        ConditionExpression="attribute_exists(pk) AND attribute_exists(sk)",
    )

    write_event(
        job_id=job_id,
        event_type="PROCESSING_STARTED",
        event_at=now,
        details={"status": "PROCESSING"},
    )

    event['processingStartAt'] = now
    return event