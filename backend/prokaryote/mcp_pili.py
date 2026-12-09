"""3-Layer 7-MCP Pili Host Gateway: Unforgeable CallerIdentity, Anti-Cross-MCP Orchestration & Cleanroom Caps."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import json
from typing import Any, Optional

from connectors_pack import create_default_adapter_registry
from prokaryote.cell_kernel import CRISPRGuard, Membrane
from prokaryote.passive_ecm import PheromoneTuple
from prokaryote.plasmid_pack import list_all_plasmid_packs
from prokaryote.schemas import BallType, FrozenContract, PlasmidBall, UnitSlot, canonical_json_hash

MCP_SERVER_NAMES: tuple[str, ...] = (
    "colony-board-mcp",
    "atp-ledger-mcp",
    "worm-provenance-mcp",
    "cleanroom-enzyme-mcp",
    "chemotaxis-probe-mcp",
    "blackbox-human-mcp",
    "external-connector-mcp",
)

SPOOFABLE_IDENTITY_KEYS = frozenset({"actor_user_id", "role_view", "caller_identity", "caller_slot_id"})
BLIND_BLOCKED_FIELDS = frozenset({
    "declared_total", "unit_price", "expected_total", "ground_truth",
    "answer", "secret", "floor", "threshold", "baseline_total", "summary_total", "price_answer",
})


class ContextBudgetExceededError(ValueError):
    """Raised when a blind document or cleanroom snapshot exceeds 64KB (HTTP 413)."""


@dataclass(frozen=True)
class CallerIdentity:
    user_id: str
    slot_id: str
    role_view: str


def _sanitize_args(raw_args: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in (raw_args or {}).items() if k not in SPOOFABLE_IDENTITY_KEYS}


def _strip_blind(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_blind(v)
            for k, v in obj.items()
            if str(k).strip().lower() not in BLIND_BLOCKED_FIELDS
        }
    if isinstance(obj, list):
        return [_strip_blind(x) for x in obj]
    return obj


class MCPHostGateway:
    """Strict 7-MCP host boundary separating stateful authority pili from stateless MinimalCellKernel."""

    def __init__(self, runtime: Any) -> None:
        self._rt = runtime
        self._catalog: dict[str, dict[str, Any]] = {
            "colony-board-mcp": {
                "publish_gap": self._colony_publish_gap,
                "claim_tuple": self._colony_claim_tuple,
                "grant_borrowed_lease": self._colony_grant_borrowed_lease,
                "consume_followup": self._colony_consume_followup,
            },
            "atp-ledger-mcp": {
                "reserve_atp": self._atp_reserve,
                "release_hold": self._atp_release,
                "settle_step": self._atp_settle,
                "resolve_dispute": self._atp_resolve_dispute,
                "get_budget_state": self._atp_status,
            },
            "worm-provenance-mcp": {
                "register_ingested_artifact": self._worm_register,
                "verify_lineage_independence": self._worm_verify_lineage,
                "append_worm_record": self._worm_append,
            },
            "cleanroom-enzyme-mcp": {
                "run_enzyme": self._cleanroom_run_enzyme,
                "verify_contract_e11": self._cleanroom_verify_e11,
            },
            "chemotaxis-probe-mcp": {
                "estimate_fission_cost": self._probe_estimate_fission_cost,
                "inspect_source_schema": self._probe_inspect_source_schema,
                "read_blind_document": self._probe_read_blind_document,
            },
            "blackbox-human-mcp": {
                "dispatch_human_card": self._blackbox_dispatch_card,
                "record_blackbox_callback": self._blackbox_record_callback,
            },
            "external-connector-mcp": {
                "normalize_inbound_message": self._connector_normalize_inbound,
                "dispatch_external_webhook": self._connector_dispatch_webhook,
                "verify_inbound_callback": self._connector_verify_inbound_callback,
                "replay_dlq": self._connector_replay_dlq,
            },
        }
        assert tuple(self._catalog.keys()) == MCP_SERVER_NAMES

    def list_catalog(self) -> dict[str, list[str]]:
        return {srv: sorted(tools.keys()) for srv, tools in self._catalog.items()}

    def dispatch(
        self, server: str, tool: str, raw_args: dict[str, Any], *, caller: CallerIdentity
    ) -> dict[str, Any]:
        if server not in self._catalog:
            raise KeyError(f"Unknown MCP server: {server}")
        tools = self._catalog[server]
        if tool not in tools:
            raise KeyError(f"Unknown MCP tool {server}.{tool}")
        clean_args = _sanitize_args(raw_args)
        return tools[tool](clean_args, caller)

    # --- 1. colony-board-mcp ---
    def _colony_publish_gap(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        hold_ref = args.get("atp_hold_ref")
        if not isinstance(hold_ref, dict) or not hold_ref.get("sig"):
            raise PermissionError("colony-board-mcp::publish_gap requires signed atp_hold_ref from atp-ledger-mcp")
        sig = str(hold_ref["sig"])
        unsigned = {k: v for k, v in hold_ref.items() if k != "sig"}
        if not self._rt.prokaryote_host_e11.verify_hmac(unsigned, sig):
            raise PermissionError("Invalid atp_hold_ref HMAC signature")
        tid = str(args["tuple_id"])
        rev = str(args.get("revision", "1"))
        tup = PheromoneTuple(
            tid, rev, caller.slot_id,
            state="OPEN",
            required_sources=int(args.get("required_sources", 1)),
            required_readers=int(args.get("required_readers", 1)),
        )
        self._rt.prokaryote_ecm.tuples[tid] = tup
        return {"published": True, "tuple_id": tid, "owner_slot_id": caller.slot_id}

    def _colony_claim_tuple(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        tid = str(args["tuple_id"])
        tup = self._rt.prokaryote_ecm.tuples.get(tid)
        if tup is None:
            raise KeyError(f"Tuple not found: {tid}")
        ok = tup.accept(caller.slot_id, int(args["expected_epoch"]))
        return {"claimed": ok, "case_epoch": tup.case_epoch, "owner": tup.owner}

    def _colony_grant_borrowed_lease(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        target_slot_id = str(args["target_slot_id"])
        ball_id = str(args["ball_id"])
        ttl_sec = float(args.get("ttl_seconds", 300.0))
        slot = UnitSlot(target_slot_id, str(args.get("target_role", "employee")), str(args.get("target_user_id", "")))
        ok = self._rt.prokaryote_host_e11.grant_scoped_capability(slot, ball_id, ttl_sec, issuer_role=caller.role_view)
        if not ok:
            raise PermissionError("Caller role or TTL not permitted for capability grant")
        return {"granted": True, "target_slot_id": target_slot_id, "ball_id": ball_id, "ttl_seconds": ttl_sec}

    def _colony_consume_followup(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        parent_id = str(args["parent_ticket_id"])
        doc_id = str(args["evidence_ref"])
        ecm = self._rt.prokaryote_ecm
        doc = ecm.ingested_documents.get(doc_id)
        if doc is None or not doc.get("verified"):
            raise ValueError("FOLLOWUP_EVIDENCE_UNVERIFIED")
        if parent_id not in ecm.tuples:
            ecm.tuples[parent_id] = PheromoneTuple(parent_id, str(args.get("revision", "1")), caller.slot_id, state="PENDING")
        tup = ecm.tuples[parent_id]
        tup.state = "PENDING"
        wkp = ecm.enqueue_wakeup(
            "FOLLOWUP_RESOLVED",
            parent_id,
            {
                "tuple_id": parent_id,
                "evidence_ref": doc_id,
                "reviewer_id": caller.user_id,
                "reviewer_slot_id": caller.slot_id,
            },
            wakeup_id=args.get("wakeup_id"),
        )
        return {"consumed": True, "wakeup_enqueued": wkp["wakeup_id"], "parent_ticket_id": parent_id}

    # --- 2. atp-ledger-mcp ---
    def _atp_reserve(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        key = str(args["reservation_key"])
        cost = args["amount"]
        sig_params = str(args.get("params_sig", caller.slot_id))
        status = self._rt.prokaryote_ecm.ledger.reserve(key, cost, params_sig=sig_params)
        hold_ref = None
        if status in {"已预留", "原承诺"}:
            unsigned = {"reservation_key": key, "amount_cap": str(cost), "holder_slot_id": caller.slot_id}
            hold_ref = {**unsigned, "sig": self._rt.prokaryote_host_e11.sign_receipt(unsigned)}
        return {"status": status, "atp_hold_ref": hold_ref}

    def _atp_release(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        del caller
        return {"status": self._rt.prokaryote_ecm.ledger.release_hold(str(args["reservation_key"]), cleanup_cost=args.get("cleanup_cost", 0))}

    def _atp_settle(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        del caller
        return {
            "status": self._rt.prokaryote_ecm.ledger.settlement_step(
                str(args["reservation_key"]), str(args["natural_key"]), args["amount"]
            ),
            "frozen": self._rt.prokaryote_ecm.ledger.frozen,
        }

    def _atp_resolve_dispute(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        ok = self._rt.prokaryote_ecm.ledger.resolve_dispute(
            str(args["dispute_key"]),
            args["settled_amount"],
            caller.user_id,
            str(args["origin_actor_id"]),
            caller.role_view,
            str(args["evidence_ref"]),
            ecm=self._rt.prokaryote_ecm,
        )
        return {"resolved": ok, "frozen": self._rt.prokaryote_ecm.ledger.frozen}

    def _atp_status(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        del args, caller
        lg = self._rt.prokaryote_ecm.ledger
        return {"limit": str(lg.limit), "used": str(lg.used), "cleanup_reserve": str(lg.cleanup_reserve), "free": str(lg.free), "frozen": lg.frozen}

    # --- 3. worm-provenance-mcp ---
    def _worm_register(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        doc_id = str(args["doc_id"])
        lineage_id = str(args["lineage_id"])
        digest = str(args.get("digest") or canonical_json_hash(args))
        verified = bool(args.get("verified", True))
        self._rt.prokaryote_ecm.register_ingested_document(
            doc_id, lineage_id=lineage_id, digest=digest, source_kind=str(args.get("source_kind", "mcp")), verified=verified
        )
        self._rt.prokaryote_ecm.worm_events.append({
            "kind": "WORM_DOC_REGISTERED", "doc_id": doc_id, "lineage_id": lineage_id, "actor": caller.user_id,
        })
        return {"registered": True, "doc_id": doc_id, "lineage_id": lineage_id}

    def _worm_verify_lineage(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        del caller
        ok, reason = CRISPRGuard.check_independent_corroboration(
            list(args.get("lineage_ids", [])), list(args.get("source_ids", [])), int(args.get("required_sources", 2))
        )
        return {"independent": ok, "reason": reason}

    def _worm_append(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        event = {
            "kind": str(args.get("event_kind", "WORM_AUDIT")),
            "subtree_id": str(args.get("subtree_root_id", "root")),
            "actor_slot_id": caller.slot_id,
            "payload": dict(args.get("payload") or {}),
        }
        self._rt.prokaryote_ecm.worm_events.append(event)
        if getattr(self._rt, "vault", None) is not None:
            self._rt.vault.append_event(
                event_kind=event["kind"],
                subtree_root_id=event["subtree_id"],
                actor_slot_id=caller.slot_id,
                payload=event["payload"],
            )
        return {"appended": True, "worm_count": len(self._rt.prokaryote_ecm.worm_events)}

    # --- 4. cleanroom-enzyme-mcp ---
    def _cleanroom_run_enzyme(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        from core.llm_gateway import extract_skill_data_requirements
        from swarm.evolution_arena import build_runtime_skill_context

        code = args.get("code")
        if not code and args.get("plasmid_id"):
            pid = str(args["plasmid_id"])
            pack = next((p for p in list_all_plasmid_packs() if p.plasmid_id == pid), None)
            if pack is None:
                raise KeyError(f"Plasmid pack not found: {pid}")
            code = pack.enzyme_source
        if not isinstance(code, str) or not code.strip():
            raise ValueError("Either 'code' or valid 'plasmid_id' is required")

        reqs = extract_skill_data_requirements(code)
        ctx = dict(args.get("context") or {})
        if reqs.get("views") and hasattr(self._rt, "particles") and hasattr(self._rt, "containers"):
            target_slot = str(args.get("slot_id") or caller.slot_id)
            if target_slot in self._rt.containers._slots:
                ctx = build_runtime_skill_context(
                    self._rt.particles,
                    self._rt.containers,
                    target_slot,
                    requirements=reqs,
                    blind_review=bool(args.get("blind_review", False)),
                )
        ctx_clean = _strip_blind(ctx) if args.get("blind_review") else ctx
        if len(json.dumps(ctx_clean, ensure_ascii=False, default=str).encode("utf-8")) > 65536:
            raise ContextBudgetExceededError("CONTEXT_BUDGET_EXCEEDED")
        return self._rt.prokaryote_host_e11.run_isolated_skill_2arg(code, dict(args.get("payload") or {}), ctx_clean)

    def _cleanroom_verify_e11(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        del caller
        raw_c = dict(args["contract"])
        contract = FrozenContract(
            clear=bool(raw_c.get("clear", False)),
            expected_rows=tuple(raw_c.get("expected_rows", ())),
            observed_rows=tuple(raw_c.get("observed_rows", ())),
            output_fields=tuple(raw_c.get("output_fields", ())),
            permitted_fields=tuple(raw_c.get("permitted_fields", ())),
            evidence_refs=tuple(raw_c.get("evidence_refs", ())),
            source_total=Decimal(str(raw_c["source_total"])) if raw_c.get("source_total") is not None else None,
        )
        ok, reasons, sig = self._rt.prokaryote_host_e11.verify_contract_e11(contract, dict(args.get("candidate_output") or {}))
        return {"verified": ok, "reasons": reasons, "sig": sig}

    # --- 5. chemotaxis-probe-mcp ---
    def _probe_estimate_fission_cost(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        del caller
        n = max(1, int(args.get("n", 1)))
        extra = max(0, int(args.get("extra", 0)))
        readers = max(1, int(args.get("required_readers", 1)))
        lg = self._rt.prokaryote_ecm.ledger
        return {
            "existing_cost": str(Decimal(3 * n)),
            "proposal_cost": str(Decimal(20 + extra + n)),
            "hetero_audit_cost": str(Decimal(readers)),
            "free_budget": str(lg.free),
            "ledger_frozen": lg.frozen,
        }

    def _collect_plasmid_view_map(self) -> dict[str, PlasmidBall]:
        store: dict[str, PlasmidBall] = {}
        if hasattr(self._rt, "particles"):
            for ball in self._rt.particles.list_all_balls():
                btype = BallType(ball.ball_type) if ball.ball_type in BallType._value2member_map_ else BallType.DATA
                store[ball.ball_id] = PlasmidBall(
                    ball_id=ball.ball_id,
                    ball_type=btype,
                    role_views=tuple(ball.domain_tags),
                    holder_slots=tuple(ball.owner_slot_ids),
                    payload=ball.content,
                    version=ball.version,
                    status=ball.status,
                    redline_keywords=tuple(ball.redline_keywords),
                )
        return store

    def _probe_inspect_source_schema(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        bid = str(args["ball_id"])
        store = self._collect_plasmid_view_map()
        ball = store.get(bid)
        if ball is not None and isinstance(ball.payload, str):
            try:
                parsed = json.loads(ball.payload)
                if isinstance(parsed, dict):
                    ball = PlasmidBall(**{**ball.__dict__, "payload": parsed})
            except ValueError:
                pass
        return Membrane.inspect_source_schema(ball, caller.role_view, blind_review=bool(args.get("blind_review", True)))

    def _probe_read_blind_document(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        bid = str(args["ball_id"])
        store = self._collect_plasmid_view_map()
        ball = store.get(bid)
        if ball is None or ball.ball_type in {BallType.REDLINE, BallType.CANDIDATE} or ball.status != "ACTIVE":
            raise PermissionError("NOT_FOUND_OR_DENIED")
        if caller.role_view == "employee" and "boss" in ball.role_views:
            raise PermissionError("NOT_FOUND_OR_DENIED")
        if hasattr(self._rt, "containers") and caller.slot_id in self._rt.containers._slots:
            eff = self._rt.containers.get_effective_ball_ids(caller.slot_id)
            if bid not in eff and caller.slot_id not in ball.holder_slots:
                raise PermissionError("NOT_FOUND_OR_DENIED")
        payload: Any = ball.payload
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                pass
        cleaned = _strip_blind(payload)
        encoded = len(json.dumps(cleaned, ensure_ascii=False, default=str).encode("utf-8"))
        if encoded > 65536:
            raise ContextBudgetExceededError("CONTEXT_BUDGET_EXCEEDED")
        return {"ball_id": bid, "content": cleaned, "bytes": encoded, "blind_filtered": True}

    # --- 6. blackbox-human-mcp ---
    def _blackbox_dispatch_card(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        del caller
        subtree_id = str(args["subtree_id"])
        tid = str(args.get("tuple_id", subtree_id))
        tup = self._rt.prokaryote_ecm.tuples.get(tid)
        if tup is None:
            raise KeyError(f"Tuple not found: {tid}")
        ok, reason = self._rt.prokaryote_host_e11.dispatch_human_card(
            subtree_id,
            tup,
            expected_fence_ver=int(args["expected_fence_ver"]),
            expected_case_epoch=args.get("expected_case_epoch"),
            card_payload=dict(args.get("card_payload") or {}),
        )
        return {"dispatched": ok, "reason": reason}

    def _blackbox_record_callback(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        subtree_id = str(args["subtree_id"])
        fence_ver = int(args["expected_fence_ver"])
        live_fence = self._rt.prokaryote_ecm.landing_fence_vers.get(subtree_id)
        if live_fence is not None and fence_ver != live_fence:
            return {"accepted": False, "reason": "STALE_FENCE"}
        self._rt.prokaryote_ecm.worm_events.append({
            "kind": "BLACKBOX_CALLBACK_RECORDED",
            "subtree_id": subtree_id,
            "actor": caller.user_id,
            "output": dict(args.get("submitted_output") or {}),
        })
        return {"accepted": True, "reason": "RECORDED"}

    # --- 7. external-connector-mcp ---
    def _connector_normalize_inbound(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        text = str(args.get("text") or "").strip()
        fp = canonical_json_hash({"text": text, "sender": caller.slot_id})
        seen_box = self._rt.prokaryote_ecm.snapshots.setdefault("__inbound_fingerprints__", {})
        duplicate = fp in seen_box and not str(args.get("idempotency_key", "")).strip()
        seen_box[fp] = caller.slot_id
        return {
            "ingress_disposition": "AMBIGUOUS_DUPLICATE_HOLD" if duplicate else "NORMAL",
            "fingerprint": fp,
            "clean_text": text,
        }

    def _connector_dispatch_webhook(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        subtree_id = str(args["subtree_id"])
        fence_ver = int(args["expected_fence_ver"])
        live_fence = self._rt.prokaryote_ecm.landing_fence_vers.get(subtree_id)
        if live_fence is None or fence_ver != live_fence:
            raise PermissionError("STALE_OR_MISSING_FENCE")
        e11_sig = str(args.get("e11_sig") or "")
        if not e11_sig:
            raise PermissionError("E11_CLEARANCE_REQUIRED")
        self._rt.prokaryote_ecm.worm_events.append({
            "kind": "EXTERNAL_WEBHOOK_QUEUED",
            "subtree_id": subtree_id,
            "actor_slot_id": caller.slot_id,
            "endpoint": str(args.get("endpoint", "")),
        })
        return {"queued": True, "subtree_id": subtree_id, "fence_ver": fence_ver}

    def _connector_verify_inbound_callback(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        del caller
        adapter_id = str(args["adapter_id"])
        raw_body = str(args.get("raw_body") or "").encode("utf-8")
        headers = dict(args.get("headers") or {})
        query_params = dict(args.get("query_params") or {})
        connectors = getattr(self._rt, "connectors", None)
        if connectors is not None:
            parsed = connectors.verify_adapter_callback(
                adapter_id,
                headers=headers,
                query_params=query_params,
                raw_body=raw_body,
                credentials=args.get("credentials"),
            )
        else:
            plugin = create_default_adapter_registry().get(adapter_id)
            parsed = plugin.verify_and_parse_inbound(
                headers=headers,
                query_params=query_params,
                raw_body=raw_body,
                credentials=dict(args.get("credentials") or {}),
            )
        return {"verified": True, "parsed": parsed}

    def _connector_replay_dlq(self, args: dict[str, Any], caller: CallerIdentity) -> dict[str, Any]:
        if caller.role_view not in {"manager", "boss"}:
            raise PermissionError("FORBIDDEN_DLQ_REPLAY_ROLE")
        dispatch_id = str(args.get("dispatch_id") or args.get("card_id") or "").strip()
        if not dispatch_id:
            raise ValueError("dispatch_id is required")
        connectors = getattr(self._rt, "connectors", None)
        if connectors is None:
            raise KeyError(f"Dead-letter dispatch not found: {dispatch_id}")
        dlq_map = getattr(connectors, "_dead_letters", {})
        target = dlq_map.get(dispatch_id) or next(
            (v for v in dlq_map.values() if v.get("dispatch_id") == dispatch_id or v.get("card_id") == dispatch_id),
            None,
        )
        if target is None:
            raise KeyError(f"Dead-letter dispatch not found: {dispatch_id}")
        if target.get("status") == "REPLAYED":
            raise ValueError("ALREADY_REPLAYED")
        connectors.retry_dispatch(str(target["card_id"]))
        event = {
            "kind": "EXTERNAL_MCP_DLQ_REPLAY_REQUESTED",
            "subtree_id": "root",
            "actor_slot_id": caller.slot_id,
            "payload": {
                "dispatch_id": str(target.get("dispatch_id") or target["card_id"]),
                "card_id": str(target["card_id"]),
                "connector_type": str(target.get("connector_type") or ""),
                "replayed_count": int(target.get("replayed_count") or 0),
                "requested_by": caller.user_id,
            },
        }
        self._rt.prokaryote_ecm.worm_events.append(event)
        if getattr(self._rt, "vault", None) is not None:
            self._rt.vault.append_event(
                event_kind="EXTERNAL_MCP_DLQ_REPLAY_REQUESTED",
                subtree_root_id="root",
                actor_slot_id=caller.slot_id,
                payload=event["payload"],
            )
        return {
            "queued_for_replay": True,
            "dispatch_id": str(target.get("dispatch_id") or target["card_id"]),
            "card_id": str(target["card_id"]),
            "connector_type": str(target.get("connector_type") or ""),
            "replayed_count": int(target.get("replayed_count") or 0),
        }
