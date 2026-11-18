"""Run a bounded, zero-model lookup with the initiating slot's read permissions."""
import asyncio
from hashlib import sha256

from core.claim_gate import digest_ref


async def check_workspace_evidence(hot_store, containers, vault, parent, *,
                                   gap_code, subject_ref, excluded_source_refs=(),
                                   excluded_source_hashes=()):
    # Finding a source does not establish agreement on its contents.
    result = {
        "run_id": "VERIFY_" + digest_ref([parent.ticket_id, gap_code, subject_ref])[7:31],
        "worker": "workspace_evidence_lookup", "parent_ticket_id": parent.ticket_id,
        "gap_code": gap_code, "subject_ref": subject_ref, "scanned_records": 0,
        "source_refs": [], "outcome": "NEEDS_SUBJECT", "business_effects_applied": False,
    }
    if not subject_ref:
        return result
    allowed = set(containers.get_effective_ball_ids(parent.slot_id))
    excluded = set(excluded_source_hashes)
    excluded.update(digest_ref(ref) for ref in excluded_source_refs if ref)
    fingerprint = digest_ref(subject_ref)
    records = await asyncio.to_thread(vault.recent_workspace_records,
                                      max_bytes=256 * 1024, max_records=128)
    result["outcome"] = "NO_MATCH_IN_WINDOW"
    for rec in records:
        result["scanned_records"] += 1
        if rec.event_kind != "ENTERPRISE_DOCUMENT_INGESTED":
            continue
        att = rec.payload.get("evidence_data_source") or {}
        ball_id = att.get("ball_id")
        actor = rec.payload.get("actor_user_id")
        source_hashes = {digest_ref(ref) for ref in (
            ball_id, rec.record_hash, "sha256:" + rec.record_hash,
            att.get("content_sha256"), att.get("document_hash"),
        ) if ref}
        if att.get("content_sha256"):
            source_hashes.add(digest_ref("sha256:" + att["content_sha256"]))
        if (not actor or actor == parent.initiator_id or ball_id not in allowed
                or source_hashes.intersection(excluded)
                or fingerprint not in att.get("subject_ref_hashes", [])):
            continue
        ball = await hot_store.get_capability_ball(ball_id)
        if (ball is None or ball.status != "ACTIVE" or ball.ball_type != "DATA"
                or ball.version != att.get("version")
                or sha256(ball.content.encode()).hexdigest() != att.get("content_sha256")):
            continue
        if ball_id not in result["source_refs"]:
            result["source_refs"].append(ball_id)
        if len(result["source_refs"]) == 3:
            break
    if result["source_refs"]:
        result["outcome"] = "REFERENCE_FOUND_REQUIRES_REVIEW"
    return result
