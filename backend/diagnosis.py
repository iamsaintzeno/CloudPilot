"""Deterministic development diagnosis and validation of structured adapter output."""

import json
from collections.abc import Sequence

from pydantic import TypeAdapter

from .schemas import Diagnosis, DiagnosisSource, EvidenceItem, EvidenceKind, EvidenceSnapshot, ServiceId


_MAX_RESPONSE_BYTES = 4096
_EVIDENCE_ADAPTER = TypeAdapter(EvidenceSnapshot)
_FAILED_API_PROBES = {"connection refused", "probe reported connection_error"}
_EXITED_RUNTIME = {"container exited", "exited"}
_HEALTHY_DEPENDENCY = {"healthy", "dependency healthy", "probe reported healthy"}


def fallback_diagnosis(
    summary: str = "Diagnosis output was invalid. Review the collected evidence.",
) -> Diagnosis:
    return Diagnosis(
        suspected_cause="Unknown",
        evidence_ids=[],
        certainty="unknown",
        recommended_action="none",
        source="fallback",
        summary=summary,
    )


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def validate_diagnosis(
    raw: str | bytes, evidence: Sequence[EvidenceItem], *, source: DiagnosisSource
) -> Diagnosis:
    """Validate a JSON response and assign its source from trusted adapter metadata."""
    try:
        if not isinstance(raw, (str, bytes)) or len(raw) > _MAX_RESPONSE_BYTES:
            return fallback_diagnosis()
        encoded = raw.encode("utf-8") if isinstance(raw, str) else raw
        if len(encoded) > _MAX_RESPONSE_BYTES:
            return fallback_diagnosis()
        payload = json.loads(encoded.decode("utf-8"), object_pairs_hook=_unique_json_object)
        if not isinstance(payload, dict) or "source" in payload:
            return fallback_diagnosis()
        diagnosis = Diagnosis.model_validate({**payload, "source": source}, strict=True)
        for text in (diagnosis.suspected_cause, diagnosis.summary, *diagnosis.evidence_ids):
            text.encode("utf-8")
    except (ValueError, RecursionError):
        return fallback_diagnosis()

    known_ids = {item.id for item in evidence}
    cited_ids = set(diagnosis.evidence_ids)
    if len(cited_ids) != len(diagnosis.evidence_ids) or not cited_ids.issubset(known_ids):
        return fallback_diagnosis()
    if diagnosis.certainty == "supported" and not cited_ids:
        return fallback_diagnosis()
    if diagnosis.recommended_action != "none" and diagnosis.certainty != "supported":
        return fallback_diagnosis()
    if diagnosis.source == "fallback" and diagnosis.certainty != "unknown":
        return fallback_diagnosis()
    return diagnosis


def _latest_items(
    evidence: Sequence[EvidenceItem], service_id: ServiceId, kind: EvidenceKind
) -> list[EvidenceItem]:
    items = [item for item in evidence if item.service_id == service_id and item.kind == kind]
    if not items:
        return []
    latest = max(item.observed_at for item in items)
    return [item for item in items if item.observed_at == latest]


def diagnose(evidence: Sequence[EvidenceItem]) -> Diagnosis:
    """Run the local fixture-based stub on a bounded evidence snapshot."""
    try:
        snapshot = _EVIDENCE_ADAPTER.validate_python(evidence)
    except ValueError:
        return fallback_diagnosis("The evidence snapshot was invalid. Review the collected evidence.")

    probes = _latest_items(snapshot, "demo-api", "probe")
    runtime = _latest_items(snapshot, "demo-api", "runtime")
    dependency = [item for item in snapshot if item.kind == "dependency"]
    dependency.extend(_latest_items(snapshot, "demo-dependency", "probe"))

    # Recognize only the documented synthetic crash signals. Log text is never a signal.
    if (
        probes
        and all(item.message.strip().casefold() in _FAILED_API_PROBES for item in probes)
        and runtime
        and all(item.message.strip().casefold() in _EXITED_RUNTIME for item in runtime)
        and all(item.message.strip().casefold() in _HEALTHY_DEPENDENCY for item in dependency)
    ):
        payload = {
            "suspected_cause": "Demo API process stopped",
            "evidence_ids": [probes[0].id, runtime[0].id],
            "certainty": "supported",
            "recommended_action": "restart_demo_api",
            "summary": "Stub: the demo API probe failed and its container was observed exited.",
        }
    else:
        payload = {
            "suspected_cause": "Unknown",
            "evidence_ids": [],
            "certainty": "unknown",
            "recommended_action": "none",
            "summary": "Stub: the collected evidence does not match the synthetic crash fixture.",
        }
    return validate_diagnosis(json.dumps(payload), snapshot, source="stub")
