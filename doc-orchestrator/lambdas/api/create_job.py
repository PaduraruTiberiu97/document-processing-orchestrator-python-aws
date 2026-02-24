from __future__ import annotations

import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.exceptions import ClientError

from response import json_response

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

dynamodb = boto3.resource("dynamodb")
s3 = boto3.client("s3")

jobs_table = dynamodb.Table(os.environ["TABLE_NAME"])
bucket_name = os.environ["BUCKET_NAME"]
upload_url_ttl_seconds = int(os.environ.get("UPLOAD_URL_TTL_SECONDS", "900"))


# Returns the current UTC timestamp as ISO-8601 for persisted job metadata.
# Keeping timestamps UTC and sortable helps lifecycle tracking and debugging.
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# Normalizes user-provided filenames before using them in S3 object keys.
# This keeps keys predictable and strips unsupported or risky characters.
def sanitize_filename(filename: str) -> str:
    sanitized = re.sub(r"[^A-Za-z0-9._-]", "_", filename.strip())
    return sanitized[:120] or "invoice.pdf"

# Builds one immutable timeline event item for DynamoDB.
def build_event_item(
    job_id: str,
    event_type: str,
    event_at: str,
    details: dict[str, Any],
) -> dict[str, Any]:
    return {
        "pk": f"JOB#{job_id}",
        "sk": f"EVENT#{event_at}#{event_type}",
        "entityType": "EVENT",
        "jobId": job_id,
        "eventType": event_type,
        "eventAt": event_at,
        "details": details,
    }

# Writes CREATED event; failure is logged but does not fail API response.
def write_job_created_event(
    job_id: str,
    event_at: str,
    source_key: str,
    content_type: str,
) -> None:
    try:
        jobs_table.put_item(
            Item=build_event_item(
                job_id=job_id,
                event_type="CREATED",
                event_at=event_at,
                details={
                    "status": "PENDING_UPLOAD",
                    "sourceKey": source_key,
                    "contentType": content_type,
                },
            ),
            ConditionExpression="attribute_not_exists(pk) AND attribute_not_exists(sk)",
        )
    except ClientError:
        logger.exception("Could not write CREATED event", extra={"jobId": job_id})



# Handles API Gateway POST /jobs requests for the ingestion entrypoint.
# It validates request input, creates an initial DynamoDB job record, and
# returns a presigned S3 PUT URL so clients can upload directly to S3.
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    raw_body = event.get("body") or "{}"

    try:
        payload = json.loads(raw_body)
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object.")
    except (json.JSONDecodeError, ValueError):
        return json_response(
            400,
            {"message": "Invalid request body. Provide JSON object with optional filename/contentType."},
        )

    filename = sanitize_filename(str(payload.get("filename") or "invoice.pdf"))
    content_type = str(payload.get("contentType") or "application/pdf")
    if len(content_type) > 120:
        return json_response(400, {"message": "contentType is too long."})

    job_id = str(uuid.uuid4())
    now = utc_now_iso()
    source_key = f"uploads/{job_id}/{filename}"

    job_item = {
        "pk": f"JOB#{job_id}",
        "sk": "METADATA",
        "entityType": "JOB",
        "jobId": job_id,
        "status": "PENDING_UPLOAD",
        "createdAt": now,
        "updatedAt": now,
        "sourceBucket": bucket_name,
        "sourceKey": source_key,
        "contentType": content_type,
        "gsi1pk": "STATUS#PENDING_UPLOAD",
        "gsi1sk": f"{now}#{job_id}",
    }

    try:
        jobs_table.put_item(
            Item=job_item,
            ConditionExpression="attribute_not_exists(pk) AND attribute_not_exists(sk)",
        )
    except ClientError as exc:
        return json_response(
            500,
            {
                "message": "Could not create job.",
                "error": exc.response.get("Error", {}).get("Code", "Unknown"),
            },
        )

    write_job_created_event(
        job_id=job_id,
        event_at=now,
        source_key=source_key,
        content_type=content_type,
    )

    upload_url = s3.generate_presigned_url(
        "put_object",
        Params={"Bucket": bucket_name, "Key": source_key, "ContentType": content_type},
        ExpiresIn=upload_url_ttl_seconds,
    )

    return json_response(
        201,
        {
            "jobId": job_id,
            "status": "PENDING_UPLOAD",
            "upload": {
                "method": "PUT",
                "url": upload_url,
                "headers": {"Content-Type": content_type},
                "bucket": bucket_name,
                "key": source_key,
                "expiresInSeconds": upload_url_ttl_seconds,
            },
        },
    )