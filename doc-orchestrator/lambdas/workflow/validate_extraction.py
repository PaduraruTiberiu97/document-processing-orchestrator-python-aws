from __future__ import annotations

import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import boto3


dynamo_db = boto3.resource("dynamodb")
jobs_table = dynamo_db.Table(os.environ["TABLE_NAME"])


# Returns UTC timestamp in ISO format.
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

# Writes immutable validation event row.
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

# Validates extraction payload and returns issues.
def validate_payload(extraction: dict[str, Any]) -> dict[str, Any]:
    issues: list[str] = []

    required_fields = ["supplierName", "invoiceNumber", "currency", "totalAmount"]
    for field_name in required_fields:
        if extraction.get(field_name) in (None, "", []):
            issues.append(f"Missing required field: {field_name}")

    total_amount = extraction.get("totalAmount")
    if isinstance(total_amount, (int, float, Decimal)) and total_amount <= 0:
        issues.append("totalAmount must be > 0")

    return {
        "isValid": len(issues) == 0,
        "issues": issues,
    }

# Validates extraction and blocks workflow completion when invalid.
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    job_id = event["jobId"]
    extraction = event.get("extraction", {})
    now = utc_now_iso()

    validation = validate_payload(extraction)

    jobs_table.update_item(
        Key={"pk": f"JOB#{job_id}", "sk": "METADATA"},
        UpdateExpression="SET updatedAt = :updatedAt, validation = :validation",
        ExpressionAttributeValues={
            ":updatedAt": now,
            ":validation": validation,
        },
        ConditionExpression="attribute_exists(pk) AND attribute_exists(sk)",
    )

    if not validation["isValid"]:
        write_event(
            job_id=job_id,
            event_type="VALIDATION_FAILED",
            event_at=now,
            details={"issues": validation["issues"]},
        )
        raise ValueError("Extraction validation failed: " + "; ".join(validation["issues"]))

    write_event(
        job_id=job_id,
        event_type="VALIDATED",
        event_at=now,
        details={"issues": []},
    )

    event["validation"] = validation
    event["validatedAt"] = now
    return event