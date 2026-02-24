from __future__ import annotations
import re
from datetime import datetime, timezone
import boto3
from typing import Any
from decimal import Decimal, InvalidOperation

s3_client = boto3.client("s3")
textract_client = boto3.client("textract")


# Returns UTC timestamp for extraction metadata.
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

# Parses money-like text (EU/US formats) into float.
def parse_money(raw_value: str | None) -> float | None:
    if not raw_value:
        return None

    normalized = re.sub(r"[^\d,.\-]", "", raw_value.strip())
    if not normalized:
        return None

    if "," in normalized and "." in normalized:
        if normalized.rfind(",") > normalized.rfind("."):
            normalized = normalized.replace(".", "").replace(",", ".")
        else:
            normalized = normalized.replace(",", "")
    elif "," in normalized and "." not in normalized:
        normalized = normalized.replace(",", ".")

    try:
        return float(Decimal(normalized))
    except (InvalidOperation, ValueError):
        return None

# Extracts a map from Textract SummaryFields.
def summary_field_map(expense_document: dict[str, Any]) -> dict[str, str]:
    output: dict[str, str] = {}

    for field in expense_document.get("SummaryFields", []):
        field_type = field.get("Type", {}).get("Text")
        field_value = field.get("ValueDetection", {}).get("Text")
        if field_type and field_value:
            output[str(field_type)] = str(field_value)

    return output

# Builds normalized extraction payload.
def build_extraction(
    job_id: str,
    bucket: str,
    object_key: str,
    expense_document: dict[str, Any],
) -> dict[str, Any]:
    summary = summary_field_map(expense_document)

    return {
        "jobId": job_id,
        "documentType": "INVOICE",
        "supplierName": summary.get("VENDOR_NAME"),
        "invoiceNumber": summary.get("INVOICE_RECEIPT_ID") or summary.get("RECEIPT_NUMBER"),
        "invoiceDate": summary.get("INVOICE_RECEIPT_DATE"),
        "currency": summary.get("CURRENCY"),
        "totalAmount": parse_money(summary.get("TOTAL")),
        "subtotalAmount": parse_money(summary.get("SUBTOTAL")),
        "taxAmount": parse_money(summary.get("TAX")),
        "sourceBucket": bucket,
        "sourceKey": object_key,
        "rawSummary": summary,
    }

# Runs OCR extraction using Textract and enriches workflow event.
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    job_id = event["jobId"]
    bucket = event["bucket"]
    object_key = event["key"]

    if "force-fail" in object_key:
        raise RuntimeError("Forced extraction failure for catch-path testing.")

    object_response = s3_client.get_object(Bucket=bucket, Key=object_key)
    document_bytes = object_response["Body"].read()

    textract_response = textract_client.analyze_expense(Document={"Bytes": document_bytes})
    expense_documents = textract_response.get("ExpenseDocuments", [])
    if not expense_documents:
        raise RuntimeError("Textract returned no ExpenseDocuments.")

    event["extraction"] = build_extraction(
        job_id=job_id,
        bucket=bucket,
        object_key=object_key,
        expense_document=expense_documents[0],
    )
    event["extractedAt"] = utc_now_iso()
    event["textractModelVersion"] = textract_response.get("AnalyzeExpenseModelVersion")
    return event