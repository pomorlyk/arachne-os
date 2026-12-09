"""Durable, read-only evidence requests attached to existing work tickets."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Any, Iterable

from core.claim_gate import decide_claim, digest_ref
from core.schemas import WorkTicket, utc_now_iso
from swarm.readonly_verifier import allowed_source_kinds, check_workspace_evidence, independent_documents


FOLLOWUP_KEY = "evidence_followup"
SUBJECT_REF = re.compile(r"\A(?:[^\W_][\w-]{1,63}|sha256:[0-9a-f]{64})\Z")
ORDER_SUBJECT_REF = re.compile(r"\A(?:[A-Za-z][A-Za-z0-9_-]{1,63}|sha256:[0-9a-f]{64})\Z")
GAP_CODE = re.compile(r"[A-Z][A-Z_0-9]{1,63}\Z")
REVIEWER_ROLES = {"leader", "manager", "boss"}


class EvidenceConflict(ValueError):
    pass


@dataclass(frozen=True)
class EvidenceReceipt:
    source_kind: str
    source_binding: str


def _eligible_actor(containers, account_directory, user_id):
    if not user_id:
        return None
    account = account_directory.get(user_id, {})
    if account.get("_disabled") or account.get("is_active") is False:
        return None
    try:
        profile = containers.get_profile(user_id)
        slot = containers.get_slot(profile.slot_id)
    except KeyError:
        return None
    if (
        slot.occupant_id != user_id
        or slot.occupant_type == "AGENT"
        or "（已离岗交接）" in (profile.title or "")
        or profile.role_view not in REVIEWER_ROLES
    ):
        return None
    return profile


def _reviewer_for_parent(containers, directory, parent):
    if directory is not None:
        reviewer_id = directory.get(parent.initiator_id, {}).get("supervisor_id")
        reviewer = _eligible_actor(containers, directory, reviewer_id)
        if reviewer and reviewer.user_id != parent.initiator_id and reviewer.slot_id != parent.slot_id:
            return reviewer
        return None

    # Standalone runtimes without a directory may use an unambiguous local leader.
    department = containers.get_slot(parent.slot_id).department
    local = [
        profile for profile in containers.list_profiles()
        if profile.role_view == "leader" and profile.user_id != parent.initiator_id
        and profile.slot_id != parent.slot_id
        and containers.get_slot(profile.slot_id).department == department
        and _eligible_actor(containers, {}, profile.user_id)
    ]
    return local[0] if len(local) == 1 else None


def _parent_revision(parent: WorkTicket) -> str:
    # Exclude only this workflow's own bookkeeping so new business inputs
    # participate in revision checks without adding company-specific fields.
    facts = {
        key: value for key, value in parent.sanitized_payload.items()
        if key not in {"verification_run", "verification_run_binding", "evidence_followup_progress"}
    }
    return digest_ref([
        parent.ticket_id, parent.created_at, parent.slot_id, parent.initiator_id,
        parent.high_voltage_category, parent.high_voltage_reason, facts,
    ])


def _followup_id(parent_ticket_id, gap_code, subject_ref, revision=None) -> str:
    identity = [parent_ticket_id, gap_code, subject_ref]
    if revision is not None:  # IDs already issued by older runtimes remain valid.
        identity.append(revision)
    return "FUP_" + digest_ref(identity)[7:39].upper()


def _details(ticket: WorkTicket) -> dict[str, Any]:
    payload = ticket.sanitized_payload.get(FOLLOWUP_KEY)
    return payload if isinstance(payload, dict) else {}


def _is_followup(ticket: WorkTicket) -> bool:
    detail = _details(ticket)
    if not all(isinstance(detail.get(key), str) for key in ("parent_ticket_id", "gap_code")):
        return False
    return ticket.ticket_id == _followup_id(
        detail["parent_ticket_id"], detail["gap_code"], detail.get("subject_ref"), detail.get("parent_revision")
    )


def _current_request(detail, parent):
    bound = detail.get("parent_revision") or detail.get("reviewed_parent_revision")
    return bound is None or bound == _parent_revision(parent)


def _valid_gap_subject(subject_ref: str, gap_code: str) -> bool:
    pattern = SUBJECT_REF if "DATA_BALL" in allowed_source_kinds(gap_code) else ORDER_SUBJECT_REF
    return pattern.fullmatch(subject_ref) is not None


def followup_view(ticket: WorkTicket, parent: WorkTicket | None = None) -> dict[str, Any]:
    detail = _details(ticket)
    accepted_kinds = allowed_source_kinds(detail.get("gap_code"))
    if parent is not None and not _current_request(detail, parent):
        status = "STALE"
        next_action = "原工单依据已变更。请按更新后的事实重新派发补查。"
    elif detail.get("superseded_by"):
        status = "SUPERSEDED"
        next_action = "事项标识已由发起人补充。请查看关联补查工单。"
    elif ticket.status == "COMPLETED":
        status = ticket.status
        next_action = "已登记独立来源。请按原工单的证据和授权要求继续复核。"
    elif detail.get("subject_ref"):
        status = ticket.status
        next_action = (
            "由受派复核岗位提交有权限查看、与本事项标识一致的独立订单工单。"
            if "DATA_BALL" not in accepted_kinds else
            "由受派复核岗位提交有权限查看、与本事项标识一致的独立记录。"
        )
    else:
        status = ticket.status
        next_action = "请补充可与原事项关联的记录标识。当前证据补查继续挂起。"
    return {
        "followup_id": ticket.ticket_id,
        "parent_ticket_id": detail.get("parent_ticket_id"),
        "gap_code": detail.get("gap_code"),
        "subject_ref": detail.get("subject_ref"),
        "assigned_slot_id": ticket.assigned_approver_slot,
        "allowed_source_kinds": list(accepted_kinds),
        "status": status,
        "next_action": next_action,
        "result": detail.get("result"),
        "superseded_by": detail.get("superseded_by"),
        "supplements_followup_id": detail.get("supplements_followup_id"),
    }


async def schedule_evidence_followup(
    *, hot_store, containers, vault, parent: WorkTicket, gap_code: str,
    subject_ref: str | None = None, account_directory=None,
    excluded_source_refs: Iterable[str] = (),
    supplements: WorkTicket | None = None,
) -> dict[str, Any] | None:
    """Assign one scoped verification request per parent, gap, and stable subject."""
    if parent.status != "PENDING_CONTEXT" or not GAP_CODE.fullmatch(gap_code):
        return None
    stable_ref = subject_ref if subject_ref and _valid_gap_subject(subject_ref, gap_code) else None
    if await hot_store.get_ticket(parent.ticket_id) != parent:
        return None
    revision = _parent_revision(parent)
    child_id = _followup_id(parent.ticket_id, gap_code, stable_ref, revision)
    existing = await hot_store.get_ticket(child_id)
    if existing is not None:
        return followup_view(existing, parent) if _is_followup(existing) else None
    excluded_source_refs = tuple(excluded_source_refs)
    # Until a child exists, access, source matches and exclusions may change between attempts.
    run = await check_workspace_evidence(
        hot_store, containers, vault, parent, gap_code=gap_code,
        subject_ref=stable_ref, parent_revision=revision, excluded_source_refs=excluded_source_refs,
        excluded_source_hashes=tuple(_details(supplements).get("excluded_source_hashes", ())) if supplements else (),
    )
    if supplements is not None:
        run["subject_origin"] = "REQUESTER_SUPPLEMENT"
    reviewer = _reviewer_for_parent(containers, account_directory, parent)
    node = None
    if reviewer is not None:
        target_node_id = containers.resolve_node_id_for_slot(reviewer.slot_id)
        node = next((
            node for node in await hot_store.list_nodes()
            if node.node_id == target_node_id and node.slot_id == reviewer.slot_id
            and node.exploration_state == "LIT" and node.status in {"ACTIVE", "DEHYDRATED"}
        ), None)
    if node is None:
        run["assignment"] = "REVIEWER_UNAVAILABLE" if reviewer is None else "REVIEW_NODE_UNAVAILABLE"
    else:
        run["assignment"] = "ASSIGNED"
    parent.sanitized_payload["verification_run"] = run
    parent.sanitized_payload["verification_run_binding"] = child_id
    await hot_store.upsert_ticket(parent)
    if node is None:
        return None
    detail = {
        "parent_revision": revision,
        "parent_ticket_id": parent.ticket_id,
        "gap_code": gap_code,
        "subject_ref": stable_ref,
        "assigned_role": reviewer.role_view,
        "excluded_source_hashes": sorted({digest_ref(ref) for ref in excluded_source_refs if ref}),
    }
    if supplements is not None:
        detail["supplements_followup_id"] = supplements.ticket_id
        detail["excluded_source_hashes"] = _details(supplements)["excluded_source_hashes"]
    child = WorkTicket(
        ticket_id=child_id,
        subtree_root_id=node.subtree_root_id,
        node_id=node.node_id,
        initiator_id=parent.initiator_id,
        slot_id=reviewer.slot_id,
        facade_bot="GOVERNANCE",
        status="OPEN",
        summary="独立证据补查",
        sanitized_payload={FOLLOWUP_KEY: detail},
        assigned_approver_slot=reviewer.slot_id,
    )
    await hot_store.upsert_ticket(child)
    vault.append_event(
        event_kind="EVIDENCE_FOLLOWUP_SCHEDULED",
        subtree_root_id=node.subtree_root_id,
        actor_slot_id=parent.slot_id,
        payload={
            "followup_id": child_id, "parent_ticket_id": parent.ticket_id, "parent_revision": revision,
            "gap_code": gap_code, "assigned_slot_id": reviewer.slot_id,
            "supplements_followup_id": detail.get("supplements_followup_id"),
        },
    )
    return followup_view(child)


async def get_followup_parent(hot_store, child: WorkTicket) -> WorkTicket | None:
    if not _is_followup(child):
        return None
    parent = await hot_store.get_ticket(_details(child)["parent_ticket_id"])
    if parent is None or parent.initiator_id != child.initiator_id or parent.status != "PENDING_CONTEXT":
        return None
    return parent


def assigned_reviewer(rt, child: WorkTicket, parent: WorkTicket, account) -> bool:
    detail = _details(child)
    reviewer = _reviewer_for_parent(rt.containers, rt.auth_custody.account_directory, parent)
    return bool(
        reviewer is not None and account.user_id == reviewer.user_id
        and account.slot_id == child.assigned_approver_slot == reviewer.slot_id
        and account.role_view == detail.get("assigned_role")
    )


async def supplement_subject(rt, child, parent, account, subject_ref: str) -> dict[str, Any]:
    if account.user_id != parent.initiator_id:
        raise PermissionError("仅原工单发起人可以声明对应的补充事项标识")
    detail = _details(child)
    if child.status != "OPEN" or detail.get("subject_ref") or not _valid_gap_subject(subject_ref, detail["gap_code"]):
        raise EvidenceConflict("该工单无法接受此补充事项标识")
    if not _current_request(detail, parent):
        raise EvidenceConflict("原工单依据已变更，请重新派发补查")
    if detail.get("superseded_by"):
        replacement = await rt.hot_store.get_ticket(detail["superseded_by"])
        if replacement is not None and _is_followup(replacement):
            replacement_details = _details(replacement)
            if (replacement_details.get("subject_ref") != subject_ref
                    or replacement_details.get("supplements_followup_id") != child.ticket_id
                    or not _current_request(replacement_details, parent)):
                raise EvidenceConflict("原工单已补充其他事项标识或依据已变更")
            return followup_view(replacement, parent)
        raise EvidenceConflict("补充工单已被恢复操作移除，请重新提交原请求")
    replacement_view = await schedule_evidence_followup(
        hot_store=rt.hot_store, containers=rt.containers, vault=rt.vault, parent=parent,
        gap_code=detail["gap_code"], subject_ref=subject_ref,
        account_directory=rt.auth_custody.account_directory, supplements=child,
    )
    if replacement_view is None:
        raise EvidenceConflict("当前没有可派发补查的授权复核岗位")
    detail["superseded_by"] = replacement_view["followup_id"]
    child.updated_at = utc_now_iso()
    await rt.hot_store.upsert_ticket(child)
    return replacement_view


def _recorded_data_proof(vault, child, parent, ball) -> EvidenceReceipt | None:
    detail = _details(child)
    if not vault.verify_chain_integrity().intact:
        return None
    subject_hash = digest_ref(detail["subject_ref"])
    content_hash = sha256(ball.content.encode()).hexdigest()
    records = reversed(vault.read_records())
    eligible = independent_documents(records, parent.initiator_id, set(detail.get("excluded_source_hashes", [])))
    for record, att in eligible:
        if (att["ball_id"] == ball.ball_id and att.get("version") == ball.version
                and att["content_sha256"] == content_hash and subject_hash in att.get("subject_ref_hashes", [])):
            return EvidenceReceipt("DATA_BALL", digest_ref([record.record_hash, ball.ball_id, content_hash]))
    return None


async def _imported_data_receipt(rt, child, parent, account, source_ref) -> EvidenceReceipt | None:
    allowed = rt.containers.get_effective_ball_ids(account.slot_id)
    ball = rt.particles.get_ball(source_ref)
    if (
        ball is None or ball.ball_type != "DATA" or ball.status != "ACTIVE"
        or (source_ref not in allowed and account.slot_id not in ball.owner_slot_ids)
    ):
        return None
    return await asyncio.to_thread(_recorded_data_proof, rt.vault, child, parent, ball)


async def _verified_order_receipt(rt, child, parent, account, source_ref) -> EvidenceReceipt | None:
    subject_ref = _details(child)["subject_ref"]
    source = await rt.hot_store.get_ticket(source_ref)
    if (
        source is None or source.status != "COMPLETED" or source.initiator_id == parent.initiator_id
        or source.sanitized_payload.get("simulation") is True
    ):
        return None
    account_directory = rt.auth_custody.account_directory
    if source.slot_id != account.slot_id and account_directory.get(source.initiator_id, {}).get("supervisor_id") != account.user_id:
        return None
    draft = source.sanitized_payload.get("order_draft")
    if (
        not isinstance(draft, dict) or draft.get("source_ticket_id") != source_ref
        or draft.get("verified_by_user_id") != source.initiator_id
        or draft.get("order_id") != subject_ref
    ):
        return None
    source_text = source.sanitized_payload.get("clean_text")
    if not isinstance(source_text, str) or not source_text.strip():
        return None
    source_hash = digest_ref(source_text)
    draft_hash = digest_ref(draft)
    claim = decide_claim(
        "draft_recorded", subject_id=source_ref, version=1,
        evidence={"source": source_hash, "validation": draft_hash},
    )
    if (
        source.sanitized_payload.get("claim_decision") != claim.as_dict()
        or not rt.spider.has_registered_order(source.initiator_id, draft)
        or source_hash == digest_ref(parent.sanitized_payload.get("clean_text"))
        or {digest_ref(source_hash), digest_ref(draft_hash)}.intersection(_details(child)["excluded_source_hashes"])
    ):
        return None
    for previous_ref in rt.spider.registered_order_source_refs(parent.initiator_id):
        previous_ticket = await rt.hot_store.get_ticket(previous_ref)
        if previous_ticket is not None and previous_ticket.initiator_id == parent.initiator_id and (
            digest_ref(previous_ticket.sanitized_payload.get("clean_text")) == source_hash
        ):
            return None
    return EvidenceReceipt("VERIFIED_ORDER_TICKET", digest_ref([source_ref, source_hash, draft_hash]))


async def resolve_evidence_followup(
    rt, child: WorkTicket, parent: WorkTicket, account,
    *, source_kind: str, source_ref: str,
) -> dict[str, Any]:
    if not assigned_reviewer(rt, child, parent, account):
        raise PermissionError("仅受派复核岗位的当前人员可以登记补查来源")
    detail = _details(child)
    if not _current_request(detail, parent):
        raise EvidenceConflict("原工单依据已变更，请重新派发补查")
    submission_hash = digest_ref([source_kind, source_ref])
    if child.status == "COMPLETED":
        if detail.get("submission_hash") == submission_hash:
            return followup_view(child)
        raise EvidenceConflict("补查来源已登记")
    if child.status != "OPEN" or detail.get("superseded_by") or not detail.get("subject_ref"):
        raise EvidenceConflict("该补查事项需要先建立可核验的原事项标识")
    if digest_ref(source_ref) in detail.get("excluded_source_hashes", []):
        raise EvidenceConflict("原请求已引用该来源。请提供独立来源。")
    if source_kind not in allowed_source_kinds(detail["gap_code"]):
        raise EvidenceConflict("此来源类型无法证明原事项")
    if source_kind == "DATA_BALL":
        proof = await _imported_data_receipt(rt, child, parent, account, source_ref)
    else:
        proof = await _verified_order_receipt(rt, child, parent, account, source_ref)
    if proof is None:
        raise EvidenceConflict("找不到可访问、与原事项匹配的独立来源")
    claim = decide_claim(
        "evidence_reviewed", subject_id=child.ticket_id, version=1,
        evidence={"source": proof.source_binding, "review": digest_ref([account.user_id, account.slot_id])},
    )
    result = {
        "outcome": "INDEPENDENT_SOURCE_RECORDED",
        "source_kind": proof.source_kind,
        "source_fingerprint": proof.source_binding,
        "reviewed_at": utc_now_iso(),
        "reason": (
            "来源匹配发起人补充声明的标识。请复核该标识与原请求的关系。"
            if detail.get("supplements_followup_id")
            else "受派岗位复核了独立来源的访问权限、事项标识和入库凭据。"
        ),
    }
    revision = _parent_revision(parent)
    detail.update(result=result, submission_hash=submission_hash, reviewed_parent_revision=revision)
    child.sanitized_payload["claim_decision"] = claim.as_dict()
    child.status = "COMPLETED"
    child.updated_at = result["reviewed_at"]
    await rt.hot_store.upsert_ticket(child)
    progress = parent.sanitized_payload.setdefault("evidence_followup_progress", {})
    progress[child.ticket_id] = {
        "outcome": result["outcome"],
        "source_fingerprint": proof.source_binding,
        "next_action": "REVIEW_ORIGINAL_REQUIREMENTS",
        "parent_revision": revision,
    }
    parent.updated_at = result["reviewed_at"]
    await rt.hot_store.upsert_ticket(parent)
    rt.vault.append_event(
        event_kind="EVIDENCE_FOLLOWUP_REVIEWED",
        subtree_root_id=child.subtree_root_id,
        actor_slot_id=account.slot_id,
        payload={
            "followup_id": child.ticket_id, "parent_ticket_id": parent.ticket_id, "parent_revision": revision,
            "claim_decision": claim.as_dict(), "source_kind": proof.source_kind,
        },
    )
    ecm = getattr(rt, "prokaryote_ecm", None)
    if ecm is not None:
        from prokaryote import PheromoneTuple

        claim_dict = claim.as_dict()
        doc_ref = str(proof.source_binding)
        doc_digest = str(proof.source_binding)
        lineage_id = f"{proof.source_kind}:{source_ref}"
        verified_flag = bool(claim.accepted)
        ecm.register_ingested_document(
            doc_ref,
            lineage_id=lineage_id,
            digest=doc_digest,
            source_kind=str(proof.source_kind),
            verified=verified_flag,
        )
        if parent.ticket_id not in ecm.tuples:
            ecm.tuples[parent.ticket_id] = PheromoneTuple(
                parent.ticket_id, str(revision), parent.slot_id, state="PENDING"
            )
        ecm.enqueue_wakeup(
            "FOLLOWUP_RESOLVED",
            parent.ticket_id,
            {
                "tuple_id": parent.ticket_id,
                "followup_id": child.ticket_id,
                "parent_ticket_id": parent.ticket_id,
                "parent_revision": revision,
                "evidence_ref": doc_ref,
                "reviewer_id": account.user_id,
                "reviewer_slot_id": account.slot_id,
                "source_kind": proof.source_kind,
                "claim_decision": claim_dict,
            },
            wakeup_id=f"followup:{parent.ticket_id}:{child.ticket_id}:r{revision}",
        )
    return followup_view(child)
