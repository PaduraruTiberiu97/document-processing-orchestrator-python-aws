from __future__ import annotations

import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import boto3

dynamo_db = boto3.resource("dynamodb")
jobs_table = dynamo_db.Table(os.environ["TABLE_NAME"])

# Returns UTC timestamp in ISO format for completion metadata.
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

# Converts Python values to DynamoDB-safe values (float -> Decimal), recursively.
def to_dynamodb_value(value: Any) -> Any:
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, list):
        return [to_dynamodb_value(item) for item in value]
    if isinstance(value, dict):
        return {key: to_dynamodb_value(item) for key, item in value.items()}
    return value


# Marks a job as COMPLETED and stores extraction payload.
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    job_id = event["jobId"]
    now = utc_now_iso()
    extraction = to_dynamodb_value(event.get("extraction", {}))

    jobs_table.update_item(
        Key={"pk": f"JOB#{job_id}", "sk": "METADATA"},
        UpdateExpression=(
            "SET #status = :status, updatedAt = :updatedAt, completedAt = :completedAt, "
            "gsi1pk = :gsi1pk, gsi1sk = :gsi1sk, extraction = :extraction"
        ),
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":status": "COMPLETED",
            ":updatedAt": now,
            ":completedAt": now,
            ":gsi1pk": "STATUS#COMPLETED",
            ":gsi1sk": f"{now}#{job_id}",
            ":extraction": extraction,
        },
        ConditionExpression="attribute_exists(pk) AND attribute_exists(sk)",
    )

    jobs_table.put_item(
        Item={
            "pk": f"JOB#{job_id}",
            "sk": f"EVENT#{now}#COMPLETED",
            "entityType": "EVENT",
            "jobId": job_id,
            "eventType": "COMPLETED",
            "eventAt": now,
            "details": {
                "status": "COMPLETED",
                "hasExtraction": bool(extraction),
            },
        },
        ConditionExpression="attribute_not_exists(pk) AND attribute_not_exists(sk)",
    )

    event["status"] = "COMPLETED"
    event["completedAt"] = now
    return event