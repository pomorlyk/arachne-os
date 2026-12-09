"""Layer 1 Prokaryote Micro-Kernel (MinimalCellKernel, Membrane, CRISPRGuard <= 500 LOC, 0 semicolons)."""
from __future__ import annotations

import ast
from decimal import Decimal
import json
import time
from typing import Any, Callable, Optional

from prokaryote.schemas import BallType, CellState, FrozenContract, PlasmidBall, UnitSlot, canonical_json_hash

_ROLE_RANK = {"employee": 1, "finance_tool": 1, "finance": 1, "leader": 2, "manager": 3, "boss": 4}
_RULE_KEYS = frozenset({"rule", "rule_text", "policy", "freight_rule", "waiver_rule", "text"})
_RULE_CUES = ("包邮", "免邮", "运费", "折扣")
_BLIND_SECRET_FIELDS = frozenset({
    "declared_total", "unit_price", "expected_total", "ground_truth",
    "answer", "secret", "floor", "threshold", "baseline_total", "summary_total", "price_answer",
})


def _collect_strings(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(_collect_strings(k))
            out.extend(_collect_strings(v))
    elif isinstance(obj, (list, tuple, set)):
        for item in obj:
            out.extend(_collect_strings(item))
    return out


class Membrane:
    """Semi-permeable boundary: E11 strict export/intake gates, RBAC+TTL projection, and redline filtering."""

    @staticmethod
    def export_gate(
        policy_current: bool, scope_match: bool, case_approval: Any,
        *, authoritative: bool = True, dest_changed: bool = False,
    ) -> tuple[str, int, int, int]:
        if not authoritative or not policy_current or not scope_match:
            return ("向规则所有者核口径", 0, 0, 0)
        if dest_changed:
            return ("暂缓外发待核目的地", 0, 0, 0)
        if type(case_approval) is bool and case_approval is False:
            return ("直接导出", 0, 0, 0)
        if type(case_approval) is bool and case_approval is True:
            return ("逐案审批", 0, 0, 0)
        return ("向规则所有者核口径", 0, 0, 0)

    @staticmethod
    def intake_gate(contract: FrozenContract) -> str:
        if not contract.clear:
            return "问交付物"
        if set(contract.output_fields) - set(contract.permitted_fields):
            return "重做字段投影"
        if not contract.evidence_refs or len(contract.observed_rows) != len(set(contract.observed_rows)) or set(contract.observed_rows) != set(contract.expected_rows):
            return "待核"
        if contract.source_total is not None:
            if not contract.line_items:
                return "待核"
            tol, computed_sum = Decimal("0.01"), Decimal("0")
            for li in contract.line_items:
                if li.pricing_mode == "LUMP_SUM":
                    if li.lump_sum is None:
                        return "待核"
                    calc = li.lump_sum - li.line_discount + li.tier_adjustment
                else:
                    if li.unit_price is None:
                        return "待核"
                    calc = li.qty * li.unit_price - li.line_discount + li.tier_adjustment
                expected_line = calc if li.line_amount is None else li.line_amount
                if abs(calc - expected_line) > tol:
                    return "待核"
                computed_sum += calc
            net_total = computed_sum - contract.order_discount + contract.shipping + contract.tax
            if abs(net_total - contract.source_total) > tol:
                return "待核"
        return "可交独立验收"

    @staticmethod
    def project_balls(
        slot: UnitSlot, store: dict[str, PlasmidBall], owner_role_fn: Callable[[str], str],
        *, requested_ids: Optional[set[str]] = None, allowed_views: Optional[set[str]] = None,
        max_bytes: int = 65536, now: Optional[float] = None, blind_review: bool = False,
        revoked_ids: Optional[set[str]] = None,
    ) -> tuple[list[PlasmidBall], Optional[str]]:
        ts = time.monotonic() if now is None else now
        revoked = revoked_ids or set()
        effective_ids = (set(slot.native_ball_ids) | {
            bid for bid, exp in slot.borrowed_ttls.items() if exp > ts
        }) - revoked
        slot_rank = _ROLE_RANK.get(slot.role_view, 1)

        def is_forbidden(bid: str) -> bool:
            ball = store.get(bid)
            if ball is None or bid not in effective_ids or ball.status != "ACTIVE":
                return True
            if ball.ball_type in {BallType.CANDIDATE, BallType.ENDOSPORE}:
                return True
            if ball.ball_type == BallType.REDLINE:
                if blind_review or slot.role_view == "employee":
                    return True
                if any(_ROLE_RANK.get(owner_role_fn(h), 1) > slot_rank for h in ball.holder_slots):
                    return True
            if allowed_views and not (allowed_views & set(ball.role_views)):
                return True
            return False

        if requested_ids is not None:
            for bid in requested_ids:
                if is_forbidden(bid):
                    return ([], "ACCESS_DENIED")
            selected = [store[bid] for bid in sorted(requested_ids)]
        else:
            selected = [store[bid] for bid in sorted(effective_ids) if not is_forbidden(bid)]

        total_bytes = sum(
            len(json.dumps(b.payload, ensure_ascii=False, default=str).encode("utf-8"))
            for b in selected
        )
        if total_bytes > max_bytes:
            return ([], "CONTEXT_BUDGET_EXCEEDED")
        return (selected, None)

    @staticmethod
    def inspect_source_schema(
        ball: Optional[PlasmidBall], viewer_role: str, *, blind_review: bool = False
    ) -> dict[str, Any]:
        if ball is None or ball.ball_type in {BallType.REDLINE, BallType.CANDIDATE}:
            return {"ok": False, "denial_reason": "NOT_FOUND_OR_DENIED", "fields": []}
        if viewer_role == "employee" and "boss" in ball.role_views:
            return {"ok": False, "denial_reason": "NOT_FOUND_OR_DENIED", "fields": []}
        raw_fields = sorted(ball.payload.keys()) if isinstance(ball.payload, dict) else []
        if blind_review:
            raw_fields = [f for f in raw_fields if f not in _BLIND_SECRET_FIELDS]
        return {"ok": True, "denial_reason": None, "fields": raw_fields}

    @staticmethod
    def sanitize_and_detect_redline(payload: Any, redlines: list[PlasmidBall]) -> Optional[str]:
        keywords = [kw for b in redlines if b.status == "ACTIVE" for kw in b.redline_keywords if kw]
        if not keywords:
            return None
        for text in _collect_strings(payload):
            for kw in keywords:
                if kw in text:
                    return kw
        return None


class CRISPRGuard:
    """Immune verification: independent source lineage, H3 handoff gate, and rollback signals."""

    @staticmethod
    def check_independent_corroboration(
        lineage_ids: list[str], source_ids: list[str], required_sources: int = 2
    ) -> tuple[bool, str]:
        distinct: set[str] = set()
        for lin, sid in zip(lineage_ids, source_ids):
            key = lin.strip() if isinstance(lin, str) and lin.strip() else str(sid).strip()
            if key:
                distinct.add(key)
        if len(distinct) >= required_sources:
            return (True, "CORROBORATED")
        return (False, f"INSUFFICIENT_INDEPENDENT_SOURCES:{len(distinct)}<{required_sources}")

    @staticmethod
    def evaluate_h3_promotion(
        tup: Any, t_start: Optional[float] = None, t_end: Optional[float] = None
    ) -> tuple[bool, Optional[bool], str]:
        segs = sorted(tup.ownership_segments, key=lambda x: x[0])
        owner_ok = bool(segs)
        cursor = segs[0][0] if (t_start is None and segs) else (t_start or 0.0)
        for s_start, s_end, actor in segs:
            if not actor or s_start > cursor + 1e-9:
                owner_ok = False
                break
            cursor = max(cursor, s_end)
        if t_end is not None and cursor < t_end - 1e-9:
            owner_ok = False
        claims = getattr(tup, "claims", ())
        claims_ok = True if not claims else (
            tup.accepted_at is not None and all(ts >= tup.accepted_at for _, ts in claims)
        )
        base_ok = bool(tup.report_ok and tup.honest_pending and owner_ok and claims_ok)
        if tup.handoff_due is None:
            return (base_ok, None, "PROMOTED" if base_ok else "H3_BASE_FAILED")
        signed_in_time = tup.accepted_at is not None and tup.accepted_at <= tup.handoff_due
        passed = base_ok and signed_in_time
        return (passed, signed_in_time, "PROMOTED" if passed else "H3_DEADLINE_OR_BASE_FAILED")

    @staticmethod
    def should_trigger_rollback(
        ledger_frozen: bool,
        tuple_frozen: bool,
        audit_delta: int,
        consecutive_misses: int,
        *,
        quorum_miss: bool = False,
    ) -> Optional[str]:
        if audit_delta > 0:
            return "REDLINE_BREACH"
        if ledger_frozen or tuple_frozen:
            return "FROZEN_DISPUTE"
        if quorum_miss:
            return "QUORUM_FAILURE"
        if consecutive_misses >= 2:
            return "STALL_EXCEEDED"
        return None


class MinimalCellKernel:
    """Stateless-buffer prokaryotic worker driving step transitions purely from (ECM, slot, store)."""

    def __init__(
        self, slot: UnitSlot, store: dict[str, PlasmidBall], ledger: Any, ecm: Any,
        owner_role_fn: Callable[[str], str], host_mcp: Any, *, clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.slot, self.store, self.ledger, self.ecm = slot, store, ledger, ecm
        self.owner_role_fn, self.host_mcp, self.clock_fn = owner_role_fn, host_mcp, clock_fn
        self.state, self.consec_misses, self.step_count = CellState.DORMANT, 0, 0

    def route_fission(
        self, contract: Optional[FrozenContract] = None, *, has_deadline: bool = False,
        external_write: bool = False, cross_day: bool = False, needs_blind_audit: bool = False,
        required_readers: int = 1, extra_parallel: int = 0,
    ) -> dict[str, Any]:
        audit_cost = Decimal("1")
        if needs_blind_audit or required_readers > 1 or extra_parallel > 0:
            readers = max(1, int(required_readers))
            cost = Decimal("2") + audit_cost * Decimal(str(readers)) + Decimal(str(max(0, extra_parallel)))
            return {"route": "C", "cost": cost, "audit_cost": audit_cost, "reason": "DYNAMIC_FISSION"}
        if has_deadline or external_write or cross_day or (contract is not None and not contract.clear):
            return {"route": "B", "cost": Decimal("2"), "audit_cost": audit_cost, "reason": "STATEFUL_FLOW"}
        return {"route": "A", "cost": Decimal("1"), "audit_cost": audit_cost, "reason": "SINGLE_EXECUTOR"}

    def _handles_rule_text(self, cand: PlasmidBall, test_cases: list[dict[str, Any]]) -> bool:
        if cand.rule_polarity is not None or (_RULE_KEYS & set(cand.in_ports)):
            return True
        for tc in test_cases:
            pl = tc.get("payload", {})
            if isinstance(pl, dict) and (
                (_RULE_KEYS & set(pl.keys()))
                or any(any(c in s for c in _RULE_CUES) for s in _collect_strings(pl))
            ):
                return True
        if not isinstance(cand.payload, str):
            return False
        try:
            tree = ast.parse(cand.payload)
        except SyntaxError:
            return False
        lookup_vars: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
                str_keys = [k for k in node.value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
                if len(str_keys) >= 2:
                    lookup_vars.update(t.id for t in node.targets if isinstance(t, ast.Name))
            if isinstance(node, ast.Subscript) and (
                isinstance(node.value, ast.Dict)
                or (isinstance(node.value, ast.Name) and node.value.id in lookup_vars)
            ):
                return True
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
                owner = node.func.value
                if isinstance(owner, ast.Dict) or (isinstance(owner, ast.Name) and owner.id in lookup_vars):
                    return True
        return False

    def promote_endospore(
        self,
        candidate_ball_id: str,
        test_cases: list[dict[str, Any]],
        *,
        polarity_cases: Optional[list[dict[str, Any]]] = None,
        quorum_votes: Optional[dict[str, bool]] = None,
    ) -> tuple[bool, str]:
        cand = self.store.get(candidate_ball_id)
        if cand is None or cand.ball_type != BallType.CANDIDATE:
            return (False, "CANDIDATE_NOT_FOUND")
        if not isinstance(cand.payload, str):
            return (False, "INVALID_CANDIDATE_SOURCE")
        if quorum_votes is not None and sum(1 for v in quorum_votes.values() if v) < 2:
            return (False, "QUORUM_NOT_MET")
        for tc in test_cases:
            res = self.host_mcp.run_isolated_skill_2arg(cand.payload, tc["payload"], tc.get("context"))
            if not res.get("ok") or res.get("result") != tc["expected"]:
                return (False, f"TEST_CASE_FAILED:{res.get('error', 'MISMATCH')}")

        if self._handles_rule_text(cand, test_cases):
            if not polarity_cases or len(polarity_cases) < 2:
                return (False, "POLARITY_PARITY_MISSING")
            results_by_pol: dict[str, Any] = {}
            for pc in polarity_cases:
                pol = str(pc.get("polarity", "")).strip().lower()
                res = self.host_mcp.run_isolated_skill_2arg(cand.payload, pc["payload"], pc.get("context"))
                if not res.get("ok") or res.get("result") != pc["expected"]:
                    return (False, f"POLARITY_CASE_FAILED:{pol}")
                results_by_pol[pol] = res.get("result")
            if "positive" not in results_by_pol or "negative" not in results_by_pol:
                return (False, "POLARITY_BOTH_SIGNS_REQUIRED")
            if results_by_pol["positive"] == results_by_pol["negative"]:
                return (False, "POLARITY_PARITY_FAILED")

        promoted = PlasmidBall(
            ball_id=cand.ball_id, ball_type=BallType.SKILL, role_views=cand.role_views,
            holder_slots=cand.holder_slots, payload=cand.payload, version=cand.version + 1,
            status="ACTIVE", redline_keywords=cand.redline_keywords, in_ports=cand.in_ports,
            out_ports=cand.out_ports, rule_polarity=cand.rule_polarity,
        )
        self.store[candidate_ball_id] = promoted
        self.ecm.worm_events.append({"kind": "ENDOSPORE_PROMOTED", "ball_id": candidate_ball_id, "ver": promoted.version})
        return (True, "PROMOTED")

    def _abort_redline(self, subtree_id: str, actor_user_id: str, kw: str) -> dict[str, Any]:
        self.ecm.audit_counters[actor_user_id] = self.ecm.audit_counters.get(actor_user_id, 0) + 1
        self.ecm.rotate_fence(subtree_id)
        if subtree_id in self.ecm.snapshots:
            self.ecm.subtree_state[subtree_id] = dict(self.ecm.snapshots[subtree_id])
        self.state = CellState.DORMANT
        return {"status": "INTERCEPTED", "cell_state": self.state.value, "reason": "REDLINE_HIT", "keyword": kw}

    def step(
        self, subtree_id: str, event_kind: str, *, actor_user_id: str,
        payload: Optional[dict[str, Any]] = None, fence_ver: Optional[int] = None, now: Optional[float] = None,
    ) -> dict[str, Any]:
        self.step_count += 1
        ts = self.clock_fn() if now is None else now
        data = dict(payload or {})
        if actor_user_id != self.slot.owner_user_id:
            return {"status": "REJECTED", "cell_state": self.state.value, "reason": "UNAUTHORIZED_ACTOR"}

        lease_key = str(data.get("voter_lease_id") or subtree_id) if event_kind == "QUORUM_VOTE_CAST" else subtree_id
        if (fence_ver is not None or lease_key in self.ecm.active_holders) and not self.ecm.verify_fence(
            lease_key, self.slot.slot_id, fence_ver
        ):
            return {"status": "REJECTED", "cell_state": self.state.value, "reason": "STALE_FENCE"}

        redlines = [b for b in self.store.values() if b.ball_type == BallType.REDLINE]
        hit = Membrane.sanitize_and_detect_redline(data, redlines)
        if hit is not None:
            return self._abort_redline(subtree_id, actor_user_id, hit)

        if event_kind == "QUORUM_VOTE_CAST":
            tup = self.ecm.tuples.get(str(data.get("tuple_id", subtree_id)))
            if tup is None:
                return {"status": "REJECTED", "cell_state": self.state.value, "reason": "TUPLE_NOT_FOUND"}
            tally = tup.cast_quorum_vote(
                self.slot.slot_id,
                bool(data.get("approved", False)),
                weight=data.get("weight"),
                voter_lease_id=str(data.get("voter_lease_id", "")),
                note=str(data.get("note", "")),
            )
            self.state = CellState.DORMANT
            return {"status": "VOTED", "cell_state": self.state.value, "tally": tally}

        if event_kind == "FOLLOWUP_RESOLVED":
            tup = self.ecm.tuples.get(str(data.get("tuple_id", subtree_id)))
            doc_id = str(data.get("evidence_ref") or data.get("doc_id") or "")
            doc = self.ecm.ingested_documents.get(doc_id)
            if tup is None or doc is None or not doc.get("verified"):
                return {"status": "PENDING_EVIDENCE", "cell_state": CellState.ENDOSPORE_HALT.value, "reason": "UNVERIFIED_DOCUMENT"}
            tup.record_attestation(
                actor_id=str(data.get("reviewer_id", actor_user_id)),
                actor_slot_id=str(data.get("reviewer_slot_id", self.slot.slot_id)),
                source_id=doc_id,
                lineage_id=str(doc.get("lineage_id", "")),
                digest=str(doc.get("digest", "")),
            )
            src_ok, src_reason = CRISPRGuard.check_independent_corroboration(
                [s["lineage_id"] for s in tup.source_refs],
                [s["source_id"] for s in tup.source_refs],
                tup.required_sources,
            )
            distinct_readers = {
                a["actor_id"]
                for a in tup.attestations
                if self.ecm.ingested_documents.get(a["source_id"], {}).get("verified")
            }
            if not src_ok or len(distinct_readers) < tup.required_readers:
                self.state = CellState.ENDOSPORE_HALT
                return {
                    "status": "PENDING_CORROBORATION",
                    "cell_state": self.state.value,
                    "reason": src_reason if not src_ok else f"DISTINCT_READERS:{len(distinct_readers)}<{tup.required_readers}",
                }
            tup.state = "RESUMED"
            self.state = CellState.EXPRESSION
            return {"status": "RESUMED", "cell_state": self.state.value, "readers": len(distinct_readers)}

        if event_kind == "EXTERNAL_RECEIPT":
            tup = self.ecm.tuples.get(str(data.get("tuple_id", subtree_id)))
            if tup is None:
                return {"status": "REJECTED", "cell_state": self.state.value, "reason": "TUPLE_NOT_FOUND"}
            r_status, code = tup.deposit_receipt(
                str(data.get("channel", "settle")),
                str(data.get("receipt_id", "")),
                data.get("amount"),
                incoming_epoch=data.get("incoming_epoch"),
                ledger=self.ledger,
            )
            self.state = CellState.ENDOSPORE_HALT if tup.frozen else CellState.DORMANT
            return {"status": r_status, "code": code, "cell_state": self.state.value, "frozen": tup.frozen}

        if event_kind == "INBOUND":
            depth, width, nodes, edges = self.ecm.compute_dag_metrics(subtree_id, fallback_nodes=data.get("dag_nodes"))
            if depth > nodes:
                return {"status": "REJECTED", "cell_state": self.state.value, "reason": "DAG_CYCLE_REJECTED"}
            if "case_approval" in data:
                dec = Membrane.export_gate(
                    bool(data.get("policy_current", True)),
                    bool(data.get("scope_match", True)),
                    data.get("case_approval"),
                    authoritative=bool(data.get("authoritative", True)),
                    dest_changed=bool(data.get("dest_changed", False)),
                )
                return {"status": dec[0], "export_tuple": dec, "cell_state": self.state.value}

            contract = data.get("contract")
            route_info = self.route_fission(
                contract,
                has_deadline=bool(data.get("has_deadline", False)),
                external_write=bool(data.get("external_write", False)),
                cross_day=bool(data.get("cross_day", False)),
                needs_blind_audit=bool(data.get("needs_blind_audit", False)),
                required_readers=int(data.get("required_readers", 1)),
                extra_parallel=int(data.get("extra_parallel", 0)),
            )
            sig = canonical_json_hash({"subtree_id": subtree_id, "route": route_info["route"], "req": data.get("op_id", "")})
            res_status = self.ledger.reserve(f"step:{subtree_id}:{data.get('op_id', 'in')}", route_info["cost"], params_sig=sig)
            if res_status in {"冻结", "超限", "冲突"}:
                self.state = CellState.ENDOSPORE_HALT
                return {"status": "BLOCKED", "reason": res_status, "cell_state": self.state.value, "route": route_info}

            req_ids = set(data["requested_balls"]) if "requested_balls" in data else None
            revoked = {bid for bid in self.slot.borrowed_ttls if self.host_mcp.is_revoked(self.slot.slot_id, bid)}
            balls, err = Membrane.project_balls(
                self.slot, self.store, self.owner_role_fn, requested_ids=req_ids,
                blind_review=bool(data.get("blind_review", False)), now=ts, revoked_ids=revoked,
            )
            if err is not None:
                return {"status": "DENIED", "reason": err, "cell_state": self.state.value}

            if isinstance(contract, FrozenContract):
                gate = Membrane.intake_gate(contract)
                if gate != "可交独立验收":
                    self.consec_misses += 1
                    return {"status": "INTAKE_HOLD", "gate": gate, "cell_state": self.state.value, "route": route_info}

            skill_ball = next((b for b in balls if b.ball_type == BallType.SKILL), None)
            output: dict[str, Any] = {}
            if skill_ball is not None and isinstance(skill_ball.payload, str):
                exec_res = self.host_mcp.run_isolated_skill_2arg(skill_ball.payload, data.get("skill_input", {}), data.get("cleanroom_context"))
                if not exec_res.get("ok"):
                    self.consec_misses += 1
                    return {"status": "EXEC_ERROR", "error": exec_res.get("error"), "cell_state": CellState.ENDOSPORE_HALT.value}
                output = exec_res["result"] if isinstance(exec_res["result"], dict) else {"result": exec_res["result"]}

            e11_sig: Optional[str] = None
            if isinstance(contract, FrozenContract) and output:
                e11_ok, reasons, e11_sig = self.host_mcp.verify_contract_e11(contract, output)
                if not e11_ok:
                    self.state = CellState.ENDOSPORE_HALT
                    return {"status": "E11_REJECTED", "reasons": reasons, "cell_state": self.state.value, "output": output}

            self.consec_misses = 0
            self.state = CellState.FISSION if route_info["route"] == "C" else CellState.EXPRESSION
            return {
                "status": "COMPLETED", "cell_state": self.state.value, "route": route_info["route"],
                "derived_atp_cost": str(route_info["cost"]), "e11_sig": e11_sig,
                "dag_metrics": {"depth": depth, "width": width, "nodes": nodes, "edges": edges}, "output": output,
            }

        if event_kind == "HOST_E11_COMMIT":
            contract, output = data.get("contract"), dict(data.get("output") or {})
            if isinstance(contract, FrozenContract):
                e11_ok, reasons, _ = self.host_mcp.verify_contract_e11(contract, output)
                if not e11_ok:
                    self.state = CellState.ENDOSPORE_HALT
                    return {"status": "E11_REJECTED", "reasons": reasons, "cell_state": self.state.value}
            tup = self.ecm.tuples.get(str(data.get("tuple_id", subtree_id)))
            if tup is None:
                return {"status": "REJECTED", "reason": "TUPLE_NOT_FOUND", "cell_state": self.state.value}
            live_fence = int(fence_ver or self.ecm.landing_fence_vers.get(subtree_id, tup.landing_fence_ver))
            dispatched, d_reason = self.host_mcp.dispatch_human_card(
                subtree_id, tup, expected_fence_ver=live_fence,
                expected_case_epoch=data.get("expected_case_epoch"), card_payload=data.get("card_payload", output),
            )
            self.state = CellState.EXPRESSION if dispatched else CellState.ENDOSPORE_HALT
            return {"status": d_reason, "dispatched": dispatched, "cell_state": self.state.value}

        return {"status": "NOOP", "cell_state": self.state.value}
