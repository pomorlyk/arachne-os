from __future__ import annotations

import asyncio
import copy
import hashlib
import ast
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import uuid
from typing import Any

from config import ArachneSettings
from core.auth_custody import AuthAndCustodyService
from core.blackbox_vault import BlackBoxVault
from core.claim_gate import decide_claim, digest_ref
from core.containers import ContainerRegistry
from core.llm_gateway import (
    LLMGateway,
    UnresolvedSkillRule,
    _skill_input_fields,
    extract_skill_io_contract,
    parse_tiered_freight_rule,
)
from core.particles import ParticleEngine
from core.schemas import (
    ArenaReport as BaseArenaReport,
    ArenaSampleResult,
    ExtractedBallCandidate,
)
from core.skill_contracts import (
    GENERIC_PORT_FIELDS,
    indicates_skill_failure,
    numeric_port_type,
    valid_port_value,
)
from swarm.pulse_bus import PulseBus
from swarm.scoring_engine import ScoringEngine

class ArenaReport(BaseArenaReport):
    source_hash: str = ""
    candidate_status: str = "REJECTED"
    validation_status: str = "UNVALIDATED"
    evidence_provenance: dict[str, Any] = {}
    publication_decision: dict[str, Any] | None = None


ALLOWED_STDLIB_MODULES = frozenset(
    {
        "math",
        "json",
        "re",
        "datetime",
        "decimal",
        "collections",
        "statistics",
    }
)

FORBIDDEN_BUILTIN_CALLS = frozenset(
    {
        "eval",
        "exec",
        "open",
        "compile",
        "__import__",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "dir",
        "breakpoint",
        "input",
        "memoryview",
        "help",
    }
)

_CURRENCY_CLEAN_RE = re.compile(r"[¥￥$元RMBrmb,\s]")


class SandboxSecurityViolation(Exception):
    def __init__(self, violations: list[str]) -> None:
        self.violations = violations
        super().__init__("; ".join(violations))


def sandbox_ast_guard(source_code: str) -> list[str]:
    """
    第一层安全防线：AST 静态语法树白名单审查。
    1. 仅放行 ALLOWED_STDLIB_MODULES 中的纯计算标准库；
    2. 严禁调用 eval/exec/open/__import__/getattr 等危险内置函数；
    3. 严禁访问任何以 '__' 开头的双下划线魔术属性（彻底阻断 Python 对象原型链逃逸）；
    4. 强制要求定义顶层函数 execute_skill(payload)。
    """
    violations: list[str] = []
    try:
        tree = ast.parse(source_code)
    except SyntaxError as exc:
        raise SandboxSecurityViolation([f"Python 语法解析失败: {exc}"]) from exc

    has_entry_fn = False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "execute_skill":
            has_entry_fn = True

        elif isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if root_mod not in ALLOWED_STDLIB_MODULES:
                    violations.append(f"禁止导入非白名单模块: '{alias.name}'")

        elif isinstance(node, ast.ImportFrom):
            root_mod = (node.module or "").split(".")[0]
            if root_mod not in ALLOWED_STDLIB_MODULES:
                violations.append(f"禁止从非白名单模块导入: '{node.module}'")

        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") or node.attr.endswith("__"):
                violations.append(f"禁止访问双下划线魔术属性: '{node.attr}'（防沙箱逃逸拦截）")

        elif isinstance(node, ast.Name):
            if node.id.startswith("__") and node.id.endswith("__"):
                violations.append(f"禁止引用双下划线内置标识符: '{node.id}'")

        elif isinstance(node, ast.Subscript):
            for sub in ast.walk(node.slice):
                if (
                    isinstance(sub, ast.Constant)
                    and isinstance(sub.value, str)
                    and (sub.value.startswith("__") or sub.value.endswith("__"))
                ):
                    violations.append(f"禁止通过下标访问双下划线键: '{sub.value}'（防沙箱逃逸拦截）")

        elif isinstance(node, ast.BinOp):
            for operand in (node.left, node.right):
                if isinstance(operand, (ast.Compare, ast.BoolOp)) or (
                    isinstance(operand, ast.Constant) and type(operand.value) is bool
                ):
                    violations.append("禁止在算术二元运算中混用布尔值或比较表达式（防隐式布尔乘数旁路）")

        elif isinstance(node, ast.UnaryOp):
            if isinstance(node.op, (ast.UAdd, ast.USub)) and (
                isinstance(node.operand, (ast.Compare, ast.BoolOp))
                or (isinstance(node.operand, ast.Constant) and type(node.operand.value) is bool)
            ):
                violations.append("禁止对布尔值或比较表达式执行一元算术运算")

        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_BUILTIN_CALLS:
                violations.append(f"禁止调用高危内置函数: '{node.func.id}()'")
            elif (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in FORBIDDEN_BUILTIN_CALLS
            ):
                violations.append(f"禁止调用高危属性方法: '.{node.func.attr}()'")

    if not has_entry_fn:
        violations.append(
            "缺失强制标准入口函数定义: def execute_skill(payload: dict) -> dict"
        )

    if violations:
        raise SandboxSecurityViolation(violations)
    return []


def _has_meaningful_expected_output(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return any(_has_meaningful_expected_output(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_meaningful_expected_output(item) for item in value)
    return isinstance(value, (bool, int, float, Decimal))


class NormalizedResultComparator:
    """
    结构化与数值归一化比对器（解决历史手工流水带货币符号/单位导致格式误杀问题）。
    例如标准答案 "18.00元" / "¥18" 与函数输出 {"status": "ok", "result": 18.0} 精确等价判定。
    """

    @staticmethod
    def _extract_core_value(val: Any) -> Any:
        if isinstance(val, dict):
            if "result" in val:
                return NormalizedResultComparator._extract_core_value(val["result"])
            for k in ("fee", "shipping_fee", "amount", "value", "total"):
                if k in val:
                    return val[k]
        return val

    @staticmethod
    def _try_decimal(val: Any) -> Decimal | None:
        if isinstance(val, bool):
            return None
        if isinstance(val, (int, float, Decimal)):
            try:
                return Decimal(str(val))
            except InvalidOperation:
                return None
        if isinstance(val, str):
            stripped = _CURRENCY_CLEAN_RE.sub("", val.strip())
            if not stripped:
                return None
            try:
                return Decimal(stripped)
            except InvalidOperation:
                return None
        return None

    @classmethod
    def is_equivalent(
        cls, expected: Any, actual_envelope: Any, tolerance: Decimal = Decimal("0.01")
    ) -> bool:
        def finite(value: Any) -> bool:
            if isinstance(value, (float, Decimal)):
                return Decimal(str(value)).is_finite()
            if isinstance(value, dict):
                return all(finite(v) for v in value.values())
            if isinstance(value, (list, tuple)):
                return all(finite(v) for v in value)
            return True

        if not finite(expected) or not finite(actual_envelope):
            return False
        if isinstance(expected, dict):
            if not expected:
                return actual_envelope == {} and isinstance(actual_envelope, dict)
            return isinstance(actual_envelope, dict) and all(
                key in actual_envelope
                and cls.is_equivalent(value, actual_envelope[key], tolerance)
                for key, value in expected.items()
            )
        if isinstance(expected, (list, tuple)):
            return (
                isinstance(actual_envelope, (list, tuple))
                and len(expected) == len(actual_envelope)
                and all(
                    cls.is_equivalent(e, a, tolerance)
                    for e, a in zip(expected, actual_envelope)
                )
            )
        core_exp = cls._extract_core_value(expected)
        core_act = cls._extract_core_value(actual_envelope)

        dec_exp = cls._try_decimal(core_exp)
        dec_act = cls._try_decimal(core_act)
        if dec_exp is not None and dec_act is not None:
            return (
                dec_exp.is_finite()
                and dec_act.is_finite()
                and abs(dec_exp - dec_act) <= tolerance
            )

        return str(core_exp).strip() == str(core_act).strip()


_SUBPROCESS_RUNNER_HARNESS = """
import importlib.util
import inspect
import json
import os
import sys
import tracemalloc

script_path = sys.argv[1]
max_mem_mb = int(sys.argv[2]) if len(sys.argv) > 2 else 256
cpu_limit_sec = int(sys.argv[3]) if len(sys.argv) > 3 else 4
max_mem_bytes = max(32, max_mem_mb) * 1024 * 1024

sys.setrecursionlimit(200)

try:
    import resource

    try:
        soft_cpu, hard_cpu = resource.getrlimit(resource.RLIMIT_CPU)
        new_cpu = cpu_limit_sec if hard_cpu == resource.RLIM_INFINITY else min(cpu_limit_sec, hard_cpu)
        resource.setrlimit(resource.RLIMIT_CPU, (new_cpu, new_cpu))
    except (ValueError, OSError, AttributeError):
        pass
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))
    except (ValueError, OSError, AttributeError):
        pass
    try:
        soft_nf, hard_nf = resource.getrlimit(resource.RLIMIT_NOFILE)
        cap_nf = 64 if hard_nf == resource.RLIM_INFINITY else min(64, hard_nf)
        if cap_nf >= 16:
            resource.setrlimit(resource.RLIMIT_NOFILE, (cap_nf, cap_nf))
    except (ValueError, OSError, AttributeError):
        pass
    for r_name in ("RLIMIT_AS", "RLIMIT_DATA"):
        r_const = getattr(resource, r_name, None)
        if r_const is not None:
            try:
                _s, _h = resource.getrlimit(r_const)
                lim = max_mem_bytes if _h == resource.RLIM_INFINITY else min(max_mem_bytes, _h)
                resource.setrlimit(r_const, (lim, lim))
            except (ValueError, OSError, AttributeError):
                pass
except Exception:
    pass

raw_stdin = json.loads(sys.stdin.read())
if isinstance(raw_stdin, dict) and "cases" in raw_stdin:
    cases = raw_stdin["cases"]
    contexts = raw_stdin.get("contexts") or [None] * len(cases)
else:
    cases = raw_stdin
    contexts = [None] * len(cases)

spec = importlib.util.spec_from_file_location("candidate_skill", script_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
sig_params = list(inspect.signature(mod.execute_skill).parameters.values())
takes_ctx = len(sig_params) >= 2 or any(
    p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
    for p in sig_params
)

outputs = []
tracemalloc.start()
for idx, payload in enumerate(cases):
    ctx = contexts[idx] if idx < len(contexts) else None
    try:
        res = mod.execute_skill(payload, {} if ctx is None else ctx) if takes_ctx else mod.execute_skill(payload)
        _, peak_bytes = tracemalloc.get_traced_memory()
        if peak_bytes > max_mem_bytes:
            raise MemoryError(
                f"Sandbox memory limit exceeded: {peak_bytes // (1024 * 1024)}MB > {max_mem_mb}MB"
            )
        outputs.append({
            "ok": True,
            "output": res,
            "env_keys_leaked": [k for k in os.environ.keys() if "API_KEY" in k or "SECRET" in k],
        })
    except BaseException as exc:
        if isinstance(exc, KeyboardInterrupt):
            raise
        outputs.append({"ok": False, "output": None, "error": f"{type(exc).__name__}: {exc}", "env_keys_leaked": []})

sys.stdout.write(json.dumps(outputs, ensure_ascii=False))
"""


def run_skill_in_isolated_subprocess(
    script_path: Path,
    sandbox_dir: Path,
    input_payloads: list[dict[str, Any]],
    timeout_seconds: float = 3.0,
    max_memory_mb: int = 256,
    max_output_bytes: int = 65536,
    context_snapshots: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """
    第二层安全防线：使用 python -I 隔离模式 + 净空环境变量 + OS 资源配额 (rlimit / killpg / 输出上限)
    在 sandbox_workspace 子进程执行，彻底隔绝宿主机 .env 密钥并拦截死循环/内存炸弹/输出泛洪。
    """
    clean_env = {
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    cpu_cap = max(1, int(timeout_seconds) + 1)
    cmd = [
        sys.executable,
        "-I",
        "-c",
        _SUBPROCESS_RUNNER_HARNESS,
        str(script_path.resolve()),
        str(max_memory_mb),
        str(cpu_cap),
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(sandbox_dir.resolve()),
        env=clean_env,
        start_new_session=True,
    )
    stdin_obj = (
        {"cases": input_payloads, "contexts": context_snapshots}
        if context_snapshots is not None
        else input_payloads
    )
    in_bytes = json.dumps(stdin_obj, ensure_ascii=False, default=str).encode("utf-8")
    try:
        stdout_bytes, stderr_bytes = proc.communicate(
            input=in_bytes, timeout=timeout_seconds
        )
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass
        raise TimeoutError(
            f"Sandbox subprocess exceeded timeout ({timeout_seconds}s) and process group was killed"
        ) from exc

    if len(stdout_bytes) > max_output_bytes:
        raise RuntimeError(
            f"Sandbox stdout ({len(stdout_bytes)} bytes) exceeded max_output_bytes ({max_output_bytes})"
        )
    if proc.returncode != 0:
        err_text = stderr_bytes.decode("utf-8", errors="replace").strip()[:500]
        raise RuntimeError(
            f"Sandbox subprocess exited with code {proc.returncode}: {err_text}"
        )
    out_text = stdout_bytes.decode("utf-8", errors="replace")
    return list(json.loads(out_text))


_CLEANROOM_BLIND_SECRET_KEYS = frozenset({
    "declared_total",
    "unit_price",
    "expected_total",
    "ground_truth",
    "answer",
    "secret",
    "floor",
    "threshold",
    "baseline_total",
    "summary_total",
    "price_answer",
})


def _strip_blind_keys(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_blind_keys(v)
            for k, v in obj.items()
            if str(k).strip().lower() not in _CLEANROOM_BLIND_SECRET_KEYS
        }
    if isinstance(obj, list):
        return [_strip_blind_keys(v) for v in obj]
    return obj


def build_cleanroom_readonly_context(
    balls: list[Any] | dict[str, Any],
    *,
    slot_id: str = "",
    role_view: str = "employee",
    native_ball_ids: set[str] | None = None,
    borrowed_ttls: dict[str, float] | None = None,
    requested_ids: set[str] | None = None,
    allowed_views: set[str] | None = None,
    blind_review: bool = False,
    max_bytes: int = 65536,
    now: float | None = None,
) -> dict[str, Any]:
    """Build a bounded (<64KB), lease/RBAC-filtered, read-only cleanroom snapshot without REDLINE or CANDIDATE balls."""
    from time import monotonic as _monotonic

    ts = _monotonic() if now is None else now
    ball_map: dict[str, Any] = (
        dict(balls)
        if isinstance(balls, dict)
        else {str(getattr(b, "ball_id", b.get("ball_id") if isinstance(b, dict) else idx)): b for idx, b in enumerate(balls)}
    )
    enforce_lease = native_ball_ids is not None or borrowed_ttls is not None
    active_ttl_ids = {bid for bid, exp in (borrowed_ttls or {}).items() if exp > ts}
    effective_ids = (set(native_ball_ids or set()) | active_ttl_ids) if enforce_lease else set(ball_map.keys())

    def _ball_field(b: Any, name: str, default: Any = None) -> Any:
        if isinstance(b, dict):
            return b.get(name, default)
        return getattr(b, name, default)

    def _ball_type_str(b: Any) -> str:
        raw = _ball_field(b, "ball_type", "")
        return raw.value if hasattr(raw, "value") else str(raw)

    def _is_forbidden(bid: str) -> bool:
        b = ball_map.get(bid)
        if b is None or bid not in effective_ids:
            return True
        btype = _ball_type_str(b).upper()
        status = str(_ball_field(b, "status", "ACTIVE")).upper()
        if status != "ACTIVE" or btype in {"REDLINE", "CANDIDATE", "ENDOSPORE"}:
            return True
        views = set(_ball_field(b, "role_views", None) or _ball_field(b, "domain_tags", ()) or ())
        if allowed_views and views and not (allowed_views & views):
            return True
        return False

    if requested_ids is not None:
        for bid in requested_ids:
            if _is_forbidden(bid):
                raise PermissionError("ACCESS_DENIED")
        selected_ids = sorted(requested_ids)
    else:
        selected_ids = [bid for bid in sorted(effective_ids) if not _is_forbidden(bid)]

    projected: dict[str, Any] = {}
    for bid in selected_ids:
        b = ball_map[bid]
        payload = _ball_field(b, "payload", None)
        if payload is None:
            if _ball_field(b, "content", None) is not None:
                payload = {
                    "title": _ball_field(b, "title", ""),
                    "content": _ball_field(b, "content", ""),
                    "domain_tags": list(_ball_field(b, "domain_tags", ()) or ()),
                }
            else:
                payload = {}
        if blind_review:
            payload = _strip_blind_keys(payload)
        projected[bid] = {
            "ball_id": bid,
            "ball_type": _ball_type_str(b),
            "version": int(_ball_field(b, "version", 1) or 1),
            "payload": payload,
        }

    ctx = {
        "slot_id": slot_id,
        "role_view": role_view,
        "blind_review": blind_review,
        "balls": projected,
    }
    encoded_bytes = len(json.dumps(ctx, ensure_ascii=False, default=str).encode("utf-8"))
    if encoded_bytes > max_bytes:
        raise ValueError("CONTEXT_BUDGET_EXCEEDED")
    ctx["total_bytes"] = encoded_bytes
    return ctx


def build_runtime_skill_context(
    particles: Any,
    containers: Any,
    slot_id: str,
    *,
    requirements: dict[str, Any] | None = None,
    tickets: list[Any] | None = None,
    blind_review: bool = False,
    max_bytes: int = 65536,
) -> dict[str, Any]:
    """Project declarative read-only business context views into an isolated <=64KB sandbox snapshot."""
    import csv
    import io
    from core.llm_gateway import ALLOWED_CLEANROOM_VIEWS

    reqs = dict(requirements or {})
    raw_views = list(reqs.get("views") or [])
    for v in raw_views:
        if v not in ALLOWED_CLEANROOM_VIEWS:
            raise ValueError(f"Unsupported cleanroom data view: {v}")
    effective_cap = min(int(reqs.get("max_bytes", max_bytes) or max_bytes), max_bytes)

    slot = containers.get_slot(slot_id)
    effective_ids = containers.get_effective_ball_ids(slot_id)
    accessible = [
        b for b in particles.get_accessible_balls(slot_id, effective_ids)
        if getattr(b, "ball_type", "") != "REDLINE" and getattr(b, "status", "ACTIVE") == "ACTIVE"
    ]
    data_balls = [b for b in accessible if getattr(b, "ball_type", "") == "DATA"]

    views_out: dict[str, Any] = {}
    if "slot_data_balls" in raw_views:
        views_out["slot_data_balls"] = build_cleanroom_readonly_context(
            data_balls, slot_id=slot.slot_id, role_view="employee", blind_review=blind_review, max_bytes=effective_cap
        )["balls"]

    if "inventory_summary" in raw_views:
        inv_rows: list[dict[str, Any]] = []
        for b in data_balls:
            content = str(getattr(b, "content", "") or "")
            lines = [ln.strip() for ln in content.splitlines() if ln.strip() and "," in ln]
            if len(lines) >= 2:
                header_low = lines[0].lower()
                if any(k in header_low for k in ("sku", "stock", "price", "name", "qty", "warehouse")):
                    reader = csv.DictReader(io.StringIO("\n".join(lines)))
                    for row in reader:
                        cleaned: dict[str, Any] = {}
                        for k, v in row.items():
                            if k is None:
                                continue
                            ks = str(k).strip()
                            if blind_review and ks.lower() in _CLEANROOM_BLIND_SECRET_KEYS:
                                continue
                            cleaned[ks] = v.strip() if isinstance(v, str) else v
                        if cleaned:
                            cleaned["_ball_id"] = b.ball_id
                            inv_rows.append(cleaned)
        views_out["inventory_summary"] = inv_rows

    if "ticket_stats" in raw_views:
        scoped = []
        for t in (tickets or []):
            t_slot = t.get("slot_id") if isinstance(t, dict) else getattr(t, "slot_id", None)
            if t_slot == slot_id:
                scoped.append(t)
        total = len(scoped)
        completed = 0
        returned = 0
        for t in scoped:
            st = str(t.get("status", "") if isinstance(t, dict) else getattr(t, "status", "")).upper()
            pl = (t.get("sanitized_payload", {}) if isinstance(t, dict) else getattr(t, "sanitized_payload", {})) or {}
            if st == "COMPLETED":
                completed += 1
            if st in {"ROLLED_BACK", "RETURNED", "REFUNDED"} or bool(pl.get("returned")):
                returned += 1
        views_out["ticket_stats"] = {
            "total_tickets": total,
            "completed_tickets": completed,
            "open_tickets": max(0, total - completed - returned),
            "returned_tickets": returned,
            "return_rate": round(returned / total, 4) if total else 0.0,
        }

    if "public_catalog" in raw_views:
        views_out["public_catalog"] = [
            {
                "ball_id": b.ball_id,
                "title": b.title,
                "domain_tags": list(getattr(b, "domain_tags", ()) or ()),
                "version": int(getattr(b, "version", 1) or 1),
            }
            for b in data_balls
        ]

    ctx: dict[str, Any] = {
        "slot_id": slot.slot_id,
        "blind_review": blind_review,
        "views": views_out,
    }
    encoded_bytes = len(json.dumps(ctx, ensure_ascii=False, default=str).encode("utf-8"))
    if encoded_bytes > effective_cap:
        raise ValueError("CONTEXT_BUDGET_EXCEEDED")
    ctx["total_bytes"] = encoded_bytes
    return ctx


class EvolutionArena:
    """
    达尔文自我进化中心 (ArtisanAgent + Shadow Arena)：
    口述痛点 -> 生成标准 Python 工具脚本 -> AST 白名单静态审查 -> 净室子进程历史黄金集回放 ->
    达标后生成候选技能，独立管理审核通过后才可发布。
    """

    def __init__(
        self,
        settings: ArachneSettings,
        vault: BlackBoxVault,
        particles: ParticleEngine,
        containers: ContainerRegistry,
        llm_gateway: LLMGateway,
        scoring: ScoringEngine,
        pulse_bus: PulseBus,
        auth_custody: AuthAndCustodyService | None = None,
    ) -> None:
        self._settings = settings
        self._vault = vault
        self._particles = particles
        self._containers = containers
        self._llm = llm_gateway
        self._scoring = scoring
        self._pulse = pulse_bus
        self._custody = auth_custody or AuthAndCustodyService(vault, particles, containers)
        self._reports: list[ArenaReport] = []
        self._candidates: dict[str, dict[str, Any]] = {}
        self._mitosis_links: dict[str, dict[str, Any]] = {}
        self._publication_lock = asyncio.Lock()

        self._sandbox_dir = Path(settings.sandbox_workspace_dir)
        self._sandbox_dir.mkdir(parents=True, exist_ok=True)

    def list_reports(self) -> list[ArenaReport]:
        return list(reversed(self._reports))

    def export_state(self) -> dict[str, Any]:
        return copy.deepcopy(
            {
                "reports": [r.model_dump() for r in self._reports],
                "candidates": self._candidates,
                "mitosis_links": self._mitosis_links,
            }
        )

    def restore_state(self, payload: dict[str, Any]) -> None:
        self._reports = [
            ArenaReport.model_validate(r) for r in payload.get("reports", [])
        ]
        self._candidates = copy.deepcopy(payload.get("candidates", {}))
        self._mitosis_links = copy.deepcopy(payload.get("mitosis_links", {}))
        for report in self._reports:
            candidate = self._candidates.get(report.proposal_id)
            if not candidate or not re.fullmatch(r"PROP_[A-F0-9]+", report.proposal_id):
                continue
            code = report.generated_code
            if hashlib.sha256(code.encode()).hexdigest() != candidate.get(
                "source_hash"
            ):
                continue
            path = self._sandbox_dir / f"skill_{report.proposal_id.lower()}.py"
            ball = self._particles.get_ball(candidate.get("ball_id", ""))
            # Active source belongs to the capability snapshot: it can have a newer validated revision.
            if ball and ball.status == "ACTIVE":
                current = (
                    self._sandbox_dir
                    / Path(ball.executable_code_path or path.name).name
                )
                if current.exists():
                    ball.executable_code_path = current.name
                    continue
            path.write_text(code, encoding="utf-8")
            if ball:
                ball.executable_code_path = path.name

    def register_mitosis_hook(
        self,
        *,
        proposal_id: str,
        parent_ball_id: str,
        child_a_id: str,
        child_b_id: str,
    ) -> None:
        """Bind a mitosis parent ball so publishing child_b deprecates the parent and migrates slot refs."""
        self._mitosis_links[proposal_id] = {
            "parent_ball_id": parent_ball_id,
            "child_a_id": child_a_id,
            "child_b_id": child_b_id,
        }

    def register_candidate(
        self,
        *,
        proposal_id: str,
        ball_id: str,
        source_hash: str,
        source_code: str,
        proposer_id: str,
        target_slot_id: str,
        default_samples: list[dict[str, Any]] | None = None,
    ) -> ArenaReport:
        """Register an unmounted composed candidate for the existing independent review workflow."""
        if not re.fullmatch(r"PROP_[A-F0-9]+", proposal_id):
            raise ValueError(
                "Candidate proposal ID must use PROP_<uppercase hexadecimal>"
            )
        if hashlib.sha256(source_code.encode()).hexdigest() != source_hash:
            raise ValueError("Candidate source hash does not match source")
        sandbox_ast_guard(source_code)
        self._containers.get_profile(proposer_id)
        self._containers.get_slot(target_slot_id)
        ball = self._particles.get_ball(ball_id)
        if ball is None or ball.ball_type != "SKILL" or ball.status != "CANDIDATE":
            raise ValueError(
                "Independent registration requires an existing CANDIDATE skill"
            )
        if target_slot_id not in ball.owner_slot_ids:
            raise ValueError("Candidate target slot is not a declared owner")
        existing = self._candidates.get(proposal_id)
        if existing is not None:
            expected = {
                "ball_id": ball_id,
                "source_hash": source_hash,
                "proposer_id": proposer_id,
                "target_slot_id": target_slot_id,
            }
            if any(existing.get(key) != value for key, value in expected.items()):
                raise ValueError("Proposal ID already belongs to a different candidate")
            report = next(
                (
                    report
                    for report in self._reports
                    if report.proposal_id == proposal_id
                ),
                None,
            )
            if report is None:
                raise ValueError("Candidate registry is missing its review report")
            return report
        path = self._sandbox_dir / f"skill_{proposal_id.lower()}.py"
        path.write_text(source_code, encoding="utf-8")
        ball.executable_code_path = path.name
        self._candidates[proposal_id] = {
            "ball_id": ball_id,
            "source_hash": source_hash,
            "proposer_id": proposer_id,
            "target_slot_id": target_slot_id,
            "benchmark_source": "SYNTHETIC_COLD_START",
        }
        sample_objs: list[ArenaSampleResult] = []
        for idx, s in enumerate(default_samples or [], start=1):
            if isinstance(s, dict) and "input_payload" in s:
                sample_objs.append(
                    ArenaSampleResult(
                        sample_index=idx,
                        input_payload=dict(s.get("input_payload") or {}),
                        expected_output=s.get("expected_output"),
                        actual_output=s.get("actual_output"),
                        executed_ok=bool(s.get("executed_ok", True)),
                        matched=bool(s.get("matched", True)),
                        error_detail=str(s.get("error_detail", "")),
                    )
                )
        total_s = len(sample_objs)
        report = ArenaReport(
            proposal_id=proposal_id,
            proposer_id=proposer_id,
            skill_title=ball.title,
            domain_tags=list(ball.domain_tags),
            generated_code=source_code,
            ast_passed=True,
            benchmark_source="SYNTHETIC_COLD_START",
            total_samples=total_s,
            success_rate=1.0 if total_s > 0 else 0.0,
            match_rate=1.0 if total_s > 0 else 0.0,
            promoted=False,
            minted_ball_id=ball_id,
            sample_results=sample_objs,
            source_hash=source_hash,
            candidate_status="CANDIDATE",
            validation_status="INDEPENDENT_REVIEW_REQUIRED",
            publication_decision=self._publication_decision(
                proposal_id, self._candidates[proposal_id], ball.version
            ),
            evidence_provenance={
                "source": "COMPOSED_CANDIDATE",
                "source_hash": source_hash,
                "independent_business_validation": False,
            },
        )
        self._reports.append(report)
        return report

    @staticmethod
    def _publication_decision(
        proposal_id: str,
        candidate: dict[str, Any],
        version: int,
        validation: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        artifact = f"sha256:{candidate['source_hash']}"
        evidence = {
            "source": digest_ref(
                {
                    "proposal_id": proposal_id,
                    "proposer_id": candidate["proposer_id"],
                    "ball_id": candidate["ball_id"],
                    "artifact": artifact,
                    "benchmark_source": candidate["benchmark_source"],
                }
            ),
            "artifact": artifact,
        }
        if validation and validation.get("passed") is True:
            evidence["review"] = digest_ref({"proposal_id": proposal_id, **validation})
        return decide_claim(
            "rule_publication",
            subject_id=candidate["ball_id"],
            version=version,
            evidence=evidence,
        ).as_dict()

    def publication_target_slot(self, proposal_id: str) -> str:
        candidate = self._candidates[proposal_id]
        target = candidate.get("target_slot_id")
        if not target:
            # Legacy proposals recorded the originating slot before a proposer could transfer.
            target = next((
                rec.actor_slot_id for rec in self._vault.read_records(event_kind="ARENA_EVALUATED")
                if rec.payload.get("proposal_id") == proposal_id
                and rec.payload.get("minted_ball_id") == candidate["ball_id"]
            ), None)
        if not target:
            raise ValueError("Candidate has no verifiable publication target")
        return self._containers.get_slot(target).slot_id

    def _authorize_publication(self, proposal_id: str, reviewer_id: str) -> list[str]:
        candidate = self._candidates[proposal_id]
        affected = {self.publication_target_slot(proposal_id)}
        prior_review = candidate.get("review_validation") or {}
        if prior_review.get("passed"):
            affected.update(prior_review.get("affected_slot_ids", []))
        mitosis = self._mitosis_links.get(proposal_id)
        if mitosis:
            parent_id = mitosis["parent_ball_id"]
            parent = self._particles.get_ball(parent_id)
            if parent and parent.status != "DEPRECATED":
                affected.update(parent.owner_slot_ids)
                affected.update(
                    slot.slot_id for slot in self._containers.list_slots()
                    if parent_id in slot.ball_ids
                    or any(lease.ball_id == parent_id for lease in slot.borrowed_balls)
                )
        affected_slots = sorted(affected)
        for slot_id in affected_slots:
            self._custody.assert_can_manage_target_slot(reviewer_id, slot_id)
        return affected_slots

    async def publish_candidate(
        self,
        proposal_id: str,
        reviewer_id: str,
        *,
        approved_source_hash: str,
        independent_samples: list[dict[str, Any]],
    ) -> dict[str, Any]:
        async with self._publication_lock:
            return await self._publish_candidate(
                proposal_id, reviewer_id, approved_source_hash, independent_samples
            )

    async def _publish_candidate(
        self,
        proposal_id: str,
        reviewer_id: str,
        approved_source_hash: str,
        independent_samples: list[dict[str, Any]],
    ) -> dict[str, Any]:
        candidate = self._candidates.get(proposal_id)
        report = next((r for r in self._reports if r.proposal_id == proposal_id), None)
        if candidate is None or report is None:
            raise ValueError("Unknown candidate proposal")
        reviewer = self._containers.get_profile(reviewer_id)
        if (
            reviewer.role_view not in ("leader", "manager", "boss")
            or reviewer_id == report.proposer_id
        ):
            raise PermissionError(
                "Publication requires an independent management reviewer"
            )
        affected_slots = self._authorize_publication(proposal_id, reviewer_id)
        if approved_source_hash != candidate["source_hash"]:
            raise ValueError("Reviewed source hash does not match candidate")
        path = self._sandbox_dir / f"skill_{proposal_id.lower()}.py"
        code = path.read_text(encoding="utf-8")
        if hashlib.sha256(code.encode()).hexdigest() != approved_source_hash:
            raise ValueError("Candidate code changed after review")
        ball = self._particles.get_ball(candidate["ball_id"])
        if report.promoted:
            decision = report.publication_decision
            if not decision or not decision["accepted"]:
                raise ValueError("The existing skill has no independent publication decision")
            if ball is None or ball.status != "ACTIVE" or str(ball.version) != decision["version"]:
                raise ValueError("The published capability version is no longer current")
            if decision != self._publication_decision(
                proposal_id, candidate, ball.version, candidate.get("review_validation")
            ):
                raise ValueError("The stored publication evidence is inconsistent")
            return {
                "status": "ACTIVE",
                "report": report.model_dump(),
                "mounted_ball": ball.model_dump(),
                "publication_decision": decision,
                "idempotent": True,
            }
        if len(independent_samples) < 3 or len(independent_samples) > 100:
            raise ValueError(
                "At least three independent known expected samples are required (maximum 100)"
            )
        for sample in independent_samples:
            if (
                not isinstance(sample, dict)
                or not isinstance(sample.get("input_payload"), dict)
                or "expected_output" not in sample
                or sample["expected_output"] is None
            ):
                raise ValueError(
                    "Each independent sample needs input_payload and known expected_output"
                )
            if not _has_meaningful_expected_output(sample["expected_output"]):
                raise ValueError(
                    "Each independent sample needs a meaningful known expected output"
                )
            json.dumps(sample, allow_nan=False)
        keys = [
            json.dumps(b["input_payload"], sort_keys=True, allow_nan=False)
            for b in independent_samples
        ]
        prior_keys = {
            json.dumps(b.input_payload, sort_keys=True, allow_nan=False)
            for b in report.sample_results
        }
        if len(set(keys)) < 3 or not (set(keys) - prior_keys):
            raise ValueError(
                "Review requires distinct samples including an input outside the synthetic benchmark"
            )
        sandbox_ast_guard(code)
        output_ports = {
            name: spec
            for name, spec in extract_skill_io_contract(code)["outputs"].items()
            if name not in GENERIC_PORT_FIELDS and numeric_port_type(spec)
        }
        ctx_snaps = (
            [s.get("context") for s in independent_samples]
            if any(isinstance(s.get("context"), dict) for s in independent_samples)
            else None
        )
        outputs = await asyncio.to_thread(
            run_skill_in_isolated_subprocess,
            script_path=path,
            sandbox_dir=self._sandbox_dir,
            input_payloads=[b["input_payload"] for b in independent_samples],
            timeout_seconds=self._settings.sandbox_timeout_seconds,
            max_memory_mb=self._settings.sandbox_max_memory_mb,
            max_output_bytes=self._settings.sandbox_max_output_bytes,
            context_snapshots=ctx_snaps,
        )
        evidence = []
        for idx, sample in enumerate(independent_samples):
            out = outputs[idx] if idx < len(outputs) else {}
            expected, actual = sample["expected_output"], out.get("output")
            ports_matched = not output_ports or (
                isinstance(expected, dict)
                and isinstance(actual, dict)
                and all(
                    valid_port_value(expected.get(name), spec)
                    and valid_port_value(actual.get(name), spec)
                    and expected[name] == actual[name]
                    for name, spec in output_ports.items()
                )
            )
            evidence.append(
                {
                    **sample,
                    "actual_output": actual,
                    "matched": bool(out.get("ok"))
                    and not indicates_skill_failure(actual)
                    and not indicates_skill_failure(expected)
                    and ports_matched
                    and NormalizedResultComparator.is_equivalent(expected, actual),
                }
            )
        valid = all(x["matched"] for x in evidence)
        if hashlib.sha256(path.read_bytes()).hexdigest() != approved_source_hash:
            raise ValueError("Candidate code changed during validation")
        if self._authorize_publication(proposal_id, reviewer_id) != affected_slots:
            raise ValueError("Publication targets changed during validation")
        validation = {
            "source": "INDEPENDENT_MANAGEMENT_REVIEW",
            "reviewer_id": reviewer_id,
            "affected_slot_ids": affected_slots,
            "source_hash": approved_source_hash,
            "samples": evidence,
            "passed": valid,
        }
        ball = self._particles.get_ball(candidate["ball_id"])
        if ball is None or ball.status != "CANDIDATE":
            raise ValueError(
                "Candidate capability is no longer available for publication"
            )
        publication_slot_id = self.publication_target_slot(proposal_id)
        decision = self._publication_decision(proposal_id, candidate, ball.version, validation)
        self._vault.append_event(
            event_kind="ARENA_CANDIDATE_REVIEWED",
            subtree_root_id="root",
            actor_slot_id=reviewer.slot_id,
            payload={
                "proposal_id": proposal_id,
                **validation,
                "publication_decision": decision,
            },
        )
        candidate["review_validation"] = validation
        report.publication_decision = decision
        if not decision["accepted"]:
            return {
                "status": "VALIDATION_FAILED",
                "report": report.model_dump(),
                "mounted_ball": None,
                "validation": validation,
                "publication_decision": decision,
            }
        ball.status = "ACTIVE"
        self._particles.register_ball(ball, record_to_vault=True)
        self._containers.attach_ball_to_slot(publication_slot_id, ball.ball_id)

        mitosis_info = self._mitosis_links.get(proposal_id)
        mounted_slots = [publication_slot_id]
        revoked_lease_slots = []
        if mitosis_info:
            parent_bid = mitosis_info["parent_ball_id"]
            child_a_id = mitosis_info.get("child_a_id")
            child_b_id = mitosis_info.get("child_b_id") or ball.ball_id
            parent_ball = self._particles.get_ball(parent_bid)
            if parent_ball is not None and parent_ball.status != "DEPRECATED":
                prev_parent_status = parent_ball.status
                deprecated_parent = parent_ball.model_copy(
                    update={"status": "DEPRECATED", "version": parent_ball.version + 1}
                )
                self._particles.register_ball(deprecated_parent, record_to_vault=False)
                child_a = self._particles.get_ball(child_a_id) if child_a_id else None
                if (
                    child_a is not None
                    and child_a.status == "CANDIDATE"
                    and child_a.ball_type == "SKILL"
                    and not child_a.executable_code_path
                ):
                    deprecated_child_a = child_a.model_copy(
                        update={"status": "DEPRECATED", "version": child_a.version + 1}
                    )
                    self._particles.register_ball(deprecated_child_a, record_to_vault=False)
                    child_a = deprecated_child_a
                for slot in self._containers.list_slots():
                    had_parent = parent_bid in slot.ball_ids
                    had_leased = any(l.ball_id == parent_bid for l in slot.borrowed_balls)
                    if had_parent or had_leased:
                        slot.ball_ids = [bid for bid in slot.ball_ids if bid != parent_bid]
                        slot.borrowed_balls = [
                            l for l in slot.borrowed_balls if l.ball_id != parent_bid
                        ]
                        if had_parent:
                            if child_a is not None and child_a.status == "ACTIVE":
                                self._containers.attach_ball_to_slot(slot.slot_id, child_a.ball_id)
                            self._containers.attach_ball_to_slot(slot.slot_id, child_b_id)
                            if slot.slot_id not in mounted_slots:
                                mounted_slots.append(slot.slot_id)
                        if had_leased:
                            revoked_lease_slots.append(slot.slot_id)
                self._vault.append_event(
                    event_kind="BALL_MITOSIS_COMPLETED",
                    subtree_root_id="root",
                    actor_slot_id=reviewer.slot_id,
                    payload={
                        "actor_user_id": reviewer_id,
                        "parent_ball_id": parent_bid,
                        "parent_status": "DEPRECATED",
                        "previous_parent_status": prev_parent_status,
                        "child_ball_ids": [x for x in (child_a_id, child_b_id) if x],
                        "mounted_slot_ids": mounted_slots,
                        "revoked_lease_slot_ids": revoked_lease_slots,
                        "triggered_by_proposal_id": proposal_id,
                    },
                )

        if hasattr(self._scoring, "refresh_slot_skill_coverage"):
            for sid in dict.fromkeys([*mounted_slots, *revoked_lease_slots]):
                try:
                    self._scoring.refresh_slot_skill_coverage(sid, self._particles)
                except Exception:
                    pass

        report.promoted = True
        report.candidate_status = "ACTIVE"
        report.validation_status = "INDEPENDENTLY_REVIEWED"
        report.evidence_provenance["publication_review"] = validation
        report.evidence_provenance["independent_business_validation"] = True
        if candidate["benchmark_source"] == "VAULT_HISTORICAL":
            await self._scoring.award_evolution_architect_bonus(
                user_id=report.proposer_id, skill_title=report.skill_title, bonus_points=24.0
            )
            report.innovation_bonus_awarded = 24.0
        return {
            "status": "ACTIVE",
            "report": report.model_dump(),
            "mounted_ball": ball.model_dump(),
            "validation": validation,
            "publication_decision": decision,
        }

    def _resolve_benchmarks(
        self, domain_tags: list[str], generated_code: str, natural_instruction: str
    ) -> tuple[str, list[dict[str, Any]]]:
        # Synthetic expectations are computed from the declared rule, never from candidate code.
        if "运费" in domain_tags or "运费" in natural_instruction:
            try:
                rule = parse_tiered_freight_rule(natural_instruction)
            except UnresolvedSkillRule:
                return "SYNTHETIC_COLD_START", []
            base_weight = rule.base_weight
            base_fee = rule.base_fee
            extra_fee = rule.extra_rate
            free_threshold = rule.waiver_threshold
            history = self._vault.list_golden_benchmarks("运费")
            standard = (base_weight, base_fee, extra_fee, free_threshold) == (
                Decimal("3"),
                Decimal("10"),
                Decimal("4"),
                Decimal("500"),
            )
            if len(history) >= 5 and standard and rule.waiver_component == "total":
                return "VAULT_HISTORICAL", history
            weights = [
                Decimal("0"),
                max(Decimal("0"), base_weight - Decimal("0.01")),
                base_weight,
                base_weight + Decimal("0.01"),
                base_weight + 1,
                base_weight + Decimal("2.5"),
            ]
            inputs = [
                {"weight_kg": float(weight), "order_amount": 0} for weight in weights
            ]
            if free_threshold is not None:
                inputs.extend(
                    {"weight_kg": float(base_weight + 1), "order_amount": float(amount)}
                    for amount in (
                        max(Decimal("0"), free_threshold - Decimal("0.01")),
                        free_threshold,
                        free_threshold + 1,
                    )
                )
            else:
                inputs.append({"weight_kg": float(base_weight + 1), "order_amount": 10000})
            samples = []
            for payload in inputs:
                weight = Decimal(str(payload["weight_kg"]))
                extra_units = max(Decimal("0"), weight - base_weight).to_integral_value(
                    rounding="ROUND_CEILING"
                )
                expected = base_fee + extra_units * extra_fee
                if weight <= 0:
                    expected = Decimal("0")
                if (
                    free_threshold is not None
                    and Decimal(str(payload["order_amount"])) >= free_threshold
                ):
                    if rule.waiver_component == "base":
                        expected = max(Decimal("0"), expected - base_fee)
                    elif rule.waiver_component == "extra":
                        expected = min(base_fee, expected)
                    else:
                        expected = Decimal("0")
                samples.append(
                    {
                        "input_payload": payload,
                        "expected_output": float(expected.quantize(Decimal("0.01"))),
                    }
                )
            return "SYNTHETIC_COLD_START", samples

        if "solder_joints" in generated_code or any(
            k in natural_instruction for k in ("焊点", "贴片", "SMT", "开机费", "工程费", "DIP")
        ):
            eng_m = re.search(r"(?:工程|开机)费[^\d]{0,8}(\d+(?:\.\d+)?)\s*元", natural_instruction)
            smt_m = re.search(r"(?:标准)?(?:SMT|贴片)?焊点[^\d]{0,8}(\d+(?:\.\d+)?)\s*元", natural_instruction)
            dip_m = re.search(r"(?:DIP|手焊|插件)[^\d]{0,10}(\d+(?:\.\d+)?)\s*元", natural_instruction)
            if eng_m and smt_m and dip_m:
                eng_fee = Decimal(eng_m.group(1))
                smt_rate = Decimal(smt_m.group(1))
                dip_rate = Decimal(dip_m.group(1))
                samples = []
                for sj, dj, boards in ((0, 0, 1), (1000, 0, 1), (2000, 30, 1), (500, 10, 2)):
                    exp = eng_fee + Decimal(sj * boards) * smt_rate + Decimal(dj * boards) * dip_rate
                    samples.append(
                        {
                            "input_payload": {
                                "solder_joints": sj,
                                "dip_joints": dj,
                                "boards": boards,
                            },
                            "expected_output": float(exp.quantize(Decimal("0.01"))),
                        }
                    )
                return "SYNTHETIC_COLD_START", samples

        if "折扣" in natural_instruction or "折" in natural_instruction:
            threshold = re.search(
                r"满\s*(\d+)\s*(?:件|台|把|套|片|款|块|盒|箱|单|批|个)",
                natural_instruction,
            )
            discount = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*折", natural_instruction)
            if threshold is None or discount is None:
                return "SYNTHETIC_COLD_START", []
            quantity_threshold = int(threshold.group(1))
            discount_factor = Decimal(discount.group(1)) / Decimal("10")
            samples = []
            for quantity, unit_price in [
                (5, 100),
                (max(0, quantity_threshold - 1), 200),
                (quantity_threshold, 200),
                (quantity_threshold + 10, 1280),
                (1, 399),
                (50, 500),
            ]:
                expected = Decimal(quantity) * Decimal(unit_price)
                if quantity >= quantity_threshold:
                    expected *= discount_factor
                samples.append(
                    {
                        "input_payload": {
                            "quantity": quantity,
                            "unit_price": unit_price,
                        },
                        "expected_output": float(expected.quantize(Decimal("0.01"))),
                    }
                )
            return "SYNTHETIC_COLD_START", samples

        rate_match = re.search(r"([+-]?\d+(?:\.\d+)?)\s*[%％]", natural_instruction)
        if rate_match is None:
            return "SYNTHETIC_COLD_START", []
        rate = Decimal(rate_match.group(1)) / Decimal("100")
        samples = [
            {
                "input_payload": {"amount": amount},
                "expected_output": float(
                    (Decimal(str(amount)) * rate).quantize(Decimal("0.01"))
                ),
            }
            for amount in (0, 100, 350.5, 1000, 5280, 12800)
        ]
        return "SYNTHETIC_COLD_START", samples

    @staticmethod
    def _build_schema_smoke_benchmarks(
        generated_code: str, natural_instruction: str
    ) -> list[dict[str, Any]]:
        """为任意行业通过 AST 校验的新算子自动构建对齐显式 Schema 与中英文键名的候选冒烟测试集。"""
        fields = _skill_input_fields(generated_code)
        for m in re.finditer(r"""(?:payload|data|inp)\s*(?:\[\s*|\.\s*get\(\s*)['"]([^'"]+)['"]""", generated_code):
            if m.group(1) not in fields:
                fields.append(m.group(1))
        if not fields:
            fields = ["amount", "quantity", "unit_price"]

        def _val_for_field(fname: str, step: int) -> Any:
            low = fname.lower()
            if any(k in low for k in ("sku", "code", "name", "type", "型号", "名称", "类别")):
                return ("STD-01", "STD-02", "PRO-01", "PRO-02")[step % 4]
            if any(k in low for k in ("flag", "is_", "enable", "是否")):
                return step % 2 == 1
            if any(k in low for k in ("rate", "ratio", "pct", "折扣", "税率", "比例", "费率")):
                return (0.05, 0.1, 0.25, 0.5)[step % 4]
            if any(k in low for k in ("qty", "quantity", "count", "joints", "days", "数量", "件数", "天数", "焊点")):
                return (1, 10, 25, 50)[step % 4]
            if any(k in low for k in ("weight", "tons", "km", "distance", "kg", "重量", "吨", "公里")):
                return (1.5, 4.0, 10.0, 25.0)[step % 4]
            return (100.0, 350.0, 1000.0, 5280.0)[step % 4]

        smoke_cases: list[dict[str, Any]] = []
        for step in range(4):
            payload = {f: _val_for_field(f, step) for f in fields}
            smoke_cases.append(
                {
                    "input_payload": payload,
                    "expected_output": None,
                    "is_schema_smoke": True,
                }
            )
        return smoke_cases

    async def propose_and_evaluate(
        self,
        proposer_id: str,
        natural_instruction: str,
        override_code_for_security_test: str | None = None,
    ) -> ArenaReport:
        proposal_id = f"PROP_{uuid.uuid4().hex[:8].upper()}"
        profile = self._containers.get_profile(proposer_id)

        if override_code_for_security_test is not None:
            skill_title = "待检候选脚本"
            domain_tags = ["安全测试"]
            code = override_code_for_security_test
        else:
            skill_title, domain_tags, code = await self._llm.synthesize_artisan_skill(
                natural_instruction
            )

        # Step 1: 静态 AST 安全门禁审查
        try:
            sandbox_ast_guard(code)
        except SandboxSecurityViolation as sec_exc:
            failed_report = ArenaReport(
                proposal_id=proposal_id,
                proposer_id=proposer_id,
                skill_title=skill_title,
                domain_tags=domain_tags,
                generated_code=code,
                ast_passed=False,
                ast_violations=sec_exc.violations,
                benchmark_source="SYNTHETIC_COLD_START",
                total_samples=0,
                success_rate=0.0,
                match_rate=0.0,
                promoted=False,
            )
            self._reports.append(failed_report)
            self._vault.append_event(
                event_kind="ARENA_AST_BLOCKED",
                subtree_root_id="root",
                actor_slot_id=profile.slot_id,
                payload={
                    "proposal_id": proposal_id,
                    "proposer_id": proposer_id,
                    "violations": sec_exc.violations,
                },
            )
            await self._pulse.publish(
                event_type="ARENA_RESULT",
                node_id=self._containers.resolve_node_id_for_slot(profile.slot_id),
                subtree_root_id="root",
                severity="CRITICAL",
                summary=f"🛡️ AST 沙箱门禁拦截恶意/违规代码 [{proposal_id}]：{'；'.join(sec_exc.violations)}",
                payload={"proposal_id": proposal_id, "violations": sec_exc.violations},
            )
            return failed_report

        # Step 2: 落盘至隔离沙箱目录并在 python -I 净室子进程中回放基准集
        script_file = self._sandbox_dir / f"skill_{proposal_id.lower()}.py"
        script_file.write_text(code, encoding="utf-8")

        bench_source, benchmarks = self._resolve_benchmarks(
            domain_tags, code, natural_instruction
        )
        schema_smoke_only = False
        if not benchmarks:
            benchmarks = self._build_schema_smoke_benchmarks(code, natural_instruction)
            schema_smoke_only = True
        inputs = [dict(b["input_payload"]) for b in benchmarks]

        try:
            exec_outputs = await asyncio.to_thread(
                run_skill_in_isolated_subprocess,
                script_path=script_file,
                sandbox_dir=self._sandbox_dir,
                input_payloads=inputs,
                timeout_seconds=self._settings.sandbox_timeout_seconds,
                max_memory_mb=self._settings.sandbox_max_memory_mb,
                max_output_bytes=self._settings.sandbox_max_output_bytes,
            )
        except (subprocess.TimeoutExpired, TimeoutError, RuntimeError) as sb_exc:
            blocked_report = ArenaReport(
                proposal_id=proposal_id,
                proposer_id=proposer_id,
                skill_title=skill_title,
                domain_tags=domain_tags,
                generated_code=code,
                ast_passed=True,
                ast_violations=[f"SANDBOX_RUNTIME_BLOCKED: {sb_exc}"],
                benchmark_source=bench_source,  # type: ignore[arg-type]
                total_samples=len(benchmarks),
                success_rate=0.0,
                match_rate=0.0,
                promoted=False,
            )
            self._reports.append(blocked_report)
            self._vault.append_event(
                event_kind="ARENA_SANDBOX_BLOCKED",
                subtree_root_id="root",
                actor_slot_id=profile.slot_id,
                payload={
                    "proposal_id": proposal_id,
                    "proposer_id": proposer_id,
                    "reason": str(sb_exc),
                },
            )
            await self._pulse.publish(
                event_type="ARENA_RESULT",
                node_id=self._containers.resolve_node_id_for_slot(profile.slot_id),
                subtree_root_id="root",
                severity="CRITICAL",
                summary=f"🛑 沙箱运行时资源熔断拦截 [{proposal_id}]：{sb_exc}",
                payload={"proposal_id": proposal_id, "reason": str(sb_exc)},
            )
            return blocked_report

        sample_results: list[ArenaSampleResult] = []
        ok_count = 0
        match_count = 0
        for idx, bench in enumerate(benchmarks, start=1):
            run_item = (
                exec_outputs[idx - 1]
                if idx <= len(exec_outputs)
                else {"ok": False, "error": "Missing subprocess receipt"}
            )
            executed_ok = bool(run_item.get("ok", False))
            actual_out = run_item.get("output")
            expected_out = bench.get("expected_output")
            matched = False
            if executed_ok:
                ok_count += 1
                if schema_smoke_only:
                    val_to_check = (
                        actual_out.get("result", actual_out)
                        if isinstance(actual_out, dict)
                        else actual_out
                    )
                    matched = _has_meaningful_expected_output(val_to_check)
                    expected_out = val_to_check
                else:
                    matched = NormalizedResultComparator.is_equivalent(
                        expected_out, actual_out
                    )
                if matched:
                    match_count += 1

            sample_results.append(
                ArenaSampleResult(
                    sample_index=idx,
                    input_payload=bench["input_payload"],
                    expected_output=expected_out,
                    actual_output=actual_out,
                    executed_ok=executed_ok,
                    matched=matched,
                    error_detail=str(run_item.get("error", "")),
                )
            )

        total = len(benchmarks)
        success_rate = round(ok_count / total, 4) if total > 0 else 0.0
        match_rate = round(match_count / total, 4) if total > 0 else 0.0

        passed = (
            total > 0
            and success_rate == 1.0
            and match_rate >= self._settings.arena_min_match_rate
        )

        minted_ball_id: str | None = None
        publication_decision = None
        source_hash = hashlib.sha256(code.encode()).hexdigest()
        if passed:
            mgmt_slots = [
                s.slot_id
                for s in self._containers.list_slots()
                if s.slot_id != profile.slot_id
                and (
                    s.slot_id == "SLOT_BOSS"
                    or any(
                        p.slot_id == s.slot_id
                        and p.role_view in ("leader", "manager", "boss")
                        for p in self._containers.list_profiles()
                    )
                )
            ]
            owner_slots = [profile.slot_id] + mgmt_slots[:3]
            minted = self._particles.mint_from_candidate(
                candidate=ExtractedBallCandidate(
                    ball_type="SKILL",
                    title=skill_title,
                    domain_tags=domain_tags,
                    sensitivity_level=2,
                    content=f"员工 {profile.name} 提案；基准来源 {bench_source}，业务发布状态 CANDIDATE_PENDING_REVIEW。",
                ),
                owner_slot_ids=owner_slots,
                status="CANDIDATE",
                executable_code_path=str(script_file.name),
            )
            minted_ball_id = minted.ball_id
            self._candidates[proposal_id] = {
                "ball_id": minted.ball_id,
                "source_hash": source_hash,
                "proposer_id": proposer_id,
                "target_slot_id": profile.slot_id,
                "benchmark_source": bench_source,
            }
            publication_decision = self._publication_decision(
                proposal_id, self._candidates[proposal_id], minted.version
            )

        report = ArenaReport(
            proposal_id=proposal_id,
            proposer_id=proposer_id,
            skill_title=skill_title,
            domain_tags=domain_tags,
            generated_code=code,
            ast_passed=True,
            ast_violations=[],
            benchmark_source=bench_source,  # type: ignore[arg-type]
            total_samples=total,
            success_rate=success_rate,
            match_rate=match_rate,
            promoted=False,
            minted_ball_id=minted_ball_id,
            sample_results=sample_results,
            source_hash=source_hash,
            candidate_status="CANDIDATE" if passed else "REJECTED",
            validation_status="INDEPENDENT_REVIEW_REQUIRED" if passed else "FAILED",
            publication_decision=publication_decision,
            evidence_provenance={
                "benchmark_source": bench_source,
                "independent_business_validation": False,
                "source_hash": source_hash,
            },
        )
        self._reports.append(report)

        self._vault.append_event(
            event_kind="ARENA_EVALUATED",
            subtree_root_id="root",
            actor_slot_id=profile.slot_id,
            payload={
                "proposal_id": proposal_id,
                "skill_title": skill_title,
                "benchmark_source": bench_source,
                "total_samples": total,
                "success_rate": success_rate,
                "match_rate": match_rate,
                "promoted": False,
                "minted_ball_id": minted_ball_id,
                "publication_decision": publication_decision,
            },
        )
        await self._pulse.publish(
            event_type="ARENA_RESULT",
            node_id=self._containers.resolve_node_id_for_slot(profile.slot_id),
            subtree_root_id="root",
            severity="WARNING",
            summary=(
                f"⚔️ 影子擂台战报《{skill_title}》：{total} 组样本成功率 {success_rate * 100:.0f}%、"
                f"吻合度 {match_rate * 100:.1f}% → {'擂台基准通过，候选待独立审核' if passed else '未达标拦截'}"
            ),
            payload={
                "proposal_id": proposal_id,
                "promoted": False,
                "minted_ball_id": minted_ball_id,
                "publication_decision": publication_decision,
                "match_rate": match_rate,
            },
        )
        return report
