from __future__ import annotations

import os
from typing import Any

import boto3

from response import json_response


dynamodb = boto3.resource("dynamodb")
jobs_table = dynamodb.Table(os.environ["TABLE_NAME"])


# Handles API Gateway GET /jobs/{jobId} requests.
# Looks up the job metadata row in DynamoDB and returns the current status snapshot.
def handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    path_params = event.get("pathParameters") or {}
    job_id = path_params.get("jobId")

    if not job_id:
        return json_response(400, {"message": "Path parameter jobId is required."})

    result = jobs_table.get_item(
        Key={
            "pk": f"JOB#{job_id}",
            "sk": "METADATA",
        }
    )
    item = result.get("Item")

    if item is None:
        return json_response(404, {"message": "Job not found."})

    return json_response(
        200,
        {
            "jobId": item["jobId"],
            "status": item["status"],
            "createdAt": item["createdAt"],
            "updatedAt": item["updatedAt"],
            "source": {
                "bucket": item["sourceBucket"],
                "key": item["sourceKey"],
                "contentType": item["contentType"],
            },
        },
    )
