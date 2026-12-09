"""Standardized Plasmid Skill Pack Loader, Manifest Validator (<150 line untrusted SKILL.md), and Verifier."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Optional

from core.llm_gateway import extract_skill_data_requirements, extract_skill_io_contract
from prokaryote.host_mcp_e11 import HostCleanroomAndE11MCP
from swarm.evolution_arena import sandbox_ast_guard

_VALID_PACK_TYPES = frozenset({"SKILL", "DATA", "AUTHORITY", "REDLINE", "ENDOSPORE"})
DEFAULT_PLASMIDS_DIR = Path(__file__).resolve().parents[1] / "plasmids"
ENTERPRISE_PLASMIDS_DIR = Path(__file__).resolve().parents[1] / "plasmids_enterprise"


@dataclass(frozen=True)
class PlasmidPack:
    plasmid_id: str
    version: str
    ball_type: str
    manifest: dict[str, Any]
    skill_md: str
    skill_md_lines: int
    untrusted_prompt: bool
    enzyme_source: str
    io_contract: dict[str, Any]
    data_requirements: dict[str, Any]
    golden_cases: list[dict[str, Any]]
    adversarial_cases: list[dict[str, Any]]
    pack_dir: Path


def validate_plasmid_manifest(manifest: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest must be a JSON object"]
    if manifest.get("schema_version") != "arachne.plasmid.v2":
        errors.append("schema_version must be 'arachne.plasmid.v2'")
    for key in ("plasmid_id", "version", "policy_version_hash"):
        val = manifest.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"missing non-empty string field '{key}'")
    btype = manifest.get("ball_type")
    if btype not in _VALID_PACK_TYPES:
        errors.append(f"invalid ball_type: {btype!r}")
    if btype == "AUTHORITY":
        if manifest.get("hgt_transferable") is not False:
            errors.append("AUTHORITY pack must set hgt_transferable=false")
        if manifest.get("forbid_self_approval") is not True:
            errors.append("AUTHORITY pack must set forbid_self_approval=true")
        chain = manifest.get("custody_chain")
        if not isinstance(chain, list) or not chain:
            errors.append("AUTHORITY pack requires non-empty custody_chain")
    if btype == "REDLINE":
        if manifest.get("hgt_transferable") is not False:
            errors.append("REDLINE pack must set hgt_transferable=false")
        if manifest.get("allow_borrowed_lease") is not False:
            errors.append("REDLINE pack must set allow_borrowed_lease=false")
        if manifest.get("visible_roles") != ["boss"]:
            errors.append("REDLINE pack must restrict visible_roles to ['boss']")
        if not isinstance(manifest.get("redline_keywords"), list) or not manifest["redline_keywords"]:
            errors.append("REDLINE pack requires non-empty redline_keywords")
    return errors


def load_plasmid_pack(pack_dir: Path) -> PlasmidPack:
    pdir = Path(pack_dir)
    manifest = json.loads((pdir / "manifest.json").read_text(encoding="utf-8"))
    errs = validate_plasmid_manifest(manifest)
    if errs:
        raise ValueError(f"Invalid plasmid manifest in {pdir.name}: {'; '.join(errs)}")

    skill_md_path = pdir / "SKILL.md"
    skill_md = skill_md_path.read_text(encoding="utf-8")
    md_lines = skill_md.splitlines()
    if len(md_lines) > 150:
        raise ValueError(f"SKILL.md in {pdir.name} exceeds 150-line cap ({len(md_lines)} lines)")

    enzyme_source = (pdir / "enzyme.py").read_text(encoding="utf-8")
    sandbox_ast_guard(enzyme_source)
    io_contract = extract_skill_io_contract(enzyme_source)
    data_requirements = extract_skill_data_requirements(enzyme_source)

    golden = json.loads((pdir / "tests" / "golden.json").read_text(encoding="utf-8"))
    adversarial = json.loads((pdir / "tests" / "adversarial.json").read_text(encoding="utf-8"))
    if not isinstance(golden, list) or not golden:
        raise ValueError(f"Plasmid {pdir.name} requires non-empty tests/golden.json")
    if not isinstance(adversarial, list) or not adversarial:
        raise ValueError(f"Plasmid {pdir.name} requires non-empty tests/adversarial.json")

    return PlasmidPack(
        plasmid_id=str(manifest["plasmid_id"]),
        version=str(manifest["version"]),
        ball_type=str(manifest["ball_type"]),
        manifest=manifest,
        skill_md=skill_md,
        skill_md_lines=len(md_lines),
        untrusted_prompt=True,
        enzyme_source=enzyme_source,
        io_contract=io_contract,
        data_requirements=data_requirements,
        golden_cases=golden,
        adversarial_cases=adversarial,
        pack_dir=pdir,
    )


def list_builtin_plasmid_packs(base_dir: Optional[Path] = None) -> list[PlasmidPack]:
    root = Path(base_dir) if base_dir is not None else DEFAULT_PLASMIDS_DIR
    if not root.exists():
        return []
    packs: list[PlasmidPack] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / "manifest.json").exists():
            packs.append(load_plasmid_pack(child))
    return packs


def list_enterprise_plasmid_packs(base_dir: Optional[Path] = None) -> list[PlasmidPack]:
    root = Path(base_dir) if base_dir is not None else ENTERPRISE_PLASMIDS_DIR
    if not root.exists():
        return []
    packs: list[PlasmidPack] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / "manifest.json").exists():
            packs.append(load_plasmid_pack(child))
    return packs


def list_all_plasmid_packs() -> list[PlasmidPack]:
    return list_builtin_plasmid_packs() + list_enterprise_plasmid_packs()


def verify_plasmid_pack(pack: PlasmidPack, host_mcp: HostCleanroomAndE11MCP) -> dict[str, Any]:
    failures: list[str] = []
    golden_ok = 0
    adv_ok = 0

    for idx, case in enumerate(pack.golden_cases):
        res = host_mcp.run_isolated_skill_2arg(pack.enzyme_source, case["payload"], case.get("context"))
        if res.get("ok") and res.get("result") == case["expected"]:
            golden_ok += 1
        else:
            failures.append(f"golden[{idx}]: got={res!r} expected={case['expected']!r}")

    for idx, case in enumerate(pack.adversarial_cases):
        res = host_mcp.run_isolated_skill_2arg(pack.enzyme_source, case["payload"], case.get("context"))
        if res.get("ok") and res.get("result") == case["expected"]:
            adv_ok += 1
        else:
            failures.append(f"adversarial[{idx}]: got={res!r} expected={case['expected']!r}")

    return {
        "plasmid_id": pack.plasmid_id,
        "version": pack.version,
        "passed": not failures,
        "golden_passed": golden_ok,
        "golden_total": len(pack.golden_cases),
        "adversarial_passed": adv_ok,
        "adversarial_total": len(pack.adversarial_cases),
        "failures": failures,
    }
