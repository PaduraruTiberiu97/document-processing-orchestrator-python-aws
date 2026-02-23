from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import unquote_plus


# Returns UTC timestamp in ISO format.
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# Builds deterministic mock extraction output."
def build_mock_extraction(job_id: str, bucket: str, key: str) -> dict[str, Any]:
    return {
        "documentType": "INVOICE",
        "invoiceNumber": f"INV-{job_id[:8].upper()}",
        "supplierName": "ACME Supplies GmbH",
        "currency": "EUR",
        "totalAmount": 123.45,
        "sourceBucket": bucket,
        "sourceKey": key,
    }


# Simulates extraction. Use 'force-fail' in key to test the FAILED path.
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    job_id = event["jobId"]
    bucket = event["bucket"]
    key = unquote_plus(event["key"])

    if "force-fail" in key:
        raise RuntimeError("Forced extraction failure for catch-path testing.")

    event["key"] = key
    event["extraction"] = build_mock_extraction(job_id=job_id, bucket=bucket, key=key)
    event["extractedAt"] = utc_now_iso()
    return event
