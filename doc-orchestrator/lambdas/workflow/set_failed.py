from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

import boto3

dynamo_db = boto3.resource("dynamodb")
jobs_table = dynamo_db.Table(os.environ["TABLE_NAME"])


# Returns UTC timestamp in ISO format for failure metadata.
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# Reads failure details from Step Functions Catch input.
def parse_failure(event: dict[str, Any]) -> tuple[str, str]:
    error = event.get("error", {})
    if isinstance(error, dict):
        return str(error.get("Error", "UnknownError")), str(error.get("Cause", "UnknownCause"))
    return "UnknownError", str(error)


# Marks a job as FAILED and stores diagnostics.
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    job_id = event["jobId"]
    now = utc_now_iso()
    failure_error, failure_cause = parse_failure(event)

    jobs_table.update_item(
        Key={"pk": f"JOB#{job_id}", "sk": "METADATA"},
        UpdateExpression=(
            "SET #status = :status, updatedAt = :updatedAt, failedAt = :failedAt, "
            "gsi1pk = :gsi1pk, gsi1sk = :gsi1sk, failureError = :failureError, failureCause = :failureCause"
        ),
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":status": "FAILED",
            ":updatedAt": now,
            ":failedAt": now,
            ":gsi1pk": "STATUS#FAILED",
            ":gsi1sk": f"{now}#{job_id}",
            ":failureError": failure_error,
            ":failureCause": failure_cause[:2000],
        },
        ConditionExpression="attribute_exists(pk) AND attribute_exists(sk)",
    )

    jobs_table.put_item(
        Item={
            "pk": f"JOB#{job_id}",
            "sk": f"EVENT#{now}#FAILED",
            "entityType": "EVENT",
            "jobId": job_id,
            "eventType": "FAILED",
            "eventAt": now,
            "details": {
                "error": failure_error,
                "cause": failure_cause[:300],
            },
        },
        ConditionExpression="attribute_not_exists(pk) AND attribute_not_exists(sk)",
    )

    return {"jobId": job_id, "status": "FAILED", "failedAt": now}