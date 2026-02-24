from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import boto3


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


# Reads OCR lines with DetectDocumentText for locale-specific fallback parsing.
def detect_text_lines(document_bytes: bytes) -> list[str]:
    response = textract_client.detect_document_text(Document={"Bytes": document_bytes})
    lines: list[str] = []
    for block in response.get("Blocks", []):
        if block.get("BlockType") == "LINE" and block.get("Text"):
            lines.append(str(block["Text"]))
    return lines


# Resolves invoice number using summary fields first, then Romanian/English OCR-label fallback.
def resolve_invoice_number(summary: dict[str, str], text_lines: list[str]) -> str | None:
    summary_invoice_number = summary.get("INVOICE_RECEIPT_ID") or summary.get("RECEIPT_NUMBER")
    if summary_invoice_number:
        return summary_invoice_number

    patterns = [
        r"(?i)\bserie\s*factura\b[:\s#-]*([A-Z0-9][A-Z0-9\-/.]{2,})",
        r"(?i)\b(?:nr|numar|număr)\s*(?:factura)?\b[:\s#-]*([A-Z0-9][A-Z0-9\-/.]{2,})",
        r"(?i)\bfactura\b(?:\s*(?:nr|numar|număr|serie))?\b[:\s#-]*([A-Z0-9][A-Z0-9\-/.]{2,})",
    ]

    for index, line in enumerate(text_lines):
        normalized_line = " ".join(line.strip().split())

        for pattern in patterns:
            match = re.search(pattern, normalized_line)
            if match:
                candidate = match.group(1).strip(" .,:;")
                if candidate:
                    return candidate

        if re.search(r"(?i)\bserie\s*factura\b", normalized_line) and index + 1 < len(text_lines):
            next_line = " ".join(text_lines[index + 1].strip().split())
            next_match = re.search(r"([A-Z0-9][A-Z0-9\-/.]{2,})", next_line)
            if next_match:
                return next_match.group(1).strip(" .,:;")

    return None


# Resolves ISO-like currency from summary first, then inferred from totals/OCR lines.
def resolve_currency(summary: dict[str, str], text_lines: list[str]) -> str | None:
    summary_currency = summary.get("CURRENCY")
    if summary_currency:
        normalized_currency = summary_currency.strip().upper()
        if "LEI" in normalized_currency or "LEU" in normalized_currency:
            return "RON"
        if "EURO" in normalized_currency:
            return "EUR"
        return normalized_currency

    searchable_text = " ".join(text_lines + [summary.get("TOTAL", ""), summary.get("SUBTOTAL", "")]).upper()
    if " LEI" in searchable_text or " LEU" in searchable_text or " RON" in searchable_text:
        return "RON"
    if " EUR" in searchable_text or " EURO" in searchable_text:
        return "EUR"
    if " USD" in searchable_text:
        return "USD"
    if " GBP" in searchable_text:
        return "GBP"
    return None


# Builds normalized extraction payload.
def build_extraction(
    job_id: str,
    bucket: str,
    object_key: str,
    expense_document: dict[str, Any],
    text_lines: list[str],
) -> dict[str, Any]:
    summary = summary_field_map(expense_document)

    return {
        "jobId": job_id,
        "documentType": "INVOICE",
        "supplierName": summary.get("VENDOR_NAME"),
        "invoiceNumber": resolve_invoice_number(summary, text_lines),
        "invoiceDate": summary.get("INVOICE_RECEIPT_DATE"),
        "currency": resolve_currency(summary, text_lines),
        "totalAmount": parse_money(summary.get("TOTAL")),
        "subtotalAmount": parse_money(summary.get("SUBTOTAL")),
        "taxAmount": parse_money(summary.get("TAX")),
        "sourceBucket": bucket,
        "sourceKey": object_key,
        "rawSummary": summary,
        "extractorVersion": "v2-ro-fallback",
    }


# Runs OCR extraction using Textract and enriches workflow event.
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    job_id = event["jobId"]
    bucket = event["bucket"]
    object_key = event["key"]

    if "force-fail" in object_key:
        raise RuntimeError("Forced extraction failure for catch-path testing.")

    if "force-invalid" in object_key:
        event["extraction"] = {
            "documentType": "INVOICE",
            "sourceBucket": bucket,
            "sourceKey": object_key,
            "extractorVersion": "v2-ro-fallback",
        }
        event["extractedAt"] = utc_now_iso()
        return event

    object_response = s3_client.get_object(Bucket=bucket, Key=object_key)
    document_bytes = object_response["Body"].read()
    text_lines = detect_text_lines(document_bytes)

    textract_response = textract_client.analyze_expense(Document={"Bytes": document_bytes})
    expense_documents = textract_response.get("ExpenseDocuments", [])
    if not expense_documents:
        raise RuntimeError("Textract returned no ExpenseDocuments.")

    event["extraction"] = build_extraction(
        job_id=job_id,
        bucket=bucket,
        object_key=object_key,
        expense_document=expense_documents[0],
        text_lines=text_lines,
    )
    event["extractedAt"] = utc_now_iso()
    event["textractModelVersion"] = textract_response.get("AnalyzeExpenseModelVersion")
    return event
