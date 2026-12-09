"""Layer 3 Host Boundary: E11 Contract Verification, Dual-Fence Card Dispatch, Capability Leases & Isolated 2-Arg Runner."""
from __future__ import annotations

import ast
from decimal import Decimal
import hmac
import hashlib
import inspect
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
from typing import Any, Optional

from prokaryote.passive_ecm import PassiveECM, PheromoneTuple
from prokaryote.schemas import FrozenContract, UnitSlot, canonical_json_hash, normalize_decimal

_TOTAL_FIELD_NAMES = frozenset({"total", "payable", "amount", "payable_amount", "net_total", "grand_total", "sum"})


def _is_total_field(name: str) -> bool:
    low = name.strip().lower()
    return low in _TOTAL_FIELD_NAMES or low.endswith(("_total", "_amount", "_payable"))


class HostCleanroomAndE11MCP:
    """Host-owned enforcement MCP holding the private HMAC key, capability revocation table, and isolated runner."""

    def __init__(self, ecm: PassiveECM, *, hmac_secret: Optional[bytes] = None) -> None:
        self.ecm = ecm
        self._hmac_secret = hmac_secret or secrets.token_bytes(32)
        self.revoked_leases: dict[str, dict[str, Any]] = {}
        self.dispatched_cards: list[dict[str, Any]] = []

    def sign_receipt(self, payload: dict[str, Any]) -> str:
        digest = canonical_json_hash(payload)
        return hmac.new(self._hmac_secret, digest.encode("utf-8"), hashlib.sha256).hexdigest()

    def verify_hmac(self, payload: dict[str, Any], signature: str) -> bool:
        expected = self.sign_receipt(payload)
        return hmac.compare_digest(expected, str(signature))

    def verify_contract_e11(
        self, contract: FrozenContract, candidate_output: dict[str, Any]
    ) -> tuple[bool, list[str], Optional[str]]:
        from prokaryote.cell_kernel import Membrane

        reasons: list[str] = []
        gate = Membrane.intake_gate(contract)
        if gate != "可交独立验收":
            reasons.append(f"INTAKE_GATE:{gate}")

        extra_fields = set(candidate_output.keys()) - set(contract.permitted_fields)
        if extra_fields:
            reasons.append(f"FORBIDDEN_OUTPUT_FIELDS:{sorted(extra_fields)}")

        if contract.source_total is not None:
            keys_to_check = (set(contract.output_fields) | set(candidate_output.keys()))
            for key in sorted(keys_to_check):
                if key not in candidate_output or not _is_total_field(key):
                    continue
                val = normalize_decimal(candidate_output[key])
                if val is None or abs(val - contract.source_total) > Decimal("0.01"):
                    reasons.append(f"TOTAL_MISMATCH:{key}")

        if reasons:
            return (False, reasons, None)

        receipt = {
            "case_epoch": contract.case_epoch,
            "currency": contract.currency,
            "output": candidate_output,
            "source_total": str(contract.source_total) if contract.source_total is not None else None,
            "source_lineage_id": contract.source_lineage_id,
        }
        return (True, [], self.sign_receipt(receipt))

    def dispatch_human_card(
        self,
        subtree_id: str,
        tup: PheromoneTuple,
        *,
        expected_fence_ver: int,
        expected_case_epoch: Optional[int] = None,
        card_payload: dict[str, Any],
    ) -> tuple[bool, str]:
        if tup.frozen:
            return (False, "TUPLE_FROZEN")
        live_fence = self.ecm.landing_fence_vers.get(subtree_id, tup.landing_fence_ver)
        if expected_fence_ver != live_fence:
            return (False, "STALE_FENCE")
        if expected_case_epoch is not None and expected_case_epoch != tup.case_epoch:
            return (False, "STALE_CASE_EPOCH")
        card = {
            "subtree_id": subtree_id,
            "tuple_id": tup.tuple_id,
            "case_epoch": tup.case_epoch,
            "fence_ver": live_fence,
            "payload": dict(card_payload),
            "sig": self.sign_receipt({"subtree_id": subtree_id, "case_epoch": tup.case_epoch, "fence_ver": live_fence}),
        }
        self.dispatched_cards.append(card)
        self.ecm.worm_events.append({"kind": "HUMAN_CARD_DISPATCHED", **card})
        return (True, "DISPATCHED")

    def grant_scoped_capability(
        self,
        slot: UnitSlot,
        ball_id: str,
        ttl_seconds: float,
        *,
        issuer_role: str,
        now: Optional[float] = None,
    ) -> bool:
        if issuer_role not in {"leader", "manager", "boss"}:
            return False
        if ttl_seconds <= 0 or ttl_seconds > 86400:
            return False
        rev_key = f"{slot.slot_id}:{ball_id}"
        self.revoked_leases.pop(rev_key, None)
        ts = time.monotonic() if now is None else now
        slot.borrowed_ttls[ball_id] = ts + float(ttl_seconds)
        return True

    def revoke_lease(self, slot: UnitSlot, ball_id: Optional[str] = None) -> None:
        slot.epoch_ver += 1
        if ball_id is None:
            for bid in list(slot.borrowed_ttls.keys()):
                self.revoked_leases[f"{slot.slot_id}:{bid}"] = {"slot_id": slot.slot_id, "ball_id": bid, "revoked_at": time.time()}
            slot.borrowed_ttls.clear()
        else:
            slot.borrowed_ttls.pop(ball_id, None)
            self.revoked_leases[f"{slot.slot_id}:{ball_id}"] = {"slot_id": slot.slot_id, "ball_id": ball_id, "revoked_at": time.time()}

    def is_revoked(self, slot_id: str, ball_id: str) -> bool:
        return f"{slot_id}:{ball_id}" in self.revoked_leases

    def export_revocations(self) -> list[dict[str, Any]]:
        return list(self.revoked_leases.values())

    def restore_revocations(self, items: list[dict[str, Any]]) -> None:
        self.revoked_leases = {
            f"{it['slot_id']}:{it['ball_id']}": dict(it)
            for it in items
            if isinstance(it, dict) and it.get("slot_id") and it.get("ball_id")
        }

    def run_isolated_skill_2arg(
        self,
        code: str,
        payload: dict[str, Any],
        cleanroom_context: Optional[dict[str, Any]] = None,
        *,
        timeout_s: float = 2.0,
    ) -> dict[str, Any]:
        try:
            ast.parse(code)
        except SyntaxError as exc:
            return {"ok": False, "error": f"SYNTAX_ERROR:{exc.msg}"}

        try:
            from swarm.evolution_arena import sandbox_ast_guard

            violations = sandbox_ast_guard(code)
            if violations:
                return {"ok": False, "error": f"AST_BLOCKED:{violations[0]}"}
        except ImportError:
            pass

        ctx_obj = dict(cleanroom_context or {})
        runner_src = """
import importlib.util, inspect, json, sys, tracemalloc
spec = importlib.util.spec_from_file_location("cell_skill", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
req = json.loads(sys.stdin.read())
fn = getattr(mod, "execute_skill", None)
if fn is None:
    print(json.dumps({"ok": False, "error": "MISSING_EXECUTE_SKILL"}))
    sys.exit(0)
sig = inspect.signature(fn)
params = list(sig.parameters.values())
takes_two = len(params) >= 2 or any(p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD) for p in params)
tracemalloc.start()
try:
    res = fn(req["payload"], req["context"]) if takes_two else fn(req["payload"])
    cur, peak = tracemalloc.get_traced_memory()
    print(json.dumps({"ok": True, "result": res, "peak_bytes": peak}, ensure_ascii=False, default=str))
except Exception as exc:
    print(json.dumps({"ok": False, "error": f"{type(exc).__name__}:{exc}"}, ensure_ascii=False))
"""
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        with tempfile.TemporaryDirectory(prefix="arachne_cell_") as tmpdir:
            tmp = Path(tmpdir)
            skill_file = tmp / "skill.py"
            runner_file = tmp / "runner.py"
            skill_file.write_text(code, encoding="utf-8")
            runner_file.write_text(runner_src, encoding="utf-8")
            try:
                proc = subprocess.run(
                    [sys.executable, "-I", str(runner_file), str(skill_file)],
                    input=json.dumps({"payload": payload, "context": ctx_obj}, ensure_ascii=False, default=str),
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    env=env,
                    cwd=tmpdir,
                )
            except subprocess.TimeoutExpired:
                return {"ok": False, "error": "TIMEOUT"}
            if proc.returncode != 0:
                return {"ok": False, "error": f"SUBPROCESS_EXIT_{proc.returncode}:{(proc.stderr or '').strip()[:200]}"}
            lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
            if not lines:
                return {"ok": False, "error": "EMPTY_OUTPUT"}
            return json.loads(lines[-1])
