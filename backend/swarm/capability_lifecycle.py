from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Literal, Optional

import numpy as np

from core.auth_custody import AuthAndCustodyService
from core.schemas import CapabilityBall
from swarm.evolution_arena import (
    NormalizedResultComparator,
    _has_meaningful_expected_output,
    run_skill_in_isolated_subprocess,
    sandbox_ast_guard,
)
from swarm.genesis_fission import EnterpriseGenesisAndFissionEngine

TYPE_LABELS: dict[str, str] = {
    "DATA": "业务资料",
    "SKILL": "计算工具",
    "AUTHORITY": "审批权限",
    "REDLINE": "风控底线",
}

DEFAULT_FALLBACK_CATEGORY = "通用与风控管理"

_FORMULA_HINT_KEYWORDS = (
    "公式",
    "每公斤",
    "满",
    "折扣",
    "费率",
    "利率",
    "返利",
    "违约金",
    "阶梯",
    "水位",
    "按日",
    "计提",
)


def _clean_aspect_category_name(label: str) -> str:
    cleaned = re.sub(r"[【】]", "", label or "").replace("分面中枢", "").strip()
    return cleaned or DEFAULT_FALLBACK_CATEGORY


def _is_bloated_multi_responsibility(ball: CapabilityBall) -> bool:
    """识别职责混杂或规则条线过多的复合模块，而非仅按字符长度 > 95 一刀切。"""
    text = ball.content.strip()
    if not text:
        return False
    has_formula = any(kw in text for kw in _FORMULA_HINT_KEYWORDS) or bool(re.search(r"\d+(?:\.\d+)?\s*%", text))
    has_authority = any(kw in text for kw in ("审批", "特批", "授权", "权限", "拍板", "签字"))
    has_prohibition = any(kw in text for kw in ("严禁", "禁止", "不得", "红线", "绝密"))
    concern_count = int(has_formula) + int(has_authority) + int(has_prohibition)
    if concern_count >= 2:
        return True
    numbered_items = re.findall(r"(?:^|[\s；;])(?:\d+[.)、]|[（(]\d+[）)])", text)
    if len(numbered_items) >= 3:
        return True
    clauses = [c for c in re.split(r"[；;\r\n]+", text) if c.strip()]
    return len(clauses) >= 4 and len(text) > 120


def classify_capability_category(
    ball: CapabilityBall,
    dynamic_aspects: Optional[list[dict[str, Any]]] = None,
) -> str:
    """按当前企业动态 ASPECT_NODE 业务域自动归类能力模块。"""
    text = f"{' '.join(ball.domain_tags)} {ball.title} {ball.content}".lower()
    ball_tags = {t.lower() for t in ball.domain_tags if t}

    if dynamic_aspects:
        best_cat: Optional[str] = None
        best_score = 0.0
        for asp in dynamic_aspects:
            cat_name = str(asp["category"])
            asp_tags = {str(t).lower() for t in asp.get("domain_tags", []) if t}
            score = float(len(ball_tags & asp_tags) * 3)
            for tag in asp_tags:
                if len(tag) >= 2 and tag in text:
                    score += 1.5
            for tok in re.findall(r"[\u4e00-\u9fff]{2,4}|[a-z0-9]{2,}", cat_name.lower()):
                if tok in text:
                    score += 1.0
            if score > best_score:
                best_score = score
                best_cat = cat_name
        if best_cat and best_score > 0:
            return best_cat
        if ball.ball_type == "REDLINE" or ball.sensitivity_level >= 5:
            return DEFAULT_FALLBACK_CATEGORY
        return str(dynamic_aspects[0]["category"])

    return DEFAULT_FALLBACK_CATEGORY


def build_quick_use_prompt(ball: CapabilityBall) -> str:
    """根据能力模块类型与内容生成一键带入工作对话的自然语言调用语句。"""
    if ball.ball_type == "SKILL":
        return f"请使用《{ball.title}》帮我计算：数量 10，单价 500，重量 5 公斤，订单金额 320"
    if ball.ball_type == "DATA":
        return f"请根据《{ball.title}》帮我查一下核心标准和注意事项"
    return f"请帮我核对《{ball.title}》的审批范围和风控要求"


def _parse_iso_utc(ts: str) -> datetime:
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    return datetime.fromisoformat(cleaned)


def _normalize_title_tokens(title: str) -> set[str]:
    stripped = re.sub(r"\[[^\]]+\]|【[^】]+】|[（(][^）)]+[)）]", " ", title)
    parts = re.findall(r"[\u4e00-\u9fff]{2,}|[a-zA-Z0-9_]{2,}", stripped.lower())
    tokens: set[str] = set()
    for p in parts:
        tokens.add(p)
        if len(p) >= 4 and re.search(r"[\u4e00-\u9fff]", p):
            for i in range(len(p) - 1):
                tokens.add(p[i : i + 2])
    return tokens


class CapabilityLifecycleEngine:
    """
    能力目录分类 + “孵化（接生婆）+ 清理（死神）”全生命周期治理引擎：
    - 统一维护 5 大业务分类 × 4 大功能性质；
    - 孵化角色：从新制度拆解原子模块、将臃肿模块一分为二；
    - 清理角色：巡检重复/相似模块、长期闲置冗余项、过期临时授权，并执行合并/下线归档/恢复。
    """

    def __init__(self, runtime: Any) -> None:
        self._rt = runtime
        self._vault = runtime.vault
        self._particles = runtime.particles
        self._containers = runtime.containers
        self._pulse = runtime.pulse_bus
        self._dynamic_aspects: list[dict[str, Any]] = []

    async def refresh_dynamic_aspects(self) -> list[dict[str, Any]]:
        """从热态存储动态读取当前企业的 ASPECT_NODE 列表以生成真实业务域分类。"""
        aspects: list[dict[str, Any]] = []
        seen: set[str] = set()
        hot_store = getattr(self._rt, "hot_store", None)
        if hot_store is not None:
            try:
                nodes = await hot_store.list_nodes()
                for n in nodes:
                    if n.node_type == "ASPECT_NODE":
                        cat = _clean_aspect_category_name(n.label)
                        if cat not in seen:
                            seen.add(cat)
                            aspects.append(
                                {
                                    "category": cat,
                                    "node_id": n.node_id,
                                    "domain_tags": list(n.domain_tags),
                                }
                            )
            except Exception:
                pass
        if not aspects:
            aspects = self._fallback_aspects_from_containers()
        self._dynamic_aspects = aspects
        return aspects

    def _fallback_aspects_from_containers(self) -> list[dict[str, Any]]:
        aspects: list[dict[str, Any]] = []
        seen: set[str] = set()
        for slot in self._containers.list_slots():
            dept = (slot.department or "").strip()
            if dept and dept not in seen and "董事会" not in dept:
                seen.add(dept)
                aspects.append({"category": dept, "domain_tags": [dept]})
        return aspects

    def _active_aspect_specs(self) -> list[dict[str, Any]]:
        return self._dynamic_aspects or self._fallback_aspects_from_containers()

    def _active_business_categories(self) -> list[str]:
        cats = [a["category"] for a in self._active_aspect_specs()]
        if DEFAULT_FALLBACK_CATEGORY not in cats:
            cats.append(DEFAULT_FALLBACK_CATEGORY)
        return cats

    def _get_auth_custody(self) -> AuthAndCustodyService:
        svc = getattr(self._rt, "auth_custody", None)
        if svc is None:
            svc = AuthAndCustodyService(
                vault=self._vault,
                particles=self._particles,
                containers=self._containers,
                settings=getattr(self._rt, "settings", None),
            )
            setattr(self._rt, "auth_custody", svc)
        return svc

    def _get_genesis_engine(self) -> EnterpriseGenesisAndFissionEngine:
        eng = getattr(self._rt, "genesis_engine", None)
        if eng is None:
            eng = EnterpriseGenesisAndFissionEngine(runtime=self._rt)
            setattr(self._rt, "genesis_engine", eng)
        return eng

    def _compute_usage_counts(self) -> Counter[str]:
        counts: Counter[str] = Counter()
        try:
            records = self._vault.read_records()
            for rec in records:
                payload = rec.payload or {}
                for key in ("ball_id", "minted_ball_id", "merge_into_ball_id"):
                    val = payload.get(key)
                    if isinstance(val, str) and val:
                        counts[val] += 1
                for list_key in ("ball_ids", "cited_ball_ids", "matched_ball_ids"):
                    vals = payload.get(list_key)
                    if isinstance(vals, list):
                        for item in vals:
                            if isinstance(item, str) and item:
                                counts[item] += 1
        except Exception:
            pass
        return counts

    def _build_proposer_map(self) -> dict[str, str]:
        proposer_map: dict[str, str] = {}
        try:
            records = self._vault.read_records()
            for rec in records:
                kind = rec.event_kind
                if kind not in (
                    "MODULE_INCUBATED",
                    "BALL_MITOSIS_CANDIDATES_CREATED",
                    "BALL_MITOSIS_COMPLETED",
                    "POLICY_DECOMPOSED_TO_BALLS",
                    "SKILL_PIPELINE_COMPOSED",
                    "ENTERPRISE_DOCUMENT_INGESTED",
                    "ENTERPRISE_GENESIS_DEPLOYED",
                    "SLOT_MEMORY_DISTILLED",
                ):
                    continue
                payload = rec.payload or {}
                if kind == "BALL_MITOSIS_COMPLETED" and payload.get("triggered_by_proposal_id"):
                    continue
                pid = payload.get("proposer_id") or payload.get("actor_user_id")
                if not isinstance(pid, str) or not pid.strip():
                    continue
                clean_pid = pid.strip()
                single_keys = ["ball_id", "minted_ball_id", "master_ball_id"]
                if kind == "MODULE_INCUBATED":
                    single_keys.append("target_ball_id")
                for key in single_keys:
                    val = payload.get(key)
                    if isinstance(val, str) and val:
                        proposer_map[val] = clean_pid
                for list_key in (
                    "child_ball_ids",
                    "minted_ball_ids",
                    "created_ball_ids",
                    "candidate_ball_ids",
                    "ball_ids",
                ):
                    vals = payload.get(list_key)
                    if isinstance(vals, list):
                        for item in vals:
                            if isinstance(item, str) and item:
                                proposer_map[item] = clean_pid
        except Exception:
            pass

        arena = getattr(self._rt, "arena", None)
        if arena is not None:
            for rep in getattr(arena, "_reports", []) or []:
                bid = getattr(rep, "minted_ball_id", None)
                pid = getattr(rep, "proposer_id", None)
                if isinstance(bid, str) and bid and isinstance(pid, str) and pid:
                    proposer_map[bid] = pid
            for cand in (getattr(arena, "_candidates", {}) or {}).values():
                if not isinstance(cand, dict):
                    continue
                bid = cand.get("ball_id")
                pid = cand.get("proposer_id")
                if isinstance(bid, str) and bid and isinstance(pid, str) and pid:
                    proposer_map[bid] = pid

        memory_distiller = getattr(self._rt, "memory_distiller", None)
        if memory_distiller is not None:
            for bid, meta in (getattr(memory_distiller, "_candidate_balls", {}) or {}).items():
                if isinstance(meta, dict):
                    pid = meta.get("proposer_id")
                    if isinstance(bid, str) and bid and isinstance(pid, str) and pid:
                        proposer_map[bid] = pid

        skill_composer = getattr(self._rt, "skill_pipeline_composer", None) or getattr(
            self._rt, "skill_composer", None
        )
        if skill_composer is not None:
            for rec in getattr(skill_composer, "_composed_pipelines", []) or []:
                if isinstance(rec, dict):
                    bid = rec.get("master_ball_id")
                    pid = rec.get("proposer_id")
                    if isinstance(bid, str) and bid and isinstance(pid, str) and pid:
                        proposer_map[bid] = pid

        return proposer_map

    def _resolve_proposer_id(self, ball_id: str) -> Optional[str]:
        return self._build_proposer_map().get(ball_id)

    def _compute_skill_source_hash(self, ball: CapabilityBall) -> Optional[str]:
        if ball.ball_type != "SKILL" or not ball.executable_code_path:
            return None
        settings = getattr(self._rt, "settings", None)
        sandbox_dir = Path(
            getattr(settings, "sandbox_workspace_dir", "/tmp/arachne_sandbox_workspace")
        )
        script_p = Path(ball.executable_code_path)
        if not script_p.is_absolute():
            script_p = sandbox_dir / script_p
        try:
            if script_p.exists() and script_p.is_file():
                code_txt = script_p.read_text(encoding="utf-8")
                return hashlib.sha256(code_txt.encode()).hexdigest()
        except Exception:
            pass
        return None

    def _serialize_module(
        self,
        ball: CapabilityBall,
        mounted_ids: set[str],
        borrowed_ids: set[str],
        usage_counts: Counter[str],
        auth_svc: AuthAndCustodyService,
        proposer_map: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        custodian_id, custodian_name = auth_svc.resolve_ball_custodian(ball.ball_id)
        category = classify_capability_category(ball, self._active_aspect_specs())
        type_label = TYPE_LABELS.get(ball.ball_type, "业务资料")
        usage_count = int(usage_counts.get(ball.ball_id, 0))
        is_bloated = _is_bloated_multi_responsibility(ball)
        proposer_id = (
            proposer_map.get(ball.ball_id)
            if proposer_map is not None
            else self._resolve_proposer_id(ball.ball_id)
        )
        source_hash = self._compute_skill_source_hash(ball)
        return {
            **ball.model_dump(),
            "business_category": category,
            "type_label": type_label,
            "custodian_id": custodian_id,
            "custodian_name": custodian_name,
            "proposer_id": proposer_id,
            "source_hash": source_hash,
            "is_mounted": ball.ball_id in mounted_ids,
            "is_borrowed": ball.ball_id in borrowed_ids,
            "usage_count": usage_count,
            "quick_use_prompt": build_quick_use_prompt(ball),
            "is_bloated": is_bloated,
        }

    def _ensure_manage_permission(self, actor_user_id: str, ball_id: str) -> Any:
        prof = self._containers.get_profile(actor_user_id)
        ball = self._particles.get_ball(ball_id)
        if (
            ball is not None
            and ball.ball_type == "REDLINE"
            and prof.role_view != "boss"
        ):
            raise PermissionError("红线模块仅允许老板管理")
        if prof.role_view in ("boss", "manager"):
            return prof
        auth_svc = self._get_auth_custody()
        if auth_svc.can_user_manage_ball(actor_user_id, ball_id):
            return prof
        raise PermissionError("仅分管主管或管理层可执行能力清理与合并操作")

    def get_catalog(self, user_id: str) -> dict[str, Any]:
        prof = self._containers.get_profile(user_id)
        slot = self._containers.get_slot(prof.slot_id)
        mounted_ids = set(self._containers.get_effective_ball_ids(prof.slot_id))
        borrowed_ids = {lease.ball_id for lease in slot.borrowed_balls}
        is_executive = prof.role_view in ("manager", "boss")
        auth_svc = self._get_auth_custody()
        usage_counts = self._compute_usage_counts()
        proposer_map = self._build_proposer_map()

        active_modules: list[dict[str, Any]] = []
        archived_modules: list[dict[str, Any]] = []

        for ball in self._particles.list_all_balls():
            if ball.ball_type == "REDLINE" and prof.role_view != "boss":
                continue

            item = self._serialize_module(
                ball=ball,
                mounted_ids=mounted_ids,
                borrowed_ids=borrowed_ids,
                usage_counts=usage_counts,
                auth_svc=auth_svc,
                proposer_map=proposer_map,
            )
            if ball.ball_id not in mounted_ids:
                # Discovery metadata permits a permission request, never reading
                # another slot's business data or filesystem source location.
                hidden_keys = {
                    "executable_code_path",
                    "owner_slot_ids",
                    "redline_keywords",
                }
                if not (
                    ball.status == "CANDIDATE"
                    and prof.role_view in ("leader", "manager", "boss")
                ):
                    hidden_keys.update({"content", "source_hash"})
                item = {
                    key: value
                    for key, value in item.items()
                    if key not in hidden_keys
                }
            if ball.status == "DEPRECATED":
                archived_modules.append(item)
            else:
                active_modules.append(item)

        cat_counter: Counter[str] = Counter(
            m["business_category"] for m in active_modules
        )
        categories = self._active_business_categories()
        categories_summary = [
            {"category": cat, "count": int(cat_counter.get(cat, 0))}
            for cat in categories
        ]

        return {
            "user_id": user_id,
            "slot_id": prof.slot_id,
            "is_executive": is_executive,
            "is_custodian_leader": bool(is_executive or prof.role_view == "leader"),
            "business_categories": categories,
            "type_labels": dict(TYPE_LABELS),
            "categories_summary": categories_summary,
            "active_count": len(active_modules),
            "archived_count": len(archived_modules),
            "modules": active_modules,
            "archived_modules": archived_modules,
        }

    async def incubate_or_split(
        self,
        actor_user_id: str,
        raw_policy_text: str = "",
        target_ball_id: Optional[str] = None,
    ) -> dict[str, Any]:
        genesis = self._get_genesis_engine()
        res = await genesis.decompose_or_split_balls(
            actor_user_id=actor_user_id,
            raw_policy_text=raw_policy_text,
            target_ball_id=target_ball_id,
        )
        auth_svc = self._get_auth_custody()
        usage_counts = self._compute_usage_counts()
        prof = self._containers.get_profile(actor_user_id)
        slot = self._containers.get_slot(prof.slot_id)
        mounted_ids = set(self._containers.get_effective_ball_ids(prof.slot_id))
        borrowed_ids = {lease.ball_id for lease in slot.borrowed_balls}

        enriched_created: list[dict[str, Any]] = []
        for raw in res.get("minted_balls") or res.get("child_balls") or []:
            bid = raw.get("ball_id")
            ball_obj = self._particles.get_ball(bid) if bid else None
            if ball_obj is not None:
                enriched_created.append(
                    self._serialize_module(
                        ball=ball_obj,
                        mounted_ids=mounted_ids,
                        borrowed_ids=borrowed_ids,
                        usage_counts=usage_counts,
                        auth_svc=auth_svc,
                    )
                )
            else:
                enriched_created.append(raw)

        return {
            **res,
            "created_modules": enriched_created,
        }

    def _compute_similarity(self, a: CapabilityBall, b: CapabilityBall) -> float:
        vec_a = self._particles._vectors.get(a.ball_id)
        vec_b = self._particles._vectors.get(b.ball_id)
        cosine = 0.0
        if vec_a is not None and vec_b is not None:
            cosine = float(np.dot(vec_a, vec_b))

        tok_a = _normalize_title_tokens(a.title)
        tok_b = _normalize_title_tokens(b.title)
        jaccard = 0.0
        if tok_a and tok_b:
            jaccard = len(tok_a & tok_b) / max(1, len(tok_a | tok_b))

        return round(max(cosine, jaccard, 0.55 * cosine + 0.45 * jaccard), 4)

    def scan_lifecycle_health(self, user_id: str) -> dict[str, Any]:
        prof = self._containers.get_profile(user_id)
        is_executive = prof.role_view in ("manager", "boss")
        mounted_ids = set(self._containers.get_effective_ball_ids(prof.slot_id))
        usage_counts = self._compute_usage_counts()

        active_balls = [
            b for b in self._particles.list_all_balls() if b.status == "ACTIVE"
        ]

        def _can_inspect(ball: CapabilityBall) -> bool:
            return ball.ball_type != "REDLINE" or prof.role_view == "boss"

        visible_active = [b for b in active_balls if _can_inspect(b)]

        reaper_candidates: list[dict[str, Any]] = []
        midwife_candidates: list[dict[str, Any]] = []

        # 1. 扫描同类型重复 / 高度相似模块
        seen_pairs: set[tuple[str, str]] = set()
        for i in range(len(visible_active)):
            for j in range(i + 1, len(visible_active)):
                ba = visible_active[i]
                bb = visible_active[j]
                if ba.ball_type != bb.ball_type:
                    continue
                sim = self._compute_similarity(ba, bb)
                if sim < 0.70:
                    continue
                # 保留版本更高 / 被引用更多 / 标签更全的一方为主模块
                score_a = (ba.version, usage_counts.get(ba.ball_id, 0), len(ba.content))
                score_b = (bb.version, usage_counts.get(bb.ball_id, 0), len(bb.content))
                keep_ball, drop_ball = (ba, bb) if score_a >= score_b else (bb, ba)
                pair_key = tuple(sorted((ba.ball_id, bb.ball_id)))
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)  # type: ignore[arg-type]
                reaper_candidates.append(
                    {
                        "candidate_id": f"DUP_{drop_ball.ball_id}",
                        "kind": "DUPLICATE_SIMILAR",
                        "kind_label": "重复/高度相似模块",
                        "similarity": sim,
                        "target_ball_id": drop_ball.ball_id,
                        "target_title": drop_ball.title,
                        "merge_into_ball_id": keep_ball.ball_id,
                        "merge_into_title": keep_ball.title,
                        "business_category": classify_capability_category(drop_ball, self._active_aspect_specs()),
                        "type_label": TYPE_LABELS.get(drop_ball.ball_type, "业务资料"),
                        "summary": (
                            f"《{drop_ball.title}》与《{keep_ball.title}》相似度达 {sim * 100:.0f}%，"
                            f"建议合并保留《{keep_ball.title}》并下线冗余项"
                        ),
                    }
                )

        # 2. 扫描已过期临时借用租约（在清理前先读取原始容器）
        now_dt = datetime.now(timezone.utc)
        for slot in self._containers._slots.values():
            for lease in slot.borrowed_balls:
                leased_ball = self._particles.get_ball(lease.ball_id)
                if leased_ball is not None and not _can_inspect(leased_ball):
                    continue
                try:
                    if _parse_iso_utc(lease.expires_at) <= now_dt:
                        reaper_candidates.append(
                            {
                                "candidate_id": f"EXP_{slot.slot_id}_{lease.ball_id}",
                                "kind": "EXPIRED_LEASE",
                                "kind_label": "已过期临时授权",
                                "target_ball_id": lease.ball_id,
                                "target_slot_id": slot.slot_id,
                                "target_title": lease.ball_id,
                                "summary": f"岗位 {slot.slot_name} 的临时权限 [{lease.ball_id}] 已过期，等待回收",
                            }
                        )
                except Exception:
                    pass

        # 3. 扫描高挂载臃肿岗位上的长期零使用闲置模块
        dup_drop_ids = {
            c["target_ball_id"]
            for c in reaper_candidates
            if c["kind"] == "DUPLICATE_SIMILAR"
        }
        for slot in self._containers.list_slots():
            eff_ids = self._containers.get_effective_ball_ids(slot.slot_id)
            if len(eff_ids) < 5:
                continue
            for bid in sorted(eff_ids):
                if bid in dup_drop_ids:
                    continue
                b = self._particles.get_ball(bid)
                if b is None or b.status != "ACTIVE" or b.ball_type == "REDLINE":
                    continue
                if not _can_inspect(b):
                    continue
                if usage_counts.get(bid, 0) == 0:
                    reaper_candidates.append(
                        {
                            "candidate_id": f"IDLE_{slot.slot_id}_{bid}",
                            "kind": "BLOATED_SLOT_IDLE",
                            "kind_label": "高负载岗位闲置模块",
                            "target_ball_id": bid,
                            "target_title": b.title,
                            "target_slot_id": slot.slot_id,
                            "target_slot_name": slot.slot_name,
                            "business_category": classify_capability_category(b, self._active_aspect_specs()),
                            "type_label": TYPE_LABELS.get(b.ball_type, "业务资料"),
                            "summary": (
                                f"岗位「{slot.slot_name}」已挂载 {len(eff_ids)} 项能力，"
                                f"《{b.title}》近期使用次数为 0，可考虑解绑或下线减负"
                            ),
                        }
                    )

        # 4. 接生婆健康扫描：臃肿待拆分模块 & 未工具化的公式资料模块
        skill_tags_set = {
            tag for b in active_balls if b.ball_type == "SKILL" for tag in b.domain_tags
        }
        for b in visible_active:
            if _is_bloated_multi_responsibility(b):
                midwife_candidates.append(
                    {
                        "candidate_id": f"SPLIT_{b.ball_id}",
                        "kind": "SPLIT_BLOATED",
                        "kind_label": "职责过重建议拆分",
                        "target_ball_id": b.ball_id,
                        "target_title": b.title,
                        "business_category": classify_capability_category(b, self._active_aspect_specs()),
                        "type_label": TYPE_LABELS.get(b.ball_type, "业务资料"),
                        "summary": f"《{b.title}》包含多类复合规则或条线（{len(b.content)} 字），建议一分为二拆成单一职责子模块",
                    }
                )
            if (
                b.ball_type == "DATA"
                and any(kw in b.content for kw in _FORMULA_HINT_KEYWORDS)
                and not (set(b.domain_tags) & skill_tags_set)
            ):
                midwife_candidates.append(
                    {
                        "candidate_id": f"FORGE_{b.ball_id}",
                        "kind": "FORGE_TOOL",
                        "kind_label": "可升级为自动计算工具",
                        "target_ball_id": b.ball_id,
                        "target_title": b.title,
                        "business_category": classify_capability_category(b, self._active_aspect_specs()),
                        "type_label": "业务资料",
                        "raw_policy_text": f"{b.title}：{b.content}",
                        "summary": f"《{b.title}》包含计算规则但尚无配套计算工具，建议一键孵化自动算子",
                    }
                )

        if prof.role_view != "boss":
            for candidate in midwife_candidates:
                candidate.pop("raw_policy_text", None)

        return {
            "user_id": user_id,
            "active_count": len(visible_active),
            "reaper_candidates": reaper_candidates,
            "midwife_candidates": midwife_candidates,
            "reaper_count": len(reaper_candidates),
            "midwife_count": len(midwife_candidates),
        }

    async def reap_module(
        self,
        actor_user_id: str,
        action: Literal["ARCHIVE", "MERGE"],
        target_ball_id: str,
        merge_into_ball_id: Optional[str] = None,
        reason: str = "",
    ) -> dict[str, Any]:
        target_ball = self._particles.get_ball(target_ball_id)
        if target_ball is None:
            raise KeyError(f"未找到待清理的能力模块: {target_ball_id}")

        actor_prof = self._ensure_manage_permission(actor_user_id, target_ball_id)

        affected_slots: list[str] = []
        if action == "ARCHIVE":
            if target_ball.status == "DEPRECATED":
                return {
                    "ok": True,
                    "action": "ARCHIVE",
                    "target_ball_id": target_ball_id,
                    "affected_slots": [],
                    "archived_ball": target_ball.model_dump(),
                    "worm_event": None,
                    "idempotent": True,
                    "summary": f"《{target_ball.title}》已经归档，无需重复操作",
                }
            updated_target = target_ball.model_copy(
                update={"status": "DEPRECATED", "version": target_ball.version + 1}
            )
            self._particles.register_ball(updated_target, record_to_vault=False)
            mem_dist = getattr(self._rt, "memory_distiller", None)
            cand_map = getattr(mem_dist, "_candidate_balls", None) if mem_dist is not None else None
            if isinstance(cand_map, dict) and target_ball_id in cand_map and isinstance(cand_map[target_ball_id], dict):
                cand_map[target_ball_id]["status"] = "DEPRECATED"
            for slot in self._containers.list_slots():
                changed = False
                if target_ball_id in slot.ball_ids:
                    slot.ball_ids = [
                        bid for bid in slot.ball_ids if bid != target_ball_id
                    ]
                    changed = True
                before_len = len(slot.borrowed_balls)
                slot.borrowed_balls = [
                    l for l in slot.borrowed_balls if l.ball_id != target_ball_id
                ]
                if len(slot.borrowed_balls) != before_len:
                    changed = True
                if changed:
                    affected_slots.append(slot.slot_id)

            worm_rec = self._vault.append_event(
                event_kind="MODULE_REAPED_ARCHIVED",
                subtree_root_id="root",
                actor_slot_id=actor_prof.slot_id,
                payload={
                    "actor_user_id": actor_user_id,
                    "target_ball_id": target_ball_id,
                    "target_title": target_ball.title,
                    "previous_status": target_ball.status,
                    "affected_slots": affected_slots,
                    "reason": reason or "手动淘汰下线归档",
                },
            )
            await self._pulse.publish(
                event_type="BALL_MINTED",
                node_id="node_board_root",
                subtree_root_id="root",
                severity="INFO",
                summary=f"能力模块《{target_ball.title}》已淘汰归档，并从 {len(affected_slots)} 个岗位解绑",
                payload={"target_ball_id": target_ball_id, "action": "ARCHIVE"},
            )
            return {
                "ok": True,
                "action": "ARCHIVE",
                "target_ball_id": target_ball_id,
                "affected_slots": affected_slots,
                "archived_ball": updated_target.model_dump(),
                "worm_event": worm_rec.model_dump(),
                "summary": f"已将《{target_ball.title}》淘汰归档，并自动从 {len(affected_slots)} 个岗位移除",
            }

        # action == "MERGE"
        if target_ball.status == "DEPRECATED":
            raise ValueError("已归档模块不能再次合并，请先完成授权恢复")
        if not merge_into_ball_id or merge_into_ball_id == target_ball_id:
            raise ValueError("执行合并去重时必须指定不同于目标的 merge_into_ball_id")
        keep_ball = self._particles.get_ball(merge_into_ball_id)
        if keep_ball is None:
            raise KeyError(f"未找到目标保留模块: {merge_into_ball_id}")

        self._ensure_manage_permission(actor_user_id, merge_into_ball_id)
        if keep_ball.status != "ACTIVE":
            raise PermissionError("候选模块须先独立审核发布，不能通过合并自动启用")
        if keep_ball.ball_type != target_ball.ball_type:
            raise ValueError("只能合并相同类型的能力模块")

        merged_tags = list(
            dict.fromkeys([*keep_ball.domain_tags, *target_ball.domain_tags])
        )
        merged_owners = list(
            dict.fromkeys([*keep_ball.owner_slot_ids, *target_ball.owner_slot_ids])
        )
        upgraded_keep = keep_ball.model_copy(
            update={
                "domain_tags": merged_tags,
                "owner_slot_ids": merged_owners,
                "version": keep_ball.version + 1,
                "status": "ACTIVE",
            }
        )
        deprecated_target = target_ball.model_copy(
            update={"status": "DEPRECATED", "version": target_ball.version + 1}
        )
        self._particles.register_ball(upgraded_keep, record_to_vault=False)
        self._particles.register_ball(deprecated_target, record_to_vault=False)
        mem_dist = getattr(self._rt, "memory_distiller", None)
        cand_map = getattr(mem_dist, "_candidate_balls", None) if mem_dist is not None else None
        if isinstance(cand_map, dict) and target_ball_id in cand_map and isinstance(cand_map[target_ball_id], dict):
            cand_map[target_ball_id]["status"] = "DEPRECATED"

        for slot in self._containers.list_slots():
            had_target = target_ball_id in slot.ball_ids
            had_borrowed = any(l.ball_id == target_ball_id for l in slot.borrowed_balls)
            if had_target or had_borrowed:
                slot.ball_ids = [bid for bid in slot.ball_ids if bid != target_ball_id]
                slot.borrowed_balls = [
                    l for l in slot.borrowed_balls if l.ball_id != target_ball_id
                ]
                if had_target and merge_into_ball_id not in slot.ball_ids:
                    slot.ball_ids.append(merge_into_ball_id)
                affected_slots.append(slot.slot_id)

        worm_rec = self._vault.append_event(
            event_kind="MODULE_REAPED_MERGED",
            subtree_root_id="root",
            actor_slot_id=actor_prof.slot_id,
            payload={
                "actor_user_id": actor_user_id,
                "target_ball_id": target_ball_id,
                "merge_into_ball_id": merge_into_ball_id,
                "previous_status": target_ball.status,
                "affected_slots": affected_slots,
                "reason": reason or "合并重复模块并保留主版本",
            },
        )
        await self._pulse.publish(
            event_type="BALL_MINTED",
            node_id="node_board_root",
            subtree_root_id="root",
            severity="SUCCESS",
            summary=(
                f"重复模块《{target_ball.title}》已合并至《{upgraded_keep.title} (v{upgraded_keep.version})》，"
                f"同步迁移 {len(affected_slots)} 个岗位"
            ),
            payload={
                "target_ball_id": target_ball_id,
                "merge_into_ball_id": merge_into_ball_id,
                "action": "MERGE",
            },
        )
        return {
            "ok": True,
            "action": "MERGE",
            "target_ball_id": target_ball_id,
            "merge_into_ball_id": merge_into_ball_id,
            "affected_slots": affected_slots,
            "kept_ball": upgraded_keep.model_dump(),
            "archived_ball": deprecated_target.model_dump(),
            "worm_event": worm_rec.model_dump(),
            "summary": (
                f"已将《{target_ball.title}》合并到《{upgraded_keep.title}》，"
                f"原冗余模块已归档，相关岗位已无缝迁移"
            ),
        }

    async def auto_reap_sweep(self, actor_user_id: str) -> dict[str, Any]:
        prof = self._containers.get_profile(actor_user_id)
        if prof.role_view not in ("leader", "manager", "boss"):
            raise PermissionError("仅主管或管理层可执行一键全局清理")

        # 1. 触发全岗位过期借用清理
        purged_leases = 0
        for sid in list(self._containers._slots.keys()):
            before = len(self._containers._slots[sid].borrowed_balls)
            self._containers._purge_expired_leases(sid)
            after = len(self._containers._slots[sid].borrowed_balls)
            purged_leases += max(0, before - after)

        # 2. 自动合并高相似度重复项 (>= 0.82)
        scan = self.scan_lifecycle_health(actor_user_id)
        merged_items: list[dict[str, Any]] = []
        dropped_already: set[str] = set()
        for cand in scan["reaper_candidates"]:
            if cand.get("kind") != "DUPLICATE_SIMILAR":
                continue
            if float(cand.get("similarity", 0.0)) < 0.82:
                continue
            drop_id = str(cand["target_ball_id"])
            keep_id = str(cand["merge_into_ball_id"])
            if drop_id in dropped_already or keep_id in dropped_already:
                continue
            try:
                res = await self.reap_module(
                    actor_user_id=actor_user_id,
                    action="MERGE",
                    target_ball_id=drop_id,
                    merge_into_ball_id=keep_id,
                    reason="一键自动合并高相似度重复模块",
                )
                merged_items.append(res)
                dropped_already.add(drop_id)
            except PermissionError:
                continue

        return {
            "ok": True,
            "purged_expired_leases": purged_leases,
            "merged_duplicates_count": len(merged_items),
            "merged_items": merged_items,
            "summary": (
                f"清理完成：回收过期授权 {purged_leases} 条，"
                f"自动合并高度重复模块 {len(merged_items)} 组"
            ),
        }

    async def restore_module(
        self,
        actor_user_id: str,
        ball_id: str,
        target_slot_id: Optional[str] = None,
        *,
        independent_approval: bool = False,
        approved_source_hash: Optional[str] = None,
        independent_samples: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        ball = self._particles.get_ball(ball_id)
        if ball is None:
            raise KeyError(f"未找到待恢复的能力模块: {ball_id}")
        actor_prof = self._ensure_manage_permission(actor_user_id, ball_id)

        requires_independent_review = False
        if ball.status == "CANDIDATE":
            requires_independent_review = True
        elif ball.status == "DEPRECATED":
            for record in reversed(self._vault.read_records()):
                payload = record.payload
                if (
                    record.event_kind
                    in ("MODULE_REAPED_ARCHIVED", "MODULE_REAPED_MERGED")
                    and payload.get("target_ball_id") == ball_id
                ):
                    if payload.get("previous_status") == "DEPRECATED":
                        continue
                    if payload.get("previous_status") != "ACTIVE":
                        requires_independent_review = True
                    break
                if (
                    record.event_kind == "BALL_MITOSIS_COMPLETED"
                    and payload.get("parent_ball_id") == ball_id
                ):
                    if payload.get("previous_parent_status") != "ACTIVE":
                        requires_independent_review = True
                    break
            else:
                requires_independent_review = True

        if requires_independent_review:
            proposer_id = self._resolve_proposer_id(ball_id)
            if proposer_id and actor_user_id == proposer_id:
                raise PermissionError("发起人不得自审启用自己提议的候选模块")
            if not independent_approval:
                raise PermissionError(
                    "候选或未验证归档模块须通过独立审批（independent_approval=True），不能直接恢复上线"
                )
            if actor_prof.role_view not in ("leader", "manager", "boss"):
                raise PermissionError("仅主管或管理层可执行独立审批恢复")
            if ball.ball_type == "SKILL":
                if not ball.executable_code_path:
                    raise PermissionError("候选计算工具缺少可执行脚本实现，禁止恢复启用")
                settings = getattr(self._rt, "settings", None)
                sandbox_dir = Path(
                    getattr(settings, "sandbox_workspace_dir", "/tmp/arachne_sandbox_workspace")
                )
                script_p = Path(ball.executable_code_path)
                if not script_p.is_absolute():
                    script_p = sandbox_dir / script_p
                code_txt = script_p.read_text(encoding="utf-8")
                actual_hash = hashlib.sha256(code_txt.encode()).hexdigest()
                if not approved_source_hash or approved_source_hash != actual_hash:
                    raise ValueError("候选技能恢复校验失败：源码哈希与审核哈希不匹配")
                if not independent_samples or len(independent_samples) < 3:
                    raise ValueError("候选技能独立审批恢复至少需要 3 组独立业务样本")
                for s in independent_samples:
                    if (
                        not isinstance(s, dict)
                        or not isinstance(s.get("input_payload"), dict)
                        or "expected_output" not in s
                        or s["expected_output"] is None
                    ):
                        raise ValueError("每组独立审批样本均须包含 input_payload 与明确的期望输出")
                    if not _has_meaningful_expected_output(s.get("expected_output")):
                        raise ValueError("每组独立审批样本均须包含明确的期望输出")
                    json.dumps(s, allow_nan=False)
                keys = [
                    json.dumps(s["input_payload"], sort_keys=True, allow_nan=False)
                    for s in independent_samples
                ]
                prior_keys: set[str] = set()
                arena = getattr(self._rt, "arena", None)
                if arena is not None:
                    matched_prop_ids: set[str] = set()
                    for cand_pid, cand in (getattr(arena, "_candidates", {}) or {}).items():
                        if not isinstance(cand, dict) or cand.get("ball_id") != ball_id:
                            continue
                        matched_prop_ids.add(str(cand_pid))
                        for sample_key in ("default_samples", "samples"):
                            for ds in cand.get(sample_key) or []:
                                if isinstance(ds, dict) and isinstance(ds.get("input_payload"), dict):
                                    prior_keys.add(
                                        json.dumps(ds["input_payload"], sort_keys=True, allow_nan=False)
                                    )
                    for rep in getattr(arena, "_reports", []) or []:
                        if (
                            getattr(rep, "minted_ball_id", None) == ball_id
                            or getattr(rep, "proposal_id", None) in matched_prop_ids
                        ):
                            for sr in getattr(rep, "sample_results", []) or []:
                                inp = (
                                    sr.get("input_payload")
                                    if isinstance(sr, dict)
                                    else getattr(sr, "input_payload", None)
                                )
                                if isinstance(inp, dict):
                                    prior_keys.add(
                                        json.dumps(inp, sort_keys=True, allow_nan=False)
                                    )
                if len(set(keys)) < 3 or not (set(keys) - prior_keys):
                    raise ValueError("独立审批样本须包含至少 3 组不同的输入载荷，且不得仅重放合成基准样本")
                sandbox_ast_guard(code_txt)
                outputs = run_skill_in_isolated_subprocess(
                    script_path=script_p,
                    sandbox_dir=sandbox_dir,
                    input_payloads=[s["input_payload"] for s in independent_samples],
                    timeout_seconds=float(getattr(settings, "sandbox_timeout_seconds", 3.0)),
                )
                for idx, sample in enumerate(independent_samples):
                    out = outputs[idx] if idx < len(outputs) else {}
                    if not out.get("ok") or not NormalizedResultComparator.is_equivalent(
                        sample.get("expected_output"), out.get("output")
                    ):
                        raise ValueError(f"独立审批样本 #{idx + 1} 净室执行未通过校验")

        auth_svc = self._get_auth_custody()
        if target_slot_id:
            requested_slots = [self._containers.get_slot(target_slot_id).slot_id]
        else:
            valid_slots = {slot.slot_id for slot in self._containers.list_slots()}
            requested_slots = [
                slot_id for slot_id in ball.owner_slot_ids if slot_id in valid_slots
            ]
            if not requested_slots:
                requested_slots = [actor_prof.slot_id]
        for slot_id in requested_slots:
            if hasattr(auth_svc, "assert_can_manage_target_slot"):
                auth_svc.assert_can_manage_target_slot(actor_user_id, slot_id)
            elif actor_prof.role_view != "boss":
                raise PermissionError("缺少目标岗位管理权校验，不能恢复挂载")

        restored = ball.model_copy(
            update={"status": "ACTIVE", "version": ball.version + 1}
        )
        self._particles.register_ball(restored, record_to_vault=False)
        mem_dist = getattr(self._rt, "memory_distiller", None)
        cand_map = getattr(mem_dist, "_candidate_balls", None) if mem_dist is not None else None
        if isinstance(cand_map, dict) and ball_id in cand_map and isinstance(cand_map[ball_id], dict):
            cand_map[ball_id]["status"] = "ACTIVE"
            cand_map[ball_id]["reviewed_by"] = actor_user_id
            cand_map[ball_id]["decided_at"] = datetime.now(timezone.utc).isoformat()
        mounted_slots = []
        for slot_id in requested_slots:
            self._containers.attach_ball_to_slot(slot_id, ball_id)
            mounted_slots.append(slot_id)

        scoring = getattr(self._rt, "scoring", None)
        if restored.ball_type == "SKILL" and scoring is not None and hasattr(scoring, "refresh_slot_skill_coverage"):
            for sid in mounted_slots:
                try:
                    scoring.refresh_slot_skill_coverage(sid, self._particles)
                except Exception:
                    pass

        worm_rec = self._vault.append_event(
            event_kind="CANDIDATE_INDEPENDENTLY_APPROVED_RESTORE" if requires_independent_review else "MODULE_RESTORED",
            subtree_root_id="root",
            actor_slot_id=actor_prof.slot_id,
            payload={
                "actor_user_id": actor_user_id,
                "ball_id": ball_id,
                "mounted_slots": mounted_slots,
                "independent_approval": independent_approval,
            },
        )
        return {
            "ok": True,
            "restored_ball": restored.model_dump(),
            "mounted_slots": mounted_slots,
            "worm_event": worm_rec.model_dump(),
            "summary": f"已恢复启用《{restored.title}》，并挂载至 {len(mounted_slots)} 个岗位",
        }
