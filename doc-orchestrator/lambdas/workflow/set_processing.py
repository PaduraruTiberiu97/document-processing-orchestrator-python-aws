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


# Marks a job as PROCESSING at workflow start.
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    job_id = event["jobId"]
    now = utc_now_iso()

    jobs_table.update_item(
        Key={"pk": f"JOB#{job_id}", "sk": "METADATA"},
        UpdateExpression=(
            "SET #status = :status, updatedAt = :updatedAt, "
            "gsi1pk = :gsi1pk, gsi1sk = :gsi1sk"
        ),
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":status": "PROCESSING",
            ":updatedAt": now,
            ":gsi1pk": "STATUS#PROCESSING",
            ":gsi1sk": f"{now}#{job_id}",
        },
        ConditionExpression="attribute_exists(pk) AND attribute_exists(sk)",
    )

    event['processingStartAt'] = now
    return event