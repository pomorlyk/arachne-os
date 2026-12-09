"""Layer 2 Extracellular Matrix (ECM): ATP Ledger, Pheromone Tuples, State Store & Read-Only Event Pump."""
from __future__ import annotations

from collections import defaultdict, deque
from decimal import Decimal
import threading
import time
from typing import Any, Callable, Optional

from prokaryote.schemas import normalize_decimal


class ATPLedger:
    """Thread-safe Decimal ATP budget ledger with cleanup reserve, idempotent holds, and E13 freeze."""

    def __init__(self, limit: Any = 100, cleanup_reserve: Any = 5) -> None:
        self.limit = normalize_decimal(limit) or Decimal("100")
        self.cleanup_reserve = normalize_decimal(cleanup_reserve) or Decimal("0")
        self.used = Decimal("0")
        self.frozen = False
        self.holds: dict[str, dict[str, Any]] = {}
        self.commitments: dict[str, dict[str, Any]] = {}
        self.hold_settled: dict[str, Decimal] = {}
        self.settled_by_nat: dict[str, dict[str, Any]] = {}
        self.disputes: dict[str, dict[str, Any]] = {}
        self.lock = threading.RLock()

    @property
    def free(self) -> Decimal:
        with self.lock:
            held = sum((h["amount"] for h in self.holds.values()), Decimal("0"))
            avail = self.limit - self.cleanup_reserve - self.used - held
            return avail if avail > Decimal("0") else Decimal("0")

    def reserve(self, key: str, cost: Any, *, params_sig: str = "") -> str:
        c = normalize_decimal(cost)
        if c is None or c < Decimal("0"):
            return "非法金额"
        with self.lock:
            if self.frozen:
                return "冻结"
            if key in self.holds or key in self.commitments:
                existing = self.holds.get(key) or self.commitments[key]
                if existing["amount"] == c and existing["params_sig"] == params_sig:
                    return "原承诺"
                return "冲突"
            if c > self.free:
                return "超限"
            self.holds[key] = {"amount": c, "params_sig": params_sig, "created_at": time.time()}
            self.commitments[key] = {"amount": c, "params_sig": params_sig}
            return "已预留"

    def release_hold(self, key: str, *, cleanup_cost: Any = 0) -> str:
        cc = normalize_decimal(cleanup_cost)
        if cc is None or cc < Decimal("0"):
            return "非法金额"
        with self.lock:
            if key not in self.holds:
                return "无预留"
            if cc > self.cleanup_reserve:
                return "超限"
            self.holds.pop(key)
            self.cleanup_reserve -= cc
            self.used += cc
            return "已释放"

    def settlement_step(self, hold_key: str, natural_key: str, amount: Any) -> str:
        amt = normalize_decimal(amount)
        if amt is None or amt < Decimal("0"):
            return "非法金额"
        with self.lock:
            if natural_key in self.settled_by_nat:
                prev = self.settled_by_nat[natural_key]
                if prev["amount"] == amt and prev["hold_key"] == hold_key:
                    return "重复忽略"
                self.frozen = True
                self.disputes[hold_key] = {
                    "scope": "hold",
                    "hold_key": hold_key,
                    "settled": prev["amount"],
                    "pending": [amt],
                    "delta": amt - prev["amount"],
                }
                return "待对账"

            if hold_key in self.hold_settled:
                base = self.hold_settled[hold_key]
                disp = self.disputes.setdefault(
                    hold_key,
                    {
                        "scope": "hold",
                        "hold_key": hold_key,
                        "settled": base,
                        "pending": [],
                        "delta": Decimal("0"),
                    },
                )
                disp["pending"].append(amt)
                disp["delta"] = amt - base
                self.settled_by_nat[natural_key] = {"hold_key": hold_key, "amount": amt, "status": "PENDING_RECONCILE"}
                self.frozen = True
                return "待对账"

            self.holds.pop(hold_key, None)
            self.hold_settled[hold_key] = amt
            self.used += amt
            self.settled_by_nat[natural_key] = {"hold_key": hold_key, "amount": amt, "status": "SETTLED"}
            return "已结"

    def register_external_dispute(self, dispute_key: str, *, tuple_id: str, recorded: Decimal, incoming: Decimal) -> None:
        with self.lock:
            self.frozen = True
            self.disputes[dispute_key] = {
                "scope": "receipt",
                "tuple_id": tuple_id,
                "settled": recorded,
                "pending": [incoming],
                "delta": incoming - recorded,
            }

    def resolve_dispute(
        self,
        dispute_key: str,
        settled_amount: Any,
        reviewer_id: str,
        actor_id: str,
        reviewer_role: str,
        evidence_ref: str,
        *,
        ecm: Optional[PassiveECM] = None,
    ) -> bool:
        amt = normalize_decimal(settled_amount)
        if amt is None or amt < Decimal("0"):
            return False
        if not reviewer_id.strip() or reviewer_id == actor_id or not evidence_ref.strip():
            return False
        if reviewer_role not in {"leader", "manager", "boss", "finance_reviewer"}:
            return False
        with self.lock:
            if dispute_key not in self.disputes:
                return False
            disp = self.disputes.pop(dispute_key)
            if disp["scope"] == "hold":
                old_val = self.hold_settled.get(dispute_key, Decimal("0"))
                self.used = self.used - old_val + amt
                self.hold_settled[dispute_key] = amt
                self.holds.pop(dispute_key, None)
            elif disp["scope"] == "receipt" and ecm is not None:
                tup = ecm.tuples.get(disp.get("tuple_id", ""))
                if tup is not None:
                    tup.frozen = False
            if not self.disputes:
                self.frozen = False
            return True

    def export_state(self) -> dict[str, Any]:
        with self.lock:
            return {
                "limit": str(self.limit),
                "cleanup_reserve": str(self.cleanup_reserve),
                "used": str(self.used),
                "frozen": self.frozen,
                "holds": {
                    k: {"amount": str(v["amount"]), "params_sig": v["params_sig"], "created_at": v["created_at"]}
                    for k, v in self.holds.items()
                },
                "commitments": {
                    k: {"amount": str(v["amount"]), "params_sig": v["params_sig"]}
                    for k, v in self.commitments.items()
                },
                "hold_settled": {k: str(v) for k, v in self.hold_settled.items()},
                "settled_by_nat": {
                    k: {"hold_key": v["hold_key"], "amount": str(v["amount"]), "status": v["status"]}
                    for k, v in self.settled_by_nat.items()
                },
                "disputes": {
                    k: {
                        **v,
                        "settled": str(v["settled"]),
                        "pending": [str(x) for x in v["pending"]],
                        "delta": str(v["delta"]),
                    }
                    for k, v in self.disputes.items()
                },
            }

    def restore_state(self, data: dict[str, Any]) -> None:
        with self.lock:
            self.limit = Decimal(str(data.get("limit", "100")))
            self.cleanup_reserve = Decimal(str(data.get("cleanup_reserve", "5")))
            self.used = Decimal(str(data.get("used", "0")))
            self.frozen = bool(data.get("frozen", False))
            self.holds = {
                k: {
                    "amount": Decimal(str(v["amount"])),
                    "params_sig": str(v.get("params_sig", "")),
                    "created_at": float(v.get("created_at", 0.0)),
                }
                for k, v in data.get("holds", {}).items()
            }
            self.commitments = {
                k: {"amount": Decimal(str(v["amount"])), "params_sig": str(v.get("params_sig", ""))}
                for k, v in data.get("commitments", {}).items()
            }
            self.hold_settled = {k: Decimal(str(v)) for k, v in data.get("hold_settled", {}).items()}
            self.settled_by_nat = {
                k: {
                    "hold_key": str(v["hold_key"]),
                    "amount": Decimal(str(v["amount"])),
                    "status": str(v["status"]),
                }
                for k, v in data.get("settled_by_nat", {}).items()
            }
            self.disputes = {
                k: {
                    **v,
                    "settled": Decimal(str(v["settled"])),
                    "pending": [Decimal(str(x)) for x in v.get("pending", [])],
                    "delta": Decimal(str(v["delta"])),
                }
                for k, v in data.get("disputes", {}).items()
            }


class PheromoneTuple:
    """Blackboard Stigmergy Tuple with CAS handoff/epoch fencing, dual-reader/source attestation, and quorum state."""

    def __init__(
        self,
        tuple_id: str,
        revision: str,
        owner: str,
        *,
        case_epoch: int = 1,
        landing_fence_ver: int = 1,
        state: str = "OPEN",
        invite: Optional[tuple[str, int, float]] = None,
        handoff_due: Optional[float] = None,
        accepted_at: Optional[float] = None,
        report_ok: bool = True,
        honest_pending: bool = True,
        required_sources: int = 1,
        required_readers: int = 1,
        quorum_threshold: float = 1.0,
    ) -> None:
        self.tuple_id = tuple_id
        self.revision = revision
        self.owner = owner
        self.case_epoch = case_epoch
        self.landing_fence_ver = landing_fence_ver
        self.state = state
        self.frozen = False
        self.invite = invite
        self.handoff_due = handoff_due
        self.accepted_at = accepted_at
        self.report_ok = report_ok
        self.honest_pending = honest_pending
        self.ownership_segments: list[tuple[float, float, str]] = []
        self.claims: list[tuple[str, float]] = []
        self.required_sources = max(1, int(required_sources))
        self.required_readers = max(1, int(required_readers))
        self.source_refs: list[dict[str, Any]] = []
        self.attestations: list[dict[str, Any]] = []
        self.receipts: dict[str, Decimal] = {}
        self.late_box: list[dict[str, Any]] = []
        self.quorum_votes: dict[str, dict[str, Any]] = {}
        self.quorum_weights: dict[str, float] = {}
        self.quorum_threshold = float(quorum_threshold)
        self.quorum_decision: Optional[str] = None
        self.lock = threading.RLock()

    def accept(self, candidate_cell_id: str, expected_epoch: int, *, now: Optional[float] = None) -> bool:
        ts = time.monotonic() if now is None else now
        with self.lock:
            if self.frozen or self.invite is None or self.case_epoch != expected_epoch:
                return False
            invited_cell, inv_epoch, exp = self.invite
            if candidate_cell_id != invited_cell or inv_epoch != expected_epoch or ts > exp:
                return False
            self.owner = candidate_cell_id
            self.case_epoch += 1
            self.landing_fence_ver += 1
            self.accepted_at = ts
            self.invite = None
            return True

    def escalate(
        self, expected_epoch: int, new_candidate_id: str, next_deadline: float, *, now: Optional[float] = None
    ) -> bool:
        ts = time.monotonic() if now is None else now
        with self.lock:
            if self.frozen or self.case_epoch != expected_epoch:
                return False
            if self.invite is not None and ts <= self.invite[2]:
                return False
            if self.accepted_at is not None and self.handoff_due is not None and self.accepted_at <= self.handoff_due:
                return False
            self.case_epoch += 1
            self.landing_fence_ver += 1
            self.invite = (new_candidate_id, self.case_epoch, next_deadline)
            return True

    def deposit_receipt(
        self,
        channel: str,
        receipt_id: str,
        amount: Any,
        *,
        incoming_epoch: Optional[int] = None,
        ledger: Optional[ATPLedger] = None,
    ) -> tuple[str, int]:
        amt = normalize_decimal(amount)
        if amt is None or amt < Decimal("0"):
            return ("非法金额", 0)
        key = f"{channel}:{receipt_id}"
        with self.lock:
            if key in self.receipts:
                if self.receipts[key] == amt:
                    return ("去重忽略", 0)
                self.frozen = True
                if ledger is not None:
                    ledger.register_external_dispute(
                        f"receipt:{self.tuple_id}:{key}",
                        tuple_id=self.tuple_id,
                        recorded=self.receipts[key],
                        incoming=amt,
                    )
                return ("冲突冻结", 0)
            self.receipts[key] = amt
            stale_epoch = incoming_epoch is not None and incoming_epoch != self.case_epoch
            if stale_epoch or self.state in {"CONSUMED", "CLOSED", "EXPIRED"}:
                self.late_box.append({"key": key, "amount": str(amt), "epoch": incoming_epoch})
                return ("LATE_BOXED", 0)
            return ("已记回执", 1)

    def record_attestation(
        self,
        actor_id: str,
        actor_slot_id: str,
        source_id: str,
        lineage_id: str,
        digest: str,
    ) -> None:
        with self.lock:
            entry = {
                "actor_id": actor_id,
                "actor_slot_id": actor_slot_id,
                "source_id": source_id,
                "lineage_id": lineage_id,
                "digest": digest,
            }
            if entry not in self.attestations:
                self.attestations.append(entry)
            src = {"source_id": source_id, "lineage_id": lineage_id, "digest": digest}
            if src not in self.source_refs:
                self.source_refs.append(src)

    def cast_quorum_vote(
        self,
        voter_id: str,
        approved: bool,
        *,
        weight: Optional[float] = None,
        voter_lease_id: Optional[str] = None,
        note: str = "",
    ) -> dict[str, Any]:
        with self.lock:
            w = float(self.quorum_weights.get(voter_id, 1.0) if weight is None else weight)
            self.quorum_votes[voter_id] = {
                "approved": bool(approved),
                "weight": w,
                "voter_lease_id": voter_lease_id or "",
                "note": note,
            }
            approve_weight = sum(v["weight"] for v in self.quorum_votes.values() if v["approved"])
            reject_weight = sum(v["weight"] for v in self.quorum_votes.values() if not v["approved"])
            if approve_weight >= self.quorum_threshold:
                self.quorum_decision = "APPROVED"
            elif reject_weight > max(0.0, sum(self.quorum_weights.values() or [approve_weight + reject_weight]) - self.quorum_threshold):
                self.quorum_decision = "REJECTED"
            return {
                "approve_weight": approve_weight,
                "reject_weight": reject_weight,
                "decision": self.quorum_decision,
                "vote_count": len(self.quorum_votes),
            }

    def export_state(self) -> dict[str, Any]:
        with self.lock:
            return {
                "tuple_id": self.tuple_id,
                "revision": self.revision,
                "owner": self.owner,
                "case_epoch": self.case_epoch,
                "landing_fence_ver": self.landing_fence_ver,
                "state": self.state,
                "frozen": self.frozen,
                "invite": list(self.invite) if self.invite is not None else None,
                "handoff_due": self.handoff_due,
                "accepted_at": self.accepted_at,
                "report_ok": self.report_ok,
                "honest_pending": self.honest_pending,
                "ownership_segments": [list(s) for s in self.ownership_segments],
                "claims": [list(c) for c in self.claims],
                "required_sources": self.required_sources,
                "required_readers": self.required_readers,
                "source_refs": list(self.source_refs),
                "attestations": list(self.attestations),
                "receipts": {k: str(v) for k, v in self.receipts.items()},
                "late_box": list(self.late_box),
                "quorum_votes": dict(self.quorum_votes),
                "quorum_weights": dict(self.quorum_weights),
                "quorum_threshold": self.quorum_threshold,
                "quorum_decision": self.quorum_decision,
            }

    @classmethod
    def from_state(cls, data: dict[str, Any]) -> "PheromoneTuple":
        inv = data.get("invite")
        tup = cls(
            tuple_id=data["tuple_id"],
            revision=data.get("revision", "rev1"),
            owner=data.get("owner", ""),
            case_epoch=int(data.get("case_epoch", 1)),
            landing_fence_ver=int(data.get("landing_fence_ver", 1)),
            state=str(data.get("state", "OPEN")),
            invite=(str(inv[0]), int(inv[1]), float(inv[2])) if inv else None,
            handoff_due=data.get("handoff_due"),
            accepted_at=data.get("accepted_at"),
            report_ok=bool(data.get("report_ok", True)),
            honest_pending=bool(data.get("honest_pending", True)),
            required_sources=int(data.get("required_sources", 1)),
            required_readers=int(data.get("required_readers", 1)),
            quorum_threshold=float(data.get("quorum_threshold", 1.0)),
        )
        tup.frozen = bool(data.get("frozen", False))
        tup.ownership_segments = [(float(a), float(b), str(c)) for a, b, c in data.get("ownership_segments", [])]
        tup.claims = [(str(k), float(t)) for k, t in data.get("claims", [])]
        tup.source_refs = list(data.get("source_refs", []))
        tup.attestations = list(data.get("attestations", []))
        tup.receipts = {k: Decimal(str(v)) for k, v in data.get("receipts", {}).items()}
        tup.late_box = list(data.get("late_box", []))
        tup.quorum_votes = dict(data.get("quorum_votes", {}))
        tup.quorum_weights = {k: float(v) for k, v in data.get("quorum_weights", {}).items()}
        tup.quorum_decision = data.get("quorum_decision")
        return tup


class PassiveECM:
    """Shared Passive Extracellular Matrix coordinating tuples, snapshots, fences, WORM docs, DAG topology & wakeups."""

    def __init__(self, ledger: Optional[ATPLedger] = None) -> None:
        self.snapshots: dict[str, dict[str, Any]] = {}
        self.subtree_state: dict[str, dict[str, Any]] = {}
        self.active_holders: dict[str, str] = {}
        self.landing_fence_vers: dict[str, int] = {}
        self.tuples: dict[str, PheromoneTuple] = {}
        self.ledger = ledger or ATPLedger()
        self.ingested_documents: dict[str, dict[str, Any]] = {}
        self.audit_counters: dict[str, int] = {}
        self.worm_events: list[dict[str, Any]] = []
        self.wakeup_queue: list[dict[str, Any]] = []
        self.processed_wakeups: set[str] = set()
        self.dag_edges: dict[str, list[tuple[str, str]]] = {}
        self.lock = threading.RLock()

    def grant_fence(self, lease_key: str, holder_slot_id: str) -> int:
        with self.lock:
            ver = self.landing_fence_vers.get(lease_key, 0) + 1
            self.landing_fence_vers[lease_key] = ver
            self.active_holders[lease_key] = holder_slot_id
            return ver

    def rotate_fence(self, lease_key: str) -> int:
        with self.lock:
            ver = self.landing_fence_vers.get(lease_key, 0) + 1
            self.landing_fence_vers[lease_key] = ver
            return ver

    def verify_fence(self, lease_key: str, holder_slot_id: str, fence_ver: Optional[int]) -> bool:
        with self.lock:
            if self.active_holders.get(lease_key) != holder_slot_id:
                return False
            if fence_ver is None:
                return True
            return self.landing_fence_vers.get(lease_key, 0) == fence_ver

    def register_ingested_document(
        self,
        doc_id: str,
        *,
        lineage_id: str,
        digest: str,
        source_kind: str = "upload",
        verified: bool = True,
    ) -> None:
        with self.lock:
            self.ingested_documents[doc_id] = {
                "doc_id": doc_id,
                "lineage_id": lineage_id,
                "digest": digest,
                "source_kind": source_kind,
                "verified": bool(verified),
            }

    def compute_dag_metrics(
        self, subtree_id: str, *, fallback_nodes: Optional[list[str]] = None
    ) -> tuple[int, int, int, int]:
        with self.lock:
            edges = self.dag_edges.get(subtree_id, [])
            if not edges:
                n = max(1, len(set(fallback_nodes or [subtree_id])))
                return (1, n, n, 0)
            nodes: set[str] = set()
            indeg: dict[str, int] = defaultdict(int)
            adj: dict[str, list[str]] = defaultdict(list)
            for u, v in edges:
                nodes.add(u)
                nodes.add(v)
                adj[u].append(v)
                indeg[v] += 1
                indeg.setdefault(u, 0)
            q = deque([n for n in nodes if indeg[n] == 0])
            level: dict[str, int] = {n: 1 for n in q}
            visited = 0
            while q:
                u = q.popleft()
                visited += 1
                for v in adj[u]:
                    level[v] = max(level.get(v, 1), level[u] + 1)
                    indeg[v] -= 1
                    if indeg[v] == 0:
                        q.append(v)
            if visited < len(nodes):
                return (len(nodes) + 1, len(nodes), len(nodes), len(edges))
            counts: dict[int, int] = defaultdict(int)
            for lv in level.values():
                counts[lv] += 1
            return (max(level.values()), max(counts.values()), len(nodes), len(edges))

    def enqueue_wakeup(
        self, event_type: str, target_id: str, payload: dict[str, Any], *, wakeup_id: Optional[str] = None
    ) -> dict[str, Any]:
        with self.lock:
            wid = wakeup_id or f"wkp_{len(self.wakeup_queue) + 1}_{target_id}"
            item = {
                "wakeup_id": wid,
                "event_type": event_type,
                "target_id": target_id,
                "payload": dict(payload),
                "enqueued_at": time.time(),
            }
            if all(existing["wakeup_id"] != wid for existing in self.wakeup_queue):
                self.wakeup_queue.append(item)
            return item

    def export_state(self) -> dict[str, Any]:
        with self.lock:
            return {
                "snapshots": dict(self.snapshots),
                "subtree_state": dict(self.subtree_state),
                "active_holders": dict(self.active_holders),
                "landing_fence_vers": dict(self.landing_fence_vers),
                "tuples": {k: v.export_state() for k, v in self.tuples.items()},
                "ledger": self.ledger.export_state(),
                "ingested_documents": dict(self.ingested_documents),
                "audit_counters": dict(self.audit_counters),
                "worm_events": list(self.worm_events),
                "wakeup_queue": list(self.wakeup_queue),
                "processed_wakeups": sorted(self.processed_wakeups),
                "dag_edges": {k: [list(e) for e in v] for k, v in self.dag_edges.items()},
            }

    def restore_state(self, data: dict[str, Any]) -> None:
        with self.lock:
            self.snapshots = dict(data.get("snapshots", {}))
            self.subtree_state = dict(data.get("subtree_state", {}))
            self.active_holders = {str(k): str(v) for k, v in data.get("active_holders", {}).items()}
            self.landing_fence_vers = {str(k): int(v) for k, v in data.get("landing_fence_vers", {}).items()}
            self.tuples = {k: PheromoneTuple.from_state(v) for k, v in data.get("tuples", {}).items()}
            if "ledger" in data:
                self.ledger.restore_state(data["ledger"])
            self.ingested_documents = dict(data.get("ingested_documents", {}))
            self.audit_counters = {str(k): int(v) for k, v in data.get("audit_counters", {}).items()}
            self.worm_events = list(data.get("worm_events", []))
            self.wakeup_queue = list(data.get("wakeup_queue", []))
            self.processed_wakeups = set(data.get("processed_wakeups", []))
            self.dag_edges = {
                str(k): [(str(u), str(v)) for u, v in edges] for k, edges in data.get("dag_edges", {}).items()
            }


class ReadOnlyEventPump:
    """Host read-only wakeup pump: consumes PassiveECM wakeup_queue idempotently under bounded per-tick caps."""

    def __init__(self, ecm: PassiveECM, *, max_events_per_tick: int = 8) -> None:
        self.ecm = ecm
        self.max_events_per_tick = max(1, int(max_events_per_tick))

    def tick(self, handler: Callable[[dict[str, Any]], dict[str, Any]]) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        pending = [
            item
            for item in list(self.ecm.wakeup_queue)
            if item.get("wakeup_id") not in self.ecm.processed_wakeups
        ][: self.max_events_per_tick]
        for item in pending:
            wid = str(item["wakeup_id"])
            res = handler(item)
            self.ecm.processed_wakeups.add(wid)
            results.append({"wakeup_id": wid, "target_id": item.get("target_id"), "outcome": res})
        return results
