"""Run a bounded, zero-model lookup with the initiating slot's read permissions."""
import asyncio
from hashlib import sha256

from core.claim_gate import digest_ref


def allowed_source_kinds(gap_code):
    if gap_code in {"ORDER_PROVENANCE", "ORDER_EVIDENCE"}:
        return ("VERIFIED_ORDER_TICKET",)
    return ("DATA_BALL", "VERIFIED_ORDER_TICKET")


def independent_documents(records, initiator_id, excluded):
    """Drop both the initiating sources and reimports of the same evidence."""
    candidates = []
    blocked_content = set()
    blocked_documents = set()
    for record in records:
        if record.event_kind == "WORKSPACE_EPOCH_STARTED":
            break
        if record.event_kind != "ENTERPRISE_DOCUMENT_INGESTED":
            continue
        attestation = record.payload.get("evidence_data_source")
        actor = record.payload.get("actor_user_id")
        if not isinstance(attestation, dict) or not actor:
            continue
        ball_id = attestation.get("ball_id")
        content_hash = attestation.get("content_sha256")
        document_hash = attestation.get("document_hash")
        if not all(isinstance(value, str) and value for value in (ball_id, content_hash, document_hash)):
            continue
        hashes = {record.record_hash, content_hash, document_hash.removeprefix("sha256:")}
        refs = {ball_id, *hashes, *("sha256:" + value for value in hashes)}
        if actor == initiator_id or (excluded and any(digest_ref(ref) in excluded for ref in refs)):
            blocked_content.add(content_hash)
            blocked_documents.add(document_hash)
        else:
            candidates.append((record, attestation))
    return (
        (record, att) for record, att in candidates
        if att["content_sha256"] not in blocked_content and att["document_hash"] not in blocked_documents
    )


async def check_workspace_evidence(hot_store, containers, vault, parent, *,
                                   gap_code, subject_ref, parent_revision,
                                   excluded_source_refs=(), excluded_source_hashes=()):
    # Finding a source does not establish agreement on its contents.
    result = {
        "run_id": "VERIFY_" + digest_ref([parent.ticket_id, parent_revision, gap_code, subject_ref])[7:31],
        "worker": "workspace_evidence_lookup", "parent_ticket_id": parent.ticket_id,
        "parent_revision": parent_revision, "gap_code": gap_code, "subject_ref": subject_ref,
        "scanned_records": 0, "source_refs": [], "outcome": "NEEDS_SUBJECT",
        "business_effects_applied": False,
    }
    if not subject_ref:
        return result
    if "DATA_BALL" not in allowed_source_kinds(gap_code):
        result["outcome"] = "REQUIRES_AUTHORIZED_ORDER_LOOKUP"
        return result
    allowed = set(containers.get_effective_ball_ids(parent.slot_id))
    if not allowed:
        result["outcome"] = "NO_ACCESSIBLE_SOURCES"
        return result
    excluded = set(excluded_source_hashes)
    excluded.update(digest_ref(ref) for ref in excluded_source_refs if ref)
    fingerprint = digest_ref(subject_ref)
    records = await asyncio.to_thread(vault.recent_workspace_records,
                                      max_bytes=256 * 1024, max_records=128)
    result["scanned_records"] = len(records)
    result["outcome"] = "NO_MATCH_IN_WINDOW"
    for _, att in independent_documents(records, parent.initiator_id, excluded):
        ball_id = att["ball_id"]
        if ball_id not in allowed or fingerprint not in att.get("subject_ref_hashes", []):
            continue
        ball = await hot_store.get_capability_ball(ball_id)
        if (ball is None or ball.status != "ACTIVE" or ball.ball_type != "DATA"
                or ball.version != att.get("version")
                or sha256(ball.content.encode()).hexdigest() != att["content_sha256"]):
            continue
        if ball_id not in result["source_refs"]:
            result["source_refs"].append(ball_id)
        if len(result["source_refs"]) == 3:
            break
    if result["source_refs"]:
        result["outcome"] = "REFERENCE_FOUND_REQUIRES_REVIEW"
    return result
