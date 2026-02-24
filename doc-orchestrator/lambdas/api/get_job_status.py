from __future__ import annotations

import os
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

from response import json_response


dynamodb = boto3.resource("dynamodb")
jobs_table = dynamodb.Table(os.environ["TABLE_NAME"])

# Returns timeline events for one job ordered by event time.
def load_job_timeline(job_id: str, limit: int = 100) -> list[dict[str, Any]]:
    result = jobs_table.query(
        KeyConditionExpression=Key("pk").eq(f"JOB#{job_id}") & Key("sk").begins_with("EVENT#"),
        ScanIndexForward=True,
        Limit=limit,
    )

    timeline: list[dict[str, Any]] = []
    for event_item in result.get("Items", []):
        timeline.append(
            {
                "type": event_item.get("eventType"),
                "at": event_item.get("eventAt"),
                "details": event_item.get("details", {}),
            }
        )
    return timeline


# Handles API Gateway GET /jobs/{jobId}.
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    path_params = event.get("pathParameters") or {}
    job_id = path_params.get("jobId")

    if not job_id:
        return json_response(400, {"message": "Path parameter jobId is required."})

    result = jobs_table.get_item(Key={"pk": f"JOB#{job_id}", "sk": "METADATA"})
    item = result.get("Item")
    if item is None:
        return json_response(404, {"message": "Job not found."})

    payload: dict[str, Any] = {
        "jobId": item["jobId"],
        "status": item["status"],
        "createdAt": item["createdAt"],
        "updatedAt": item["updatedAt"],
        "source": {
            "bucket": item.get("sourceBucket"),
            "key": item.get("sourceKey"),
            "contentType": item.get("contentType"),
        },
        "timeline": load_job_timeline(job_id),
    }

    if "processingStartAt" in item:
        payload["processingStartAt"] = item["processingStartAt"]
    if "completedAt" in item:
        payload["completedAt"] = item["completedAt"]
    if "failedAt" in item:
        payload["failedAt"] = item["failedAt"]
    if "extraction" in item:
        payload["extraction"] = item["extraction"]

    if "failureError" in item or "failureCause" in item:
        payload["failure"] = {
            "error": item.get("failureError"),
            "cause": item.get("failureCause"),
        }

    return json_response(200, payload)