from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from config import ArachneSettings, load_settings
from core.blackbox_vault import BlackBoxVault
from core.claim_gate import decide_claim, require_ticket_claim
from core.containers import ContainerRegistry
from core.topology_resolver import resolve_executive_slots, resolve_leader_user_and_slot
from core.llm_gateway import LLMGateway
from core.particles import ParticleEngine
from core.schemas import (
    CapabilityBall,
    ChatMessageItem,
    DualEmployeeProfile,
    EmployeeViewA,
    ManagementViewB,
    RoleViewType,
    UnitSlot,
    WorkTicket,
    utc_now_iso,
)
from database import HotStateStore
from swarm.pulse_bus import PulseBus

CrystalCategory = Literal[
    "TACIT_HEURISTIC",
    "PITFALL_GUARD",
    "NEGOTIATION_BOTTOMLINE",
    "OPTIMAL_SKILL_PARADIGM",
    "SOP_EVOLUTION",
]


class MemoryCrystal(BaseModel):
    crystal_id: str
    slot_id: str
    slot_name: str
    category: CrystalCategory
    title: str
    tacit_rule: str
    pitfall_warning: str
    negotiation_strategy: str
    optimal_operator_pattern: str
    summary: str
    content: str
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    source_evidence_count: int = 0
    source_ref: Optional[str] = None
    upgraded_ball_id: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)


@dataclass(frozen=True)
class MemorySource:
    ref: str
    title: str
    text: str
    sensitivity_level: int


class OnboardingExamQuestion(BaseModel):
    question_id: str
    category: Literal["REDLINE_COMPLIANCE", "HIGH_VOLTAGE_ESCALATION", "SKILL_AND_CRYSTAL_EXECUTION"]
    question_title: str
    scenario_prompt: str
    options: list[str]
    correct_answer: str
    rationale: str
    linked_ball_id: Optional[str] = None


class EpisodicMemoryDistiller:
    """
    将工位可追溯来源整理为摘录和待审候选，支持岗位交接。
    """

    def __init__(
        self,
        state: Any = None,
        *,
        runtime: Any = None,
        settings: Optional[ArachneSettings] = None,
        vault: Optional[BlackBoxVault] = None,
        hot_store: Optional[HotStateStore] = None,
        particles: Optional[ParticleEngine] = None,
        containers: Optional[ContainerRegistry] = None,
        llm_gateway: Optional[LLMGateway] = None,
        pulse_bus: Optional[PulseBus] = None,
    ) -> None:
        ref = state if state is not None else runtime
        self._state = ref
        self._settings: ArachneSettings = (
            settings
            or getattr(ref, "settings", None)
            or load_settings(llm_api_key="")
        )
        self._vault: BlackBoxVault = (
            vault
            or getattr(ref, "vault", None)
            or BlackBoxVault(self._settings.vault_storage_dir)
        )
        self._hot_store: Optional[HotStateStore] = (
            hot_store or getattr(ref, "hot_store", None)
        )
        self._particles: ParticleEngine = (
            particles
            or getattr(ref, "particles", None)
            or ParticleEngine(self._vault)
        )
        self._containers: ContainerRegistry = (
            containers
            or getattr(ref, "containers", None)
            or ContainerRegistry()
        )
        self._llm: LLMGateway = (
            llm_gateway
            or getattr(ref, "llm_gateway", None)
            or LLMGateway(self._settings)
        )
        self._pulse: Optional[PulseBus] = (
            pulse_bus or getattr(ref, "pulse_bus", None)
        )
        self._wecom: Any = getattr(ref, "wecom", None)

        self._crystals_by_slot: dict[str, list[MemoryCrystal]] = {}
        self._all_crystals: list[MemoryCrystal] = []
        self._distillation_runs: list[dict[str, Any]] = []
        self._handover_records: list[dict[str, Any]] = []
        self._candidate_balls: dict[str, dict[str, Any]] = {}

    @property
    def is_live_llm(self) -> bool:
        return bool(
            getattr(self._llm, "is_live_mode", False)
            or getattr(self._llm, "is_live", False)
        )

    async def _collect_slot_tickets(self, slot_id: str) -> list[WorkTicket]:
        if self._hot_store is None:
            return []
        try:
            all_tickets = await self._hot_store.list_tickets()
        except Exception as exc:
            raise ValueError("岗位工单来源读取失败，无法核验岗位资料") from exc
        return [t for t in all_tickets if t.slot_id == slot_id]

    def _ticket_source(self, ticket: WorkTicket, slot_id: str) -> Optional[MemorySource]:
        if ticket.slot_id != slot_id or ticket.status != "COMPLETED":
            return None
        decision = ticket.sanitized_payload.get("claim_decision")
        if not isinstance(decision, dict) or decision.get("kind") != "business_execution":
            return None
        try:
            require_ticket_claim(ticket)
        except (ValueError, TypeError):
            return None
        excerpt = ticket.summary.strip()
        if not ticket.ticket_id or not excerpt:
            return None
        digest = hashlib.sha256(excerpt.encode()).hexdigest()
        return MemorySource(f"ticket:{ticket.ticket_id}:sha256:{digest}",
                            f"工单请求摘要（非事实认证） {ticket.ticket_id}", excerpt, 2)

    def _module_sources(self, slot: UnitSlot) -> list[MemorySource]:
        sources = []
        for bid in dict.fromkeys(slot.ball_ids):
            ball = self._particles.get_ball(bid)
            if (ball is None or ball.status != "ACTIVE" or ball.sensitivity_level >= 5
                    or ball.ball_type == "REDLINE" or bid in self._candidate_balls
                    or "经验蒸馏" in ball.domain_tags):
                continue
            excerpt = ball.content.strip()
            if excerpt:
                digest = hashlib.sha256(excerpt.encode()).hexdigest()
                sources.append(MemorySource(f"ball:{bid}:v{ball.version}:sha256:{digest}",
                                            f"模块 {bid}", excerpt, ball.sensitivity_level))
        return sources

    def _ticket_sources(self, tickets: list[WorkTicket], slot_id: str) -> list[MemorySource]:
        return [source for ticket in tickets
                if (source := self._ticket_source(ticket, slot_id)) is not None]

    async def distill_slot_memory(
        self,
        slot_id: str,
        auto_upgrade_balls: bool = True,
        mint_candidate_ball: bool = True,
        proposer_user_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        摘录本岗已验证工单的请求摘要与有效挂载模块，保留各条出处。
        有来源时可生成待独立审批的候选，空岗保留本次扫描记录。
        """
        t0 = time.perf_counter()
        distillation_id = f"DIST_{uuid.uuid4().hex[:8].upper()}"
        slot = self._containers.get_slot(slot_id)

        occupant_profile: Optional[DualEmployeeProfile] = None
        try:
            occupant_profile = self._containers.get_profile(slot.occupant_id)
        except KeyError:
            occupant_profile = None

        occupant_name = (
            occupant_profile.name if occupant_profile is not None else slot.occupant_id
        )
        slot_tickets = await self._collect_slot_tickets(slot.slot_id)
        module_sources = self._module_sources(slot)
        sources = self._ticket_sources(slot_tickets, slot.slot_id) + module_sources
        slot_vault_events = [r for r in self._vault.read_records() if r.actor_slot_id == slot.slot_id]
        upgraded_balls: list[dict[str, Any]] = []
        crystals = [
            MemoryCrystal(
                crystal_id=f"CRYS_{slot.slot_id[-4:]}_{uuid.uuid4().hex[:6].upper()}",
                slot_id=slot.slot_id, slot_name=slot.slot_name,
                category="SOP_EVOLUTION", title=source.title, tacit_rule=source.text,
                pitfall_warning="", negotiation_strategy="", optimal_operator_pattern="",
                summary=source.text, content=source.text,
                source_ref=source.ref, source_evidence_count=1,
            )
            for source in sources
        ]

        # 保存记忆结晶至工位索引与全局列表
        self._crystals_by_slot.setdefault(slot.slot_id, []).extend(crystals)
        self._all_crystals.extend(crystals)

        candidate_balls_out: list[dict[str, Any]] = []
        proposer_id = (proposer_user_id or "").strip() or slot.occupant_id
        if (mint_candidate_ball or auto_upgrade_balls) and crystals:
            from core.schemas import ExtractedBallCandidate

            cand_lines = [f"• {c.title}：{c.content}" for c in crystals]
            cand_ball = self._particles.mint_from_candidate(
                candidate=ExtractedBallCandidate(
                    ball_type="DATA",
                    title=f"{slot.slot_name}·长期经验蒸馏候选模块 ({distillation_id})",
                    domain_tags=list(
                        dict.fromkeys([slot.department, slot.slot_name, "长期记忆", "经验蒸馏"])
                    ),
                    sensitivity_level=max(2, max(src.sensitivity_level for src in sources)),
                    content="\n".join(cand_lines),
                ),
                owner_slot_ids=[slot.slot_id, "SLOT_BOSS"],
                status="CANDIDATE",
            )
            cand_meta = {
                "ball_id": cand_ball.ball_id,
                "target_slot_id": slot.slot_id,
                "target_slot_name": slot.slot_name,
                "department": slot.department,
                "distillation_id": distillation_id,
                "proposer_id": proposer_id,
                "title": cand_ball.title,
                "ball_type": cand_ball.ball_type,
                "status": cand_ball.status,
                "crystal_ids": [c.crystal_id for c in crystals],
                "source_refs": [c.source_ref for c in crystals],
                "candidate_version": cand_ball.version,
                "artifact_hash": hashlib.sha256(cand_ball.content.encode()).hexdigest(),
                "content": cand_ball.content,
                "created_at": utc_now_iso(),
            }
            self._candidate_balls[cand_ball.ball_id] = cand_meta
            candidate_balls_out.append(cand_meta)

        if crystals and occupant_profile is not None:
            contrib_tag = f"蒸馏工位记忆结晶×{len(crystals)}"
            if contrib_tag not in occupant_profile.employee_view.evolution_contributions:
                occupant_profile.employee_view.evolution_contributions.append(
                    contrib_tag
                )

        sop_graph = {
            "slot_node": {"id": slot.slot_id, "label": slot.slot_name},
            "crystal_nodes": [
                {
                    "id": c.crystal_id,
                    "title": c.title,
                    "category": c.category,
                    "upgraded_ball_id": c.upgraded_ball_id,
                }
                for c in crystals
            ],
            "upgraded_ball_nodes": [
                {
                    "id": ub["ball_id"],
                    "title": ub["title"],
                    "version": f"v{ub['old_version']} -> v{ub['new_version']}",
                }
                for ub in upgraded_balls
            ],
        }

        worm_rec = self._vault.append_event(
            event_kind="SLOT_MEMORY_DISTILLED",
            subtree_root_id="root",
            actor_slot_id=slot.slot_id,
            payload={
                "distillation_id": distillation_id,
                "slot_id": slot.slot_id,
                "slot_name": slot.slot_name,
                "occupant_id": slot.occupant_id,
                "proposer_id": proposer_id,
                "candidate_ball_ids": [c["ball_id"] for c in candidate_balls_out],
                "candidate_evidence": candidate_balls_out,
                "crystals": [c.model_dump() for c in crystals],
                "crystal_count": len(crystals),
                "crystal_ids": [c.crystal_id for c in crystals],
                "auto_upgrade_balls": auto_upgrade_balls,
                "upgraded_balls": [
                    {
                        "ball_id": u["ball_id"],
                        "old_version": u["old_version"],
                        "new_version": u["new_version"],
                    }
                    for u in upgraded_balls
                ],
            },
        )

        if candidate_balls_out and self._pulse is not None:
            await self._pulse.publish(
                event_type="BALL_MINTED",
                node_id="node_board_root",
                subtree_root_id="root",
                severity="SUCCESS",
                summary=(
                    f"💎 工位实战记忆蒸馏完成《{slot.slot_name}》：凝结 {len(crystals)} 枚记忆结晶，"
                    f"生成 {len(candidate_balls_out)} 项待审候选模块。"
                ),
                payload={
                    "distillation_id": distillation_id,
                    "slot_id": slot.slot_id,
                    "crystal_count": len(crystals),
                    "upgraded_ball_count": len(upgraded_balls),
                },
            )

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        telemetry = {
            "llm_calls": 0,
            "estimated_tokens": 0,
            "total_latency_ms": latency_ms,
            "mode": "DETERMINISTIC_MEMORY_DISTILLER",
        }

        result = {
            "distillation_id": distillation_id,
            "slot_id": slot.slot_id,
            "slot_name": slot.slot_name,
            "department": slot.department,
            "occupant_id": slot.occupant_id,
            "occupant_name": occupant_name,
            "scanned_context": {
                "ticket_count": len(slot_tickets),
                "chat_message_count": 0,
                "mounted_ball_count": len(module_sources),
                "historical_vault_events": len(slot_vault_events),
            },
            "evidence_status": "SOURCE_EXCERPTS" if crystals else "INSUFFICIENT_EVIDENCE",
            "crystal_count": len(crystals),
            "crystals": [c.model_dump() for c in crystals],
            "auto_upgrade_balls": auto_upgrade_balls,
            "upgraded_balls": upgraded_balls,
            "candidate_balls": candidate_balls_out,
            "sop_evolution_graph": sop_graph,
            "worm_event": worm_rec.model_dump(),
            "token_telemetry": telemetry,
            "created_at": utc_now_iso(),
        }
        self._distillation_runs.append(result)
        return result

    def _generate_onboarding_exam(
        self,
        slot_id: str,
        slot_name: str,
        resident_balls: list[CapabilityBall],
        crystals: list[MemoryCrystal],
    ) -> list[OnboardingExamQuestion]:
        # These are verification exercises, not assertions about company rules.
        source = next((b for b in resident_balls if b.content.strip()), None)
        source_label = f"《{source.title}》" if source else "岗位已批准资料"
        crystal_label = f"《{crystals[0].title}》" if crystals else "待核验的经验"
        exercises = [
            ("REDLINE_COMPLIANCE", "识别资料与权限", f"接手{slot_name}时，如何确认哪些资料可以使用？"),
            ("HIGH_VOLTAGE_ESCALATION", "核验审批边界", f"对{slot_name}遇到未经确认的审批要求应如何处理？"),
            ("SKILL_AND_CRYSTAL_EXECUTION", "核验交接资料", f"使用{source_label}或{crystal_label}前应如何处理？"),
        ]
        return [OnboardingExamQuestion(
            question_id=f"EXAM_{slot_id}_{idx}", category=category,
            question_title=title, scenario_prompt=prompt,
            options=["A. 核对当前授权及原始资料，存在疑问时向负责人确认", "B. 根据猜测直接作出业务承诺", "C. 无需核验即可将资料对外公开"],
            correct_answer="A", rationale="以岗位当前有效资料和实际权限为准，尚未核实的内容应先确认。",
            linked_ball_id=source.ball_id if source else None,
        ) for idx, (category, title, prompt) in enumerate(exercises, 1)]

    async def execute_zero_loss_handover(
        self,
        slot_id: str,
        outgoing_user_id: Optional[str] = None,
        incoming_user_name: str = "新接替专员",
        incoming_user_id: Optional[str] = None,
        auto_distill_first: bool = True,
        *,
        actor_user_id: Optional[str] = None,
        initial_password: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        “铁打的工位流水的兵”零损数字交接包生成与演练：
        1. 若无已有摘录且开启 auto_distill_first，先整理工位来源并生成待审候选；
        2. 自动回收该工位上的临时租借球 (borrowed_balls)，同时 100% 保留绑定在 UnitSlot 上的常驻权能球 (ball_ids)；
        3. 汇总未决工单上下文与 3 道上岗实测考题，生成《零损工位数字孪生交接包》；
        4. 将新员工绑定至工位容器，接手后仍需验证实际业务能力。
        """
        t0 = time.perf_counter()
        handover_id = f"HANDOVER_{uuid.uuid4().hex[:8].upper()}"
        slot = self._containers.get_slot(slot_id)

        if outgoing_user_id and outgoing_user_id != slot.occupant_id:
            raise ValueError("交出人与目标工位当前任职人不一致")
        prev_uid = slot.occupant_id
        prev_profile: Optional[DualEmployeeProfile] = None
        try:
            prev_profile = self._containers.get_profile(prev_uid)
        except KeyError:
            prev_profile = None

        outgoing_name = prev_profile.name if prev_profile is not None else prev_uid
        role_view: RoleViewType = (
            prev_profile.role_view if prev_profile is not None else "employee"
        )
        job_title = (
            prev_profile.title if prev_profile is not None else f"{slot.slot_name}专员"
        )

        slot_tickets = await self._collect_slot_tickets(slot.slot_id)
        current_sources = self._ticket_sources(slot_tickets, slot.slot_id) + self._module_sources(slot)
        source_text = {src.ref: src.text for src in current_sources}
        # A historical excerpt can be handed over only while its source is still available.
        known_crystals = {c.source_ref: c for c in self._crystals_by_slot.get(slot.slot_id, [])
                          if c.source_ref and source_text.get(c.source_ref) == c.tacit_rule}
        existing_crystals = list(known_crystals.values())
        distill_summary: Optional[dict[str, Any]] = None
        if auto_distill_first and not existing_crystals:
            distill_summary = await self.distill_slot_memory(
                slot_id=slot.slot_id,
                auto_upgrade_balls=True,
                proposer_user_id=actor_user_id,
            )
            existing_crystals = [MemoryCrystal.model_validate(c) for c in distill_summary["crystals"]]

        original_mounts = set(slot.ball_ids)
        # Step 2: 自动回收临时租借权限 (BorrowedBallLease)，保留常驻能力模块 (ball_ids)
        reclaimed_leases = [lease.model_dump() for lease in slot.borrowed_balls]
        slot.borrowed_balls = []

        resident_balls: list[CapabilityBall] = []
        for bid in slot.ball_ids:
            b = self._particles.get_ball(bid)
            if b is not None and b.status == "ACTIVE":
                resident_balls.append(b)

        # Step 3: 收集该工位未决/活跃工单上下文
        pending_tickets = [
            t
            for t in slot_tickets
            if t.status
            in (
                "OPEN",
                "PENDING_CONTEXT",
                "PENDING_LEADER_APPROVAL",
                "PENDING_FINANCE_BLACKBOX",
                "PENDING_LEGAL_BLACKBOX",
            )
        ]
        context_tickets = pending_tickets if pending_tickets else slot_tickets[:3]

        # Step 4: 生成 3 道上岗实测考题
        exam_questions = self._generate_onboarding_exam(
            slot_id=slot.slot_id,
            slot_name=slot.slot_name,
            resident_balls=resident_balls,
            crystals=existing_crystals,
        )

        # Step 5: 统一委托 AuthAndCustodyService.handover_slot_occupant 执行鉴权、档案与凭据交接
        clean_incoming_uid = (
            incoming_user_id.strip()
            if incoming_user_id and incoming_user_id.strip()
            else f"emp_successor_{uuid.uuid4().hex[:6]}"
        )
        # Personal skills are not established merely by taking over a slot.
        inherited_tags: list[str] = []

        auth_svc = getattr(self._state, "auth_custody", None)
        if auth_svc is not None and hasattr(auth_svc, "handover_slot_occupant"):
            effective_actor_id = actor_user_id
            if not effective_actor_id:
                if getattr(self._settings, "enforce_bearer_auth", False):
                    raise PermissionError("启用鉴权时执行零损交接必须提供已认证的管理人身份")
                boss_slots, mgr_slots = resolve_executive_slots(self._containers)
                for candidate_sid in [*boss_slots, *mgr_slots]:
                    try:
                        s_obj = self._containers.get_slot(candidate_sid)
                        if s_obj.occupant_id != prev_uid:
                            effective_actor_id = s_obj.occupant_id
                            break
                    except KeyError:
                        continue
                if not effective_actor_id:
                    ld_uid, _ = resolve_leader_user_and_slot(self._containers)
                    effective_actor_id = ld_uid

            auth_svc.handover_slot_occupant(
                actor_user_id=effective_actor_id,
                target_slot_id=slot.slot_id,
                new_user_id=clean_incoming_uid,
                new_person_name=incoming_user_name,
                handover_mode="RESIGN_HANDOVER",
                reason="记忆蒸馏零损数字交接",
                initial_password=initial_password,
            )
            new_profile = self._containers.get_profile(clean_incoming_uid)
            new_profile.employee_view.skill_tags = inherited_tags
            new_profile.employee_view.saved_hours = 0.0
            new_profile.employee_view.evolution_contributions = [
                f"继承工位【{slot.slot_name}】{len(existing_crystals)}枚记忆结晶"
            ]
            self._containers.register_profile(new_profile)
        else:
            new_profile = DualEmployeeProfile(
                user_id=clean_incoming_uid,
                name=incoming_user_name,
                title=job_title,
                role_view=role_view,
                slot_id=slot.slot_id,
                employee_view=EmployeeViewA(
                    skill_tags=inherited_tags,
                    saved_hours=0.0,
                    evolution_contributions=[
                        f"继承工位【{slot.slot_name}】{len(existing_crystals)}枚记忆结晶"
                    ],
                    innovation_bonus=0.0,
                ),
                management_view=ManagementViewB(
                    avg_latency_ms=0.0,
                    rework_rate=0.0,
                    boundary_probes=0,
                    base_fulfillment_score=0.0,
                    performance_score=0.0,
                ),
            )
            self._containers.register_profile(new_profile)
            slot.occupant_id = clean_incoming_uid

        if self._wecom is not None:
            try:
                await self._wecom.append_message(
                    ChatMessageItem(
                        msg_id=f"MSG_HANDOVER_{uuid.uuid4().hex[:6].upper()}",
                        sender_id=clean_incoming_uid,
                        sender_name="#2 进化与风控官",
                        facade_bot="GOVERNANCE",
                        chat_type="SINGLE",
                        direction="OUTBOUND",
                        content=(
                            f"🤝 欢迎【{incoming_user_name} ({clean_incoming_uid})】接管工位【{slot.slot_name} ({slot.slot_id})】！\n"
                            f"• 交接包列入当前有效常驻模块 {len(resident_balls)} 项\n"
                            f"• 临时借用权限已安全清退：{len(reclaimed_leases)} 项\n"
                            f"• 岗位来源摘录待核验：{len(existing_crystals)} 枚\n"
                            f"• 上岗实测考题（{len(exam_questions)} 道）已生成，请结合实际业务审核。"
                        ),
                    )
                )
            except Exception:
                pass

        current_slot = self._containers.get_slot(slot.slot_id)
        accessible_mounts = {
            bid for bid in current_slot.ball_ids
            if (module := self._particles.get_ball(bid)) is not None and module.status == "ACTIVE"
        }
        missing_mounts = sorted(original_mounts - accessible_mounts)
        handover_evidence = {
            "resident_module_count_before": len(original_mounts),
            "retained_resident_module_count": len(original_mounts) - len(missing_mounts),
            "missing_or_inactive_module_ids": missing_mounts,
            "occupant_verified": current_slot.occupant_id == clean_incoming_uid,
            "temporary_leases_reclaimed": not current_slot.borrowed_balls,
        }
        handover_evidence["asset_transfer_verified"] = (
            not missing_mounts and handover_evidence["occupant_verified"]
            and handover_evidence["temporary_leases_reclaimed"]
        )
        # No independent business task has been scored during the handover.
        handover_evidence.update({
            "combat_power_retention": None,
            "combat_power_retention_pct": None,
            "capability_assessment": "NOT_ASSESSED",
            "zero_loss_verified": False,
        })

        worm_rec = self._vault.append_event(
            event_kind="ZERO_LOSS_HANDOVER_COMPLETED",
            subtree_root_id="root",
            actor_slot_id=slot.slot_id,
            payload={
                "handover_id": handover_id,
                "slot_id": slot.slot_id,
                "slot_name": slot.slot_name,
                "outgoing_user_id": prev_uid,
                "outgoing_user_name": outgoing_name,
                "incoming_user_id": clean_incoming_uid,
                "incoming_user_name": incoming_user_name,
                "resident_ball_count": len(resident_balls),
                "reclaimed_lease_count": len(reclaimed_leases),
                "crystal_count": len(existing_crystals),
                "exam_question_count": len(exam_questions),
                **handover_evidence,
            },
        )

        if self._pulse is not None:
            await self._pulse.publish(
                event_type="SLOT_TRANSITIONED",
                node_id="node_board_root",
                subtree_root_id="root",
                severity="SUCCESS",
                summary=(
                    f"🔄 铁打的工位流水的兵《{slot.slot_name}》：{outgoing_name} -> {incoming_user_name} 交接完成，"
                    f"继承 {len(resident_balls)} 项常驻能力与 {len(existing_crystals)} 枚记忆结晶，请审核交接内容并验证接手情况。"
                ),
                payload={
                    "handover_id": handover_id,
                    "slot_id": slot.slot_id,
                    "outgoing_user_id": prev_uid,
                    "incoming_user_id": clean_incoming_uid,
                },
            )

        resident_balls_dump = [b.model_dump() for b in resident_balls]
        crystals_dump = [c.model_dump() for c in existing_crystals]
        tickets_dump = [t.model_dump() for t in context_tickets]
        exam_dump = [q.model_dump() for q in exam_questions]

        sop_checklist = [
            f"已核对工位【{slot.slot_id}】可访问的原常驻模块 {len(original_mounts) - len(missing_mounts)} / {len(original_mounts)} 项",
            f"已自动清退回收前任临时借权租约 {len(reclaimed_leases)} 项，请核验权限状态",
            f"已汇总 {len(existing_crystals)} 条岗位来源摘录，请核验内容及适用性",
            f"已移交 {len(context_tickets)} 笔关联工单上下文并生成 {len(exam_questions)} 道上岗实测考题",
        ]

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        telemetry = {
            "llm_calls": distill_summary["token_telemetry"]["llm_calls"]
            if distill_summary
            else 0,
            "estimated_tokens": (
                distill_summary["token_telemetry"]["estimated_tokens"]
                if distill_summary
                else 0
            ),
            "total_latency_ms": latency_ms,
            "mode": "DETERMINISTIC_HANDOVER_TWIN",
        }

        handover_report = {
            "handover_id": handover_id,
            "slot_id": slot.slot_id,
            "slot_name": slot.slot_name,
            "department": slot.department,
            "outgoing_user_id": prev_uid,
            "outgoing_user_name": outgoing_name,
            "incoming_user_id": clean_incoming_uid,
            "incoming_user_name": incoming_user_name,
            **handover_evidence,
            "handover_package": {
                "resident_balls": resident_balls_dump,
                "reclaimed_borrowed_balls": reclaimed_leases,
                "memory_crystals": crystals_dump,
                "active_tickets": tickets_dump,
                "onboarding_exam": exam_dump,
                "sop_checklist": sop_checklist,
            },
            "resident_balls": resident_balls_dump,
            "reclaimed_borrowed_balls": reclaimed_leases,
            "memory_crystals": crystals_dump,
            "active_tickets": tickets_dump,
            "onboarding_exam": exam_dump,
            "sop_checklist": sop_checklist,
            "updated_slot": slot.model_dump(),
            "incoming_profile": new_profile.model_dump(),
            "worm_event": worm_rec.model_dump(),
            "token_telemetry": telemetry,
            "created_at": utc_now_iso(),
        }
        self._handover_records.append(handover_report)
        return handover_report

    def list_crystals(self, slot_id: Optional[str] = None) -> dict[str, Any]:
        """
        查询已蒸馏的工位记忆结晶列表、蒸馏运行历史及零损交接记录。
        """
        if slot_id:
            try:
                resolved_slot = self._containers.get_slot(slot_id)
                target_sid = resolved_slot.slot_id
            except KeyError:
                target_sid = slot_id
            crystals = list(reversed(self._crystals_by_slot.get(target_sid, [])))
        else:
            crystals = list(reversed(self._all_crystals))

        return {
            "total_crystals": len(crystals),
            "crystals": [c.model_dump() for c in crystals],
            "distillation_runs": [run for run in reversed(self._distillation_runs)
                                  if not slot_id or run.get("slot_id") == target_sid],
            "handover_records": [run for run in reversed(self._handover_records)
                                if not slot_id or run.get("slot_id") == target_sid],
        }

    def _resolve_candidate_proposer(self, ball_id: str, target_slot_id: str) -> str:
        meta = self._candidate_balls.get(ball_id)
        if isinstance(meta, dict):
            pid = str(meta.get("proposer_id") or "").strip()
            if pid:
                return pid
        try:
            for rec in reversed(self._vault.read_records(event_kind="SLOT_MEMORY_DISTILLED")):
                payload = rec.payload or {}
                if ball_id in (payload.get("candidate_ball_ids") or []):
                    pid = str(payload.get("proposer_id") or payload.get("occupant_id") or "").strip()
                    if pid:
                        return pid
        except Exception:
            pass
        if target_slot_id and target_slot_id in self._containers._slots:
            return str(self._containers.get_slot(target_slot_id).occupant_id or "")
        return ""

    def list_candidate_balls(self, slot_id: Optional[str] = None) -> dict[str, Any]:
        """列出由记忆蒸馏产出的待审/已审 CANDIDATE DATA 知识球，兼容服务重启后从 ParticleEngine 恢复。"""
        merged: dict[str, dict[str, Any]] = {}
        for bid, meta in self._candidate_balls.items():
            ball = self._particles.get_ball(bid)
            item = dict(meta)
            if not item.get("proposer_id"):
                item["proposer_id"] = self._resolve_candidate_proposer(
                    bid, str(item.get("target_slot_id") or "")
                )
            if ball is not None:
                item["status"] = ball.status
                item["title"] = ball.title
                item["content"] = ball.content
            merged[bid] = item

        for ball in self._particles.list_all_balls():
            if ball.ball_id in merged:
                continue
            if ball.ball_type == "DATA" and "经验蒸馏" in ball.domain_tags:
                owners = [sid for sid in ball.owner_slot_ids if sid != "SLOT_BOSS"]
                target_sid = owners[0] if owners else ""
                slot_name = target_sid
                dept = ""
                if target_sid and target_sid in self._containers._slots:
                    s = self._containers.get_slot(target_sid)
                    slot_name = s.slot_name
                    dept = s.department
                merged[ball.ball_id] = {
                    "ball_id": ball.ball_id,
                    "target_slot_id": target_sid,
                    "target_slot_name": slot_name,
                    "department": dept,
                    "proposer_id": self._resolve_candidate_proposer(
                        ball.ball_id, target_sid
                    ),
                    "title": ball.title,
                    "ball_type": ball.ball_type,
                    "status": ball.status,
                    "content": ball.content,
                    "created_at": ball.created_at,
                }

        items = list(merged.values())
        if slot_id:
            try:
                resolved = self._containers.get_slot(slot_id).slot_id
            except KeyError:
                resolved = slot_id
            items = [it for it in items if it.get("target_slot_id") == resolved]
        items.sort(key=lambda it: str(it.get("created_at", "")), reverse=True)
        return {
            "total": len(items),
            "pending_count": sum(1 for it in items if it.get("status") == "CANDIDATE"),
            "candidate_balls": items,
        }

    async def decide_candidate_ball(
        self,
        ball_id: str,
        *,
        approve: bool = True,
        reviewer_user_id: str = "leader",
        comment: str = "",
    ) -> dict[str, Any]:
        ball = self._particles.get_ball(ball_id)
        if ball is None:
            raise KeyError(f"候选能力模块不存在: {ball_id}")
        try:
            reviewer = self._containers.get_profile(reviewer_user_id)
        except KeyError as exc:
            raise PermissionError("未知审核人") from exc
        if reviewer.role_view not in ("leader", "manager", "boss"):
            raise PermissionError("审核人须具有管理权限")
        auth = getattr(self._state, "auth_custody", None)
        account = getattr(auth, "account_directory", {}).get(reviewer_user_id, {})
        if isinstance(account, dict) and (account.get("_disabled") or account.get("is_active") is False):
            raise PermissionError("审核人账号已停用")

        meta = self._candidate_balls.get(ball_id, {})
        target_slot_id = str(meta.get("target_slot_id") or "")
        if not target_slot_id:
            non_boss_owners = [sid for sid in ball.owner_slot_ids if sid != "SLOT_BOSS"]
            target_slot_id = non_boss_owners[0] if non_boss_owners else ""

        if ball.ball_type != "DATA" or "经验蒸馏" not in ball.domain_tags:
            raise ValueError("模块不属于岗位记忆审核队列")

        proposer_id = str(meta.get("proposer_id") or "").strip()
        if not proposer_id:
            proposer_id = self._resolve_candidate_proposer(ball_id, target_slot_id)
        if proposer_id and reviewer_user_id == proposer_id:
            raise PermissionError("发起人本人不可自审通过记忆蒸馏候选模块")

        if ball.status != "CANDIDATE":
            raise ValueError("仅待审核候选模块可作审核决定")
        if not proposer_id:
            raise ValueError("候选模块缺少可验证的发起人")
        gate_result = None
        if approve:
            refs = meta.get("source_refs") or []
            artifact_hash = hashlib.sha256(ball.content.encode()).hexdigest()
            if (not isinstance(refs, list) or not refs or not all(isinstance(ref, str) for ref in refs)
                    or meta.get("candidate_version") != ball.version
                    or meta.get("artifact_hash") != artifact_hash):
                raise ValueError("候选模块缺少来源证据或版本、内容已变更，请重新蒸馏")
            origin = next((candidate
                           for record in reversed(self._vault.read_records(event_kind="SLOT_MEMORY_DISTILLED"))
                           if record.actor_slot_id == target_slot_id
                           for candidate in record.payload.get("candidate_evidence", [])
                           if candidate.get("ball_id") == ball_id), None)
            if origin is None or any(origin.get(key) != meta.get(key) for key in
                                     ("source_refs", "proposer_id", "candidate_version", "artifact_hash")):
                raise ValueError("候选模块的来源与原始蒸馏记录不一致，请重新蒸馏")
            slot = self._containers.get_slot(target_slot_id)
            current_sources = {src.ref: src for src in self._module_sources(slot)}
            if any(ref.startswith("ticket:") for ref in refs):
                tickets = await self._collect_slot_tickets(slot.slot_id)
                current_sources.update({src.ref: src for src in self._ticket_sources(tickets, slot.slot_id)})
            if any(ref not in current_sources or current_sources[ref].sensitivity_level > ball.sensitivity_level
                   for ref in refs):
                raise ValueError("来源已变更、撤回或超出候选模块密级，请重新蒸馏")
            gate_result = decide_claim(
                "rule_publication", subject_id=ball_id, version=ball.version,
                evidence={"source": json.dumps(refs, ensure_ascii=False),
                          "review": reviewer_user_id,
                          "artifact": f"sha256:{artifact_hash}"},
            )
            if not gate_result.accepted:
                raise ValueError("候选模块未通过发布证据门禁")
        new_status = "ACTIVE" if approve else "DEPRECATED"
        updated_ball = ball.model_copy(update={"status": new_status})
        self._particles.register_ball(updated_ball, record_to_vault=False)

        slot_ball_ids: list[str] = []
        if approve and target_slot_id and target_slot_id in self._containers._slots:
            self._containers.attach_ball_to_slot(target_slot_id, ball_id)
            slot_ball_ids = list(self._containers.get_slot(target_slot_id).ball_ids)
        elif target_slot_id and target_slot_id in self._containers._slots:
            slot_ball_ids = list(self._containers.get_slot(target_slot_id).ball_ids)

        meta_entry = self._candidate_balls.setdefault(
            ball_id,
            {
                "ball_id": ball_id,
                "target_slot_id": target_slot_id,
                "title": updated_ball.title,
                "ball_type": updated_ball.ball_type,
                "content": updated_ball.content,
            },
        )
        meta_entry["status"] = new_status
        meta_entry["reviewed_by"] = reviewer_user_id
        meta_entry["review_comment"] = comment
        meta_entry["decided_at"] = utc_now_iso()

        self._vault.append_event(
            event_kind=(
                "MEMORY_CANDIDATE_BALL_APPROVED"
                if approve
                else "MEMORY_CANDIDATE_BALL_REJECTED"
            ),
            subtree_root_id="root",
            actor_slot_id=target_slot_id or "SLOT_BOSS",
            payload={
                "ball_id": ball_id,
                "target_slot_id": target_slot_id,
                "approve": approve,
                "reviewer_user_id": reviewer_user_id,
                "comment": comment,
                "new_status": new_status,
                "candidate_version": ball.version,
                "source_refs": meta.get("source_refs", []),
                "artifact_hash": meta.get("artifact_hash"),
                "gate_decision": gate_result.as_dict() if gate_result else None,
            },
        )
        return {
            "gate_decision": gate_result.as_dict() if gate_result else None,
            "approved": approve,
            "ball": updated_ball.model_dump(),
            "target_slot_id": target_slot_id,
            "slot_ball_ids": slot_ball_ids,
        }
