"""Evidence obligations for consequential state changes.

Only the owning workflow resolves sources and checks their contents and permissions.
Requests from a client must never be passed through as evidence attestations.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
import json
from typing import Any, Mapping

from core.schemas import WorkTicket


class ClaimKind(str, Enum):
    RESPONSE = "response_prepared"
    DRAFT = "draft_recorded"
    EXECUTION = "business_execution"
    LEGAL_REVIEW = "legal_review_recorded"
    INVOICE_RECEIPT = "invoice_receipt_recorded"
    PUBLICATION = "rule_publication"
    SIMULATION = "simulation_completed"
    VERIFICATION = "evidence_reviewed"


# These obligations describe the asserted effect. Company-specific validators
# produce the references after applying the applicable business rule.
_REQUIRED = {
    ClaimKind.RESPONSE: ("response",),
    ClaimKind.DRAFT: ("source", "validation"),
    ClaimKind.EXECUTION: ("authorization", "receipt"),
    ClaimKind.LEGAL_REVIEW: ("authorization", "receipt"),
    ClaimKind.INVOICE_RECEIPT: ("authorization", "receipt"),
    ClaimKind.PUBLICATION: ("source", "review", "artifact"),
    ClaimKind.SIMULATION: ("scenario",),
    ClaimKind.VERIFICATION: ("source", "review"),
}


def digest_ref(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                     separators=(",", ":")).encode()
    return "sha256:" + sha256(raw).hexdigest()


@dataclass(frozen=True)
class ClaimDecision:
    kind: ClaimKind
    subject_id: str
    version: str
    evidence: tuple[tuple[str, str], ...]
    missing: tuple[str, ...]

    @property
    def accepted(self) -> bool:
        return not self.missing

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value, "subject_id": self.subject_id,
            "version": self.version, "evidence": dict(self.evidence),
            "accepted": self.accepted, "missing": list(self.missing),
            "next_action": "NONE" if self.accepted else "REQUEST_EVIDENCE",
        }


def decide_claim(kind: str, *, subject_id: str, version: str | int,
                 evidence: Mapping[str, str]) -> ClaimDecision:
    kind_enum = ClaimKind(kind)
    if not isinstance(subject_id, str) or not subject_id.strip():
        raise ValueError("Claim requires a subject")
    if isinstance(version, bool) or not isinstance(version, (str, int)) or not str(version).strip():
        raise ValueError("Claim requires a version")
    if not isinstance(evidence, Mapping):
        raise ValueError("Evidence must contain references from the owning workflow")
    refs = []
    missing = []
    for name in _REQUIRED[kind_enum]:
        ref = evidence.get(name)
        if isinstance(ref, str) and ref.strip():
            refs.append((name, ref.strip()))
        else:
            missing.append(name)
    return ClaimDecision(kind_enum, subject_id, str(version), tuple(refs), tuple(missing))


def card_receipt_claim(ticket: WorkTicket, receipt: Mapping[str, str]) -> ClaimDecision:
    """A form can attest only to the outcome its contract actually collects."""
    if not isinstance(receipt, dict) or receipt.get("ticket_id") != ticket.ticket_id:
        raise ValueError("Card receipt belongs to a different ticket")
    if not all(isinstance(receipt.get(k), str) and receipt[k] for k in (
        "card_id", "contract_id", "authorization_ref", "output_ref",
    )):
        raise ValueError("Card receipt is incomplete")
    if receipt.get("card_kind") == "LEGAL_REVIEW" and receipt.get("status") == "APPROVED":
        kind = ClaimKind.LEGAL_REVIEW
    elif (receipt.get("card_kind") == "FINANCE_INVOICE" and receipt.get("status") == "COMPLETED"
          and receipt.get("relay_verdict") == "PASS"):
        kind = ClaimKind.INVOICE_RECEIPT
    else:
        raise ValueError("Card contract cannot certify this outcome")
    return decide_claim(kind, subject_id=ticket.ticket_id, version=1,
                        evidence={"authorization": receipt["authorization_ref"], "receipt": digest_ref(receipt)})


def require_ticket_claim(ticket: WorkTicket) -> None:
    """Reject unscoped or inconsistent new terminal writes; restore reads stay compatible."""
    if ticket.status != "COMPLETED":
        return
    stored = ticket.sanitized_payload.get("claim_decision")
    if not isinstance(stored, dict) or stored.get("subject_id") != ticket.ticket_id:
        raise ValueError("Completed ticket requires an evidence decision bound to this ticket")
    decision = decide_claim(stored.get("kind"), subject_id=ticket.ticket_id,
                            version=stored.get("version"), evidence=stored.get("evidence", {}))
    if (not decision.accepted or decision.version != "1" or decision.kind == ClaimKind.PUBLICATION
            or stored != decision.as_dict()):
        raise ValueError("Ticket evidence decision is incomplete or inconsistent")
    payload = ticket.sanitized_payload
    # The chat execution request has no typed external action or bound actuator.
    # Neither a generic reference nor a validated internal form proves that effect.
    if payload.get("requested_effect") == ClaimKind.EXECUTION.value:
        raise ValueError("This execution request has no bound executor for its external effect")
    if decision.kind in (ClaimKind.LEGAL_REVIEW, ClaimKind.INVOICE_RECEIPT):
        if (payload.get("completion_scope") != decision.kind.value
                or card_receipt_claim(ticket, payload.get("card_receipt")).as_dict() != stored):
            raise ValueError("Claim must match the recorded card outcome")
    if (decision.kind == ClaimKind.SIMULATION) != (payload.get("simulation") is True):
        raise ValueError("Simulation and production claims cannot be interchanged")
    if decision.kind == ClaimKind.SIMULATION and stored["evidence"]["scenario"] != payload.get("request_fingerprint"):
        raise ValueError("Simulation evidence must match the scenario that was run")
    if decision.kind == ClaimKind.DRAFT:
        draft = payload.get("order_draft")
        source = payload.get("clean_text")
        if (not isinstance(draft, dict) or draft.get("source_ticket_id") != ticket.ticket_id
                or not isinstance(source, str) or not source.strip()
                or stored["evidence"] != {"source": digest_ref(source), "validation": digest_ref(draft)}):
            raise ValueError("Draft evidence does not match the recorded source and artifact")
    if decision.kind == ClaimKind.RESPONSE and payload.get("completion_scope") != ClaimKind.RESPONSE.value:
        raise ValueError("A prepared response can only close a response task")
    if payload.get("workflow_kind") == "CROSS_DEPT" and decision.kind not in (ClaimKind.EXECUTION, ClaimKind.SIMULATION):
        raise ValueError("Business work requires evidence for its execution")
    if ticket.high_voltage_category != "NONE" and decision.kind != ClaimKind.SIMULATION:
        scoped_kind = ClaimKind.LEGAL_REVIEW if ticket.high_voltage_category == "LEGAL_COMMITMENT" else ClaimKind.INVOICE_RECEIPT
        if decision.kind != scoped_kind:
            raise ValueError("Approval workflow cannot certify a broader business effect")
    if ("evidence_followup" in payload) != (decision.kind == ClaimKind.VERIFICATION):
        raise ValueError("Evidence review belongs to its own follow-up ticket")
