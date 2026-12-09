"""Discover numeric data dependencies among the initiating slot's read-only skills."""
from __future__ import annotations

from dataclasses import dataclass, field as data_field
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from core.llm_gateway import extract_skill_io_contract
from core.schemas import CapabilityBall
from core.skill_contracts import GENERIC_PORT_FIELDS, compatible_ports, numeric_port_type, valid_port_value
from swarm.evolution_arena import SandboxSecurityViolation, sandbox_ast_guard


def _load_optional_seed_script(filename: str) -> str | None:
    try:
        from seed_demo import SEED_SKILL_SCRIPTS
    except ImportError:
        return None
    return SEED_SKILL_SCRIPTS.get(filename)


@dataclass
class SkillStep:
    ball: CapabilityBall
    script: Path | None = None
    source_hash: str = ""
    inputs: dict = data_field(default_factory=dict)
    outputs: dict = data_field(default_factory=dict)
    payload: dict = data_field(default_factory=dict)
    missing: list[str] = data_field(default_factory=list)
    producers: dict[str, str] = data_field(default_factory=dict)
    issues: dict[str, str] = data_field(default_factory=dict)
    unavailable: str = ""


def _read_step(ball, facts, sandbox_root):
    step = SkillStep(ball)
    try:
        if not ball.executable_code_path:
            raise ValueError("技能没有可运行脚本")
        path = (sandbox_root / ball.executable_code_path).resolve()
        if not path.is_relative_to(sandbox_root):
            raise ValueError("技能脚本位于当前沙箱之外")
        seed_source = _load_optional_seed_script(path.name) if (not path.exists() and path.parent == sandbox_root) else None
        if seed_source is not None:
            source = seed_source
        else:
            source = path.read_text(encoding="utf-8")
        sandbox_ast_guard(source)
        contract = extract_skill_io_contract(source)
        if not contract["inputs"]:
            raise ValueError("技能缺少可核验的输入契约")
        step.script = path
        step.source_hash = sha256(source.encode()).hexdigest()
        step.inputs = contract["inputs"]
        step.outputs = contract["outputs"]
    except (OSError, TypeError, ValueError, RuntimeError, SandboxSecurityViolation) as exc:
        step.unavailable = str(exc) if isinstance(exc, ValueError) else "技能脚本不可用或未通过沙箱校验"
        return step
    for name, spec in step.inputs.items():
        aliases = spec.get("aliases")
        names = [name, *aliases] if isinstance(aliases, (tuple, list)) else [name]
        key = next((k for k in names if isinstance(k, str) and k in facts), None)
        if key is not None:
            if numeric_port_type(spec) and not valid_port_value(facts[key], spec):
                step.missing.append(name)
                step.issues[name] = "INVALID_CALLER_INPUT"
            else:
                step.payload[name] = facts[key]
        elif spec.get("required") is not False:
            step.missing.append(name)
    return step


def plan_steps(targets, mounted, facts, sandbox_root):
    """Return prerequisites before consumers. A field with multiple providers stays unresolved."""
    by_id = {ball.ball_id: ball for ball in mounted}
    targets_by_id = {ball.ball_id for ball in targets}
    selected = set(targets_by_id)
    active = set()
    ordered = {}

    @lru_cache(maxsize=None)
    def describe(ball_id):
        return _read_step(by_id[ball_id], facts, sandbox_root)

    def visit(ball_id):
        if ball_id in ordered:
            return
        active.add(ball_id)
        step = describe(ball_id)
        for name in step.missing:
            spec = step.inputs[name]
            if name in step.issues or not numeric_port_type(spec) or name in GENERIC_PORT_FIELDS:
                continue
            domains = {tag for tag in step.ball.domain_tags if tag.strip()}
            producers = [ball.ball_id for ball in mounted
                         if domains.intersection(ball.domain_tags)
                         and compatible_ports(describe(ball.ball_id).outputs.get(name), spec)]
            if len(producers) != 1:
                step.issues[name] = "AMBIGUOUS_PRODUCER" if producers else "NO_COMPATIBLE_PRODUCER"
                continue
            producer = producers[0]
            if producer in active:
                step.issues[name] = "CYCLIC_DEPENDENCY"
                continue
            if len(active) >= 16 or (producer not in selected and len(selected) - len(targets_by_id) >= 32):
                step.issues[name] = "DEPENDENCY_LIMIT"
                continue
            selected.add(producer)
            visit(producer)
            step.producers[name] = producer
        active.remove(ball_id)
        ordered[ball_id] = step

    for ball in targets:
        visit(ball.ball_id)
    return list(ordered.values())
