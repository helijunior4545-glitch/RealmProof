"""Encode completed Gno runs for an independently reproducible digest."""

import hashlib
import json

from .services import evaluate


def evidence_document(run):
    if run.execution_status != "local_gno" or run.status not in {"passed", "failed", "inconclusive"}:
        return None
    source = run.evidence.get("source") or {}
    if not source.get("source_sha256") or not source.get("harness_sha256"):
        return None

    report = {
        "schema": "realmproof.evidence.v1",
        "run_id": str(run.pk),
        "inputs": run.input_snapshot,
        "expected": run.expected_snapshot,
        "observed": run.observed,
        "verdict": run.status,
        "source": {
            "type": "local_gno",
            "source_sha256": source["source_sha256"],
            "harness_sha256": source["harness_sha256"],
        },
    }
    payload = json.dumps(
        report, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    return payload, hashlib.sha256(payload).hexdigest()


def public_summary(payload):
    """Select public fields from the exact bytes committed by the registry."""
    report = json.loads(payload)
    expected = report["expected"]
    observed = report["observed"]
    result = evaluate(expected, observed)
    compared = result.evidence.get("compared_fields", [])
    mismatches = result.evidence.get("mismatches", {})
    values = {
        "expected": expected,
        "observed": observed,
        "assertions": {
            key: ("missing" if key not in observed else "mismatch" if key in mismatches else "match")
            for key in compared
        },
    }
    return {
        "source": report["source"]["source_sha256"],
        "verdict": report["verdict"],
        "matched": len(compared) - len(mismatches),
        "total": len(compared),
        "values": json.dumps(values, indent=2),
    }
