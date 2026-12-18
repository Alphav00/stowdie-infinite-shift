"""Revenue record validation and review. No market claims without a source."""

from __future__ import annotations

from typing import Any

RECORD_STATUSES = ("planned", "invoiced", "received", "rejected")
REQUIRED_FIELDS = ("record_id", "source", "amount", "currency", "date", "status")


def validate_record(record: dict[str, Any]) -> list[str]:
    """Return a list of errors. Empty list means the record is well formed."""
    errors: list[str] = []
    if not isinstance(record, dict):
        return ["revenue: record must be an object"]
    for field in REQUIRED_FIELDS:
        if field not in record or record[field] in (None, ""):
            errors.append(f"revenue: missing {field}")
    record_id = record.get("record_id")
    if record_id is not None and not (isinstance(record_id, str) and record_id.strip()):
        errors.append("revenue: record_id must be a non-empty string")
    amount = record.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount < 0:
        errors.append("revenue: amount must be a number >= 0")
    status = record.get("status")
    if status is not None and status not in RECORD_STATUSES:
        errors.append(f"revenue: status must be one of {', '.join(RECORD_STATUSES)}")
    source = record.get("source")
    if source is not None and not (isinstance(source, str) and source.strip()):
        errors.append("revenue: source must be a non-empty reference; no unsourced claim")
    return errors


def review_record(record: dict[str, Any], reviewer: str, decision: str, note: str = "") -> dict[str, Any]:
    """Review one record. Reviewer must be named and must not be the builder."""
    errors = validate_record(record)
    if not isinstance(reviewer, str) or not reviewer.strip():
        errors.append("review: reviewer is required")
    if record.get("builder") and reviewer == record.get("builder"):
        errors.append("review: builder never audits own work")
    if decision not in ("accept", "reject"):
        errors.append("review: decision must be 'accept' or 'reject'")
    return {
        "record_id": record.get("record_id"),
        "decision": decision,
        "reviewer": reviewer,
        "note": note,
        "errors": errors,
        "status": "proposed",
        "accepted": not errors and decision == "accept",
    }
