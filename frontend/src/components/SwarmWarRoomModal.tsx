import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Code2,
  Cpu,
  Flame,
  Gavel,
  GitMerge,
  History,
  Loader2,
  Network,
  Scale,
  ShieldAlert,
  Sparkles,
  Swords,
  Terminal,
  X,
  Zap,
} from "lucide-react";
import {
  executeDagMission,
  fetchMissionPresets,
  fetchMissionsHistory,
  runAdversarialDebate,
} from "../api";
import {
  AccountDirectoryEntry,
  AdversarialDebateResponse,
  CustodyOverviewPayload,
  DagInputBinding,
  DagInputEvidence,
  DagMissionExecutionResponse,
  MissionPresetItem,
  UnifiedOverviewPayload,
  UnitSlot,
} from "../types";

interface Props {
  open: boolean;
  onClose: () => void;
  account: AccountDirectoryEntry;
  overview: UnifiedOverviewPayload | null;
  custody: CustodyOverviewPayload | null;
  onClusterMutated: () => Promise<void>;
  onToast: (text: string, kind?: "ok" | "err") => void;
}

type WarRoomTab = "dag_campaign" | "adversarial_debate";

export function readDagEvidence(result: DagMissionExecutionResponse | null) {
  const records = result?.skill_executions ?? [];
  const rules = (result?.dag_nodes ?? []).flatMap(node =>
    (node.declarative_rule_references ?? []).map(rule => ({ title: rule.ball_title, summary: rule.summary }))
  );
  for (const record of records) {
    if (record.isolation_mode !== "DECLARATIVE_RULE") continue;
    const output = record.sandbox_output;
    const summary = output && typeof output === "object" && "summary" in output && typeof output.summary === "string"
      ? output.summary : "";
    rules.push({ title: record.ball_title || record.ball_id || "规则", summary });
  }
  return { executions: records.filter(record => record.isolation_mode !== "DECLARATIVE_RULE"), rules };
}

type DagInputProvenanceProps =
  | { kind: "planned"; fields?: Record<string, DagInputBinding> }
  | { kind: "used"; fields?: Record<string, DagInputEvidence>; inputPayload: Record<string, unknown> };

export function DagInputProvenance(props: DagInputProvenanceProps) {
  const entries = Object.entries(props.fields ?? {});
  if (!entries.length) return null;
  const used = props.kind === "used";

  return (
    <div className="p-2 rounded bg-[#18191b] border border-[#2d2e30] text-[11px]">
      <div className={used ? "text-[#81c995]" : "text-[#a8c7fa]"}>
        {used ? "已使用的上游输入" : "计划输入依赖"}
      </div>
      <ul className="mt-1 space-y-1 text-[#bdc1c6] break-all">
        {entries.map(([field, source]) => {
          const sourceExecutionId = used ? props.fields?.[field].source_execution_id : undefined;
          return (
            <li key={field}>
              <code>{source.source_node_id}.{source.source_field}</code>
              {" → "}
              <code>{field}</code>
              {used && Object.prototype.hasOwnProperty.call(props.inputPayload, field) && (
                <code>{" = "}{JSON.stringify(props.inputPayload[field])}</code>
              )}
              {sourceExecutionId && (
                <div className="text-[#9aa0a6]">上游回执 <code>{sourceExecutionId}</code></div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function describeDagStatus(raw?: string) {
  const status = raw?.trim().toUpperCase();
  switch (status) {
    case "PLAN_READY": return { label: "计划已生成", tone: "neutral" };
    case "NEEDS_INPUTS": return { label: "待补充核算输入", tone: "pending" };
    case "TOOL_UNAVAILABLE": return { label: "当前岗位缺少可用工具", tone: "pending" };
    case "PENDING_APPROVAL": return { label: "待审批", tone: "pending" };
    case "ESCALATED": return { label: "已提交复核", tone: "pending" };
    case "CONDITIONAL": return { label: "待核对通过条件", tone: "pending" };
    case "BLOCKED":
    case "BLOCKED_BY_REDLINE":
    case "REJECTED": return { label: "风控拦截", tone: "blocked" };
    case "FAILED": return { label: "推演失败", tone: "blocked" };
    case "COMPLETED":
    case "DONE": return { label: "推演完成", tone: "neutral" };
    default: return { label: status ? `待核实状态（${status}）` : "状态未提供", tone: "neutral" };
  }
}

export function DagStatusBadge({ status }: { status?: string }) {
  const { label, tone } = describeDagStatus(status);
  const colors = tone === "blocked" ? "text-[#f28b82] border-[#f28b82]/40"
    : tone === "pending" ? "text-[#fdd663] border-[#fdd663]/40"
    : "text-[#bdc1c6] border-[#5f6368]";
  const Icon = tone === "blocked" ? ShieldAlert : tone === "pending" ? AlertTriangle : Clock;
  return (
    <span className={`px-2 py-1 rounded border text-[11px] inline-flex items-center gap-1 ${colors}`}>
      <Icon className="w-3.5 h-3.5" />{label}
    </span>
  );
}

const FALLBACK_MISSION_PRESETS: MissionPresetItem[] = [
  {
    mission_title: "大客户跨国紧急锁价与90天账期特批会战",
    mission_brief:
      "华东核心KA客户（年采购额3800万）要求紧急锁定500吨特级阴极铜/精密耗材批次，申请在基准挂网价基础上额外折让14.5%，并将账期从标准30天延长至90天，且要求明日08:00前完成首车冷链/重卡发运。需销售岗位、基层审批组长、财务风控岗位与顶层管理岗位联合推演定价毛利底线、现金流占用成本与底线合规性。",
    departments: ["一线业务部", "业务管理部", "财务风控部", "高管董事会"],
    complexity: "极高复杂度 · 4岗位联合作战",
  },
  {
    mission_title: "供应链断供紧急跨仓调拨与违约金止损核算",
    mission_brief:
      "受极端天气与边境清关延误影响，主仓库存水位跌破安全红线（缺口180件），3家签约三甲医院/海外大客户面临48小时内断供违约（合同约定日违约金0.5%/天，上限15%）。需调度全国分仓余量、测算空派加急冷链运费 vs 延期违约金最优解，并完成跨区借货与财务紧急预付款核准。",
    departments: ["供应链调度部", "销售跟单部", "财务核算部", "合规审计部"],
    complexity: "高复杂度 · 跨仓调拨博弈",
  },
  {
    mission_title: "年度大促全渠道阶梯返利与净毛利保卫战",
    mission_brief:
      "Q4大促期间三大渠道代理商同时申报阶梯满返激励与达人坑位费补贴（累计申领金额达125万元），部分订单疑似通过拆单绕过单笔审批上限且叠加了特批折扣券。需联合核算真实净毛利率（严守≥18%集团红线）、穿透稽核拆单异常并制定分级兑付决议。",
    departments: ["渠道商务部", "财务开票与稽核部", "部门主管", "总办风控"],
    complexity: "极高复杂度 · 净毛利底线防御",
  },
  {
    mission_title: "高危合规审计与越权承诺全链路清查行动",
    mission_brief:
      "内审捕获到外部客户企微群转发记录中疑似包含内部底价系数、非标返点口头承诺及未脱敏履约单号。需立即启动跨部门联合清查：定位源头岗位、评估合同法律敞口、冻结异常折扣审批单并生成防篡改审计账本整改决议。",
    departments: ["合规内审部", "一线业务部", "财务风控部", "顶层治理台"],
    complexity: "紧急 · 零容忍底线清查",
  },
];

const SAMPLE_DEBATE_TOPICS: string[] = [
  "针对战略级大客户申请「毛利率降至13.5%（低于18%红线）换取全年2000万保底锁量协议」，是否应当破例放行？",
  "当紧急订单面临断供违约风险时，是否允许一线班组长采取「先借调现货发运、48小时内后补财务与合规审批单」的应急通道？",
  "面对代理商要求将「季度阶梯返利直接抵扣当期货款并拆分3张发票开具」的诉求，业务增长与税务合规该如何裁决？",
];

// FALLBACK_SLOTS 已移除：严格绑定 overview.all_slots，空列表时显示空态提示

export function normalizeMissionPresets(raw: unknown): MissionPresetItem[] {
  const list = Array.isArray(raw)
    ? raw
    : raw &&
      typeof raw === "object" &&
      Array.isArray((raw as { presets?: unknown[] }).presets)
      ? (raw as { presets: unknown[] }).presets
      : [];

  const parsed: MissionPresetItem[] = [];
  list.forEach((item, idx) => {
    if (!item || typeof item !== "object") return;
    const obj = item as Record<string, unknown>;
    const mission_title = String(
      obj.mission_title ?? obj.title ?? obj.name ?? `跨部门战役预设 #${idx + 1}`
    );
    const mission_brief = String(
      obj.mission_brief ?? obj.brief ?? obj.description ?? ""
    );
    if (!mission_brief) return;
    const depts: string[] | undefined = Array.isArray(obj.involved_departments)
      ? (obj.involved_departments as unknown[]).map(String)
      : Array.isArray(obj.departments)
        ? (obj.departments as unknown[]).map(String)
        : Array.isArray(obj.involved_slots)
          ? (obj.involved_slots as unknown[]).map(String)
          : undefined;
    parsed.push({
      preset_id: typeof obj.preset_id === "string" && obj.preset_id.trim() ? obj.preset_id : undefined,
      mission_title,
      mission_brief,
      departments: depts,
      complexity: obj.complexity ? String(obj.complexity) : undefined,
      tags: Array.isArray(obj.tags) ? (obj.tags as unknown[]).map(String) : undefined,
    });
  });

  // If backend explicitly returned empty array [], return [] (not FALLBACK)
  if (Array.isArray(raw) && (raw as unknown[]).length === 0) return [];
  if (raw && typeof raw === "object" && "presets" in (raw as object) && Array.isArray((raw as {presets: unknown[]}).presets) && (raw as {presets: unknown[]}).presets.length === 0) return [];
  return parsed.length > 0 ? parsed : FALLBACK_MISSION_PRESETS;
}

export function missionInputPreset(
  selected: MissionPresetItem | null,
  available: MissionPresetItem[],
  title: string,
  brief: string,
): string | undefined {
  const presetId = selected?.preset_id;
  if (!presetId || selected.mission_title !== title || selected.mission_brief !== brief) return undefined;
  return available.some((preset) =>
    preset.preset_id === presetId && preset.mission_title === title && preset.mission_brief === brief
  ) ? presetId : undefined;
}

export function parseDagMissionInputs(metricsText: string, requirementsText: string) {
  const metrics: Record<string, number> = Object.create(null);
  const validField = /^[a-zA-Z_][a-zA-Z0-9_]*$/;
  for (const [index, line] of metricsText.split(/\r?\n/).entries()) {
    if (!line.trim()) continue;
    const [key, rawValue, extra] = line.split("=").map((part) => part.trim());
    const value = Number(rawValue);
    if (!validField.test(key) || !rawValue || extra !== undefined ||
      !/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(rawValue) ||
      !Number.isFinite(value) || value < 0) {
      return { error: `第 ${index + 1} 行需填写字段名和非负有限数值，例如 quantity=12。` };
    }
    if (Object.hasOwn(metrics, key)) return { error: `核算字段 ${key} 重复填写。` };
    metrics[key] = value;
  }
  const requirements = [...new Set(requirementsText.split(/[,，\r\n]+/).map((field) => field.trim()).filter(Boolean))];
  if (!requirements.every((field) => validField.test(field))) {
    return { error: "必需字段用逗号分隔，并填写字段名，例如 quantity, unit_price。" };
  }
  return { metrics, requirements };
}

const BALL_TYPE_LABEL: Record<string, string> = {
  DATA: "业务资料",
  SKILL: "计算工具",
  AUTHORITY: "审批权限",
  REDLINE: "风控底线",
};

export const SwarmWarRoomModal: React.FC<Props> = ({
  open,
  onClose,
  account,
  overview,
  custody,
  onClusterMutated,
  onToast,
}) => {
  const [activeTab, setActiveTab] = useState<WarRoomTab>("dag_campaign");

  // Tab 1: Cross-Department Campaign State
  const [presets, setPresets] = useState<MissionPresetItem[]>(
    FALLBACK_MISSION_PRESETS
  );
  const [loadingPresets, setLoadingPresets] = useState(false);
  const [missionTitle, setMissionTitle] = useState(
    FALLBACK_MISSION_PRESETS[0].mission_title
  );
  const [missionBrief, setMissionBrief] = useState(
    FALLBACK_MISSION_PRESETS[0].mission_brief
  );
  const [selectedPreset, setSelectedPreset] = useState<MissionPresetItem | null>(null);
  const [metricsText, setMetricsText] = useState("");
  const [requirementsText, setRequirementsText] = useState("");
  const presetId = loadingPresets
    ? undefined
    : missionInputPreset(selectedPreset, presets, missionTitle, missionBrief);
  const customInputs = parseDagMissionInputs(metricsText, requirementsText);
  const inputError = presetId ? undefined : customInputs.error;
  const [maxDebateRounds, setMaxDebateRounds] = useState<number>(2);
  const [autoExecuteSkills, setAutoExecuteSkills] = useState<boolean>(true);
  const [runningDag, setRunningDag] = useState(false);
  const [dagResult, setDagResult] = useState<DagMissionExecutionResponse | null>(
    null
  );

  // Tab 2: Dual-Slot Adversarial Debate State
  const availableSlots = useMemo<UnitSlot[]>(() => {
    const map = new Map<string, UnitSlot>();
    for (const s of overview?.all_slots ?? []) {
      if (s?.slot_id && !s.slot_id.startsWith("SLOT_STANDBY_")) {
        map.set(s.slot_id, s);
      }
    }
    if (
      overview?.my_slot &&
      !overview.my_slot.slot_id.startsWith("SLOT_STANDBY_") &&
      !map.has(overview.my_slot.slot_id)
    ) {
      map.set(overview.my_slot.slot_id, overview.my_slot);
    }
    return Array.from(map.values());
  }, [overview]);

  const ballTitleMap = useMemo(() => {
    const m = new Map<string, string>();
    const all = [
      ...(overview?.all_balls ?? []),
      ...(overview?.accessible_balls ?? []),
      ...(custody?.mounted_balls ?? []),
      ...(custody?.managed_balls ?? []),
      ...(custody?.requestable_balls ?? []),
    ];
    for (const b of all) {
      if (b.ball_id && b.title) m.set(b.ball_id, b.title);
    }
    return m;
  }, [custody, overview]);

  const formatSlotOption = (s: UnitSlot) => {
    const occ = overview?.all_profiles?.find(
      (a) => a.user_id === s.occupant_id || a.slot_id === s.slot_id
    );
    const occLabel =
      occ?.name || (s.occupant_type === "HUMAN" ? "在岗成员" : "智能协同");
    return `${s.slot_name}（${s.department || "核心业务部门"} / ${occLabel}）`;
  };

  const getSlotDisplayName = (slotId?: string | null, fallbackName?: string) => {
    if (slotId) {
      const found = availableSlots.find((s) => s.slot_id === slotId);
      if (found?.slot_name) return found.slot_name;
    }
    if (
      fallbackName &&
      !fallbackName.startsWith("slot_") &&
      !fallbackName.startsWith("SLOT_") &&
      !fallbackName.startsWith("参战岗位")
    ) {
      return fallbackName;
    }
    return "参战岗位";
  };

  const formatBallRef = (raw: string) => {
    const mapped = ballTitleMap.get(raw);
    if (mapped) return mapped;
    if (raw.startsWith("ball_") || raw.startsWith("BALL_")) {
      return "关联业务规则";
    }
    return raw;
  };

  const [debateTopic, setDebateTopic] = useState<string>(SAMPLE_DEBATE_TOPICS[0]);
  const [proposerSlotId, setProposerSlotId] = useState<string>("");
  const [reviewerSlotId, setReviewerSlotId] = useState<string>("");
  const [arbiterSlotId, setArbiterSlotId] = useState<string>("");
  const [debateRoundsCount, setDebateRoundsCount] = useState<number>(3);
  const [runningDebate, setRunningDebate] = useState(false);
  const [debateResult, setDebateResult] =
    useState<AdversarialDebateResponse | null>(null);

  // History State
  const [missionHistoryCount, setMissionHistoryCount] = useState<number>(0);

  useEffect(() => {
    if (availableSlots.length > 0) {
      if (!availableSlots.some((s) => s.slot_id === proposerSlotId)) {
        setProposerSlotId(availableSlots[0].slot_id);
      }
      if (!availableSlots.some((s) => s.slot_id === reviewerSlotId)) {
        setReviewerSlotId(
          availableSlots[Math.min(1, availableSlots.length - 1)].slot_id
        );
      }
      if (!availableSlots.some((s) => s.slot_id === arbiterSlotId)) {
        setArbiterSlotId(
          availableSlots[availableSlots.length - 1].slot_id
        );
      }
    } else {
      if (proposerSlotId !== "") setProposerSlotId("");
      if (reviewerSlotId !== "") setReviewerSlotId("");
      if (arbiterSlotId !== "") setArbiterSlotId("");
    }
  }, [availableSlots, proposerSlotId, reviewerSlotId, arbiterSlotId]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoadingPresets(true);
    fetchMissionPresets()
      .then((raw) => {
        if (cancelled) return;
        const normalized = normalizeMissionPresets(raw);
        setPresets(normalized);
      })
      .catch(() => {
        if (!cancelled) setPresets(FALLBACK_MISSION_PRESETS);
      })
      .finally(() => {
        if (!cancelled) setLoadingPresets(false);
      });

    fetchMissionsHistory()
      .then((hist) => {
        if (cancelled) return;
        if (Array.isArray(hist)) {
          setMissionHistoryCount(hist.length);
        } else if (hist && typeof hist === "object") {
          const mLen = Array.isArray(hist.missions) ? hist.missions.length : 0;
          const dLen = Array.isArray(hist.debates) ? hist.debates.length : 0;
          const hLen = Array.isArray(hist.history) ? hist.history.length : 0;
          setMissionHistoryCount(mLen + dLen + hLen);
        }
      })
      .catch(() => {
        // ignore
      });

    return () => {
      cancelled = true;
    };
  }, [open]);

  if (!open) return null;

  const handleExecuteDagMission = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!missionTitle.trim() || !missionBrief.trim() || runningDag || loadingPresets || inputError) return;
    setRunningDag(true);
    try {
      const res = await executeDagMission({
        mission_title: missionTitle.trim(),
        mission_brief: missionBrief.trim(),
        preset_id: presetId,
        metrics: presetId ? undefined : customInputs.metrics,
        requirements: presetId ? undefined : customInputs.requirements,
        initiator_account_id: account.user_id,
        max_debate_rounds: maxDebateRounds,
        auto_execute_skills: autoExecuteSkills,
      });
      setDagResult(res);
      setMissionHistoryCount((c) => c + 1);
      await onClusterMutated();
      const status = describeDagStatus(res.status);
      onToast(`跨部门联合作战「${res.mission_title}」：${status.label}`, status.tone === "blocked" ? "err" : undefined);
    } catch (err: unknown) {
      onToast(
        err instanceof Error ? err.message : "跨部门联合作战推演执行失败",
        "err"
      );
    } finally {
      setRunningDag(false);
    }
  };

  const handleRunAdversarialDebate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (
      !debateTopic.trim() ||
      runningDebate ||
      !proposerSlotId ||
      !reviewerSlotId
    )
      return;
    setRunningDebate(true);
    try {
      const res = await runAdversarialDebate({
        topic: debateTopic.trim(),
        proposer_slot_id: proposerSlotId,
        reviewer_slot_id: reviewerSlotId,
        arbiter_slot_id: arbiterSlotId || null,
        rounds: debateRoundsCount,
      });
      setDebateResult(res);
      setMissionHistoryCount((c) => c + 1);
      await onClusterMutated();
      onToast(
        `双岗位多轮对抗辩论完成！已完成 ${res.rounds?.length ?? debateRoundsCount} 轮交锋并生成终审裁决`,
        "ok"
      );
    } catch (err: unknown) {
      onToast(
        err instanceof Error ? err.message : "双岗位对抗辩论执行失败",
        "err"
      );
    } finally {
      setRunningDebate(false);
    }
  };

  const formatNodeStance = (raw?: string) => {
    const s = (raw || "").toUpperCase();
    if (!s) return "";
    if (s.includes("SUPPORT") || s.includes("APPROVE") || s.includes("PROPOSE")) return "支持放行";
    if (s.includes("OPPOSE") || s.includes("REJECT") || s.includes("BLOCK") || s.includes("STRICT")) return "风控质询";
    if (s.includes("CONDITIONAL") || s.includes("BALANCE") || s.includes("CAUTIOUS")) return "审慎折中";
    return raw && !/^[A-Z0-9_]+$/.test(raw) ? raw : "业务研判";
  };

  const formatComplexity = (raw?: string) => {
    if (!raw) return "";
    return raw
      .replace(/EXTREME/gi, "极高复杂度")
      .replace(/CRITICAL/gi, "紧急")
      .replace(/HIGH/gi, "高复杂度")
      .replace(/MEDIUM/gi, "中等复杂度")
      .replace(/工位/g, "岗位");
  };
  const { executions, rules } = readDagEvidence(dagResult);

  return (
    <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-[#131314] border border-[#2d2e30] rounded-xl w-full max-w-6xl max-h-[92vh] flex flex-col shadow-2xl overflow-hidden text-xs text-[#e3e3e3]">
        {/* Top Header */}
        <div className="px-5 py-3.5 bg-[#18191b] border-b border-[#2d2e30] flex items-center justify-between shrink-0">
          <div className="flex items-center gap-3">
            <div className="w-8 h-8 rounded-lg bg-[#a8c7fa]/15 border border-[#a8c7fa]/40 flex items-center justify-center text-[#a8c7fa]">
              <Swords className="w-4 h-4" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-semibold text-[#e3e3e3]">
                  跨部门联合作战与底线博弈推演室
                </h2>
                <span className="px-2 py-0.5 rounded text-[10px] font-semibold bg-[#a8c7fa]/15 text-[#a8c7fa] border border-[#a8c7fa]/30">
                  多部门协同推演 · 红线质证裁决
                </span>
              </div>
              <p className="text-[11px] text-[#9aa0a6] mt-0.5">
                职责定位：面向复杂议题的跨部门多岗位联立推演、隔离沙箱确定性直算与正反方条款质证（日常单笔业务审批请在主工作台操作）
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div className="px-2.5 py-1 rounded bg-[#131314] border border-[#2d2e30] text-[11px] text-[#9aa0a6] flex items-center gap-1.5">
              <History className="w-3.5 h-3.5 text-[#a8c7fa]" />
              <span>历史会战归档: {missionHistoryCount} 场</span>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-lg hover:bg-[#282a2c] text-[#9aa0a6] hover:text-[#e3e3e3] transition"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Studio Mode Tabs */}
        <div className="px-5 py-2.5 bg-[#18191b]/60 border-b border-[#2d2e30] flex flex-wrap items-center justify-between gap-2 shrink-0">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setActiveTab("dag_campaign")}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-medium border transition flex items-center gap-2 ${activeTab === "dag_campaign"
                  ? "bg-[#a8c7fa] text-[#062e6f] border-[#a8c7fa] shadow-sm"
                  : "bg-[#1e1f20] hover:bg-[#282a2c] text-[#9aa0a6] border-[#3c4043]"
                }`}
            >
              <Network className="w-3.5 h-3.5" />
              <span>跨部门联合作战会战</span>
            </button>

            <button
              type="button"
              onClick={() => setActiveTab("adversarial_debate")}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-medium border transition flex items-center gap-2 ${activeTab === "adversarial_debate"
                  ? "bg-[#fdd663] text-[#131314] border-[#fdd663] shadow-sm"
                  : "bg-[#1e1f20] hover:bg-[#282a2c] text-[#9aa0a6] border-[#3c4043]"
                }`}
            >
              <Swords className="w-3.5 h-3.5" />
              <span>双岗位针锋相对博弈辩论</span>
            </button>
          </div>

          <div className="text-[11px] text-[#9aa0a6] flex items-center gap-2">
            <span>当前发起人:</span>
            <span className="text-[#e3e3e3] font-semibold">
              {account.name}（{account.title}）
            </span>
          </div>
        </div>

        {/* Main Scrollable Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {activeTab === "dag_campaign" ? (
            <>
              {/* Preset Selector & Campaign Configuration Form */}
              <div className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Sparkles className="w-4 h-4 text-[#a8c7fa]" />
                    <span className="font-semibold text-[#e3e3e3]">
                      四大高复杂度跨部门企业战役预设
                      {loadingPresets ? "（正在同步预设...）" : ""}
                    </span>
                  </div>
                  <span className="text-[11px] text-[#9aa0a6]">
                    点击任意战役卡片一键装填跨部门任务简报
                  </span>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-2.5">
                  {presets.map((p, idx) => {
                    const isSelected = p === selectedPreset || (presetId !== undefined && presetId === p.preset_id);
                    return (
                      <button
                        key={p.preset_id ?? idx}
                        type="button"
                        aria-pressed={isSelected}
                        onClick={() => {
                          setSelectedPreset(p);
                          setMissionTitle(p.mission_title);
                          setMissionBrief(p.mission_brief);
                        }}
                        className={`p-3 rounded-lg border text-left transition flex flex-col justify-between gap-2 ${isSelected
                            ? "bg-[#a8c7fa]/15 border-[#a8c7fa] text-[#e3e3e3]"
                            : "bg-[#131314] hover:bg-[#1e1f20] border-[#2d2e30] text-[#9aa0a6]"
                          }`}
                      >
                        <div className="space-y-1">
                          <div className="flex items-center justify-between gap-1">
                            <span
                              className={`font-semibold text-xs line-clamp-1 ${isSelected ? "text-[#a8c7fa]" : "text-[#e3e3e3]"
                                }`}
                            >
                              {p.mission_title}
                            </span>
                            {!p.preset_id && <span className="shrink-0 text-[10px]">示例</span>}
                          </div>
                          <p className="text-[11px] text-[#9aa0a6] line-clamp-2 leading-relaxed">
                            {p.mission_brief}
                          </p>
                        </div>
                        <div className="flex flex-wrap items-center gap-1 pt-1 border-t border-[#2d2e30]/60">
                          {p.complexity && (
                            <span className="px-1.5 py-0.5 rounded text-[10px] bg-[#282a2c] text-[#fdd663]">
                              {formatComplexity(p.complexity)}
                            </span>
                          )}
                          {(p.departments ?? []).slice(0, 2).map((d) => (
                            <span
                              key={d}
                              className="px-1.5 py-0.5 rounded text-[10px] bg-[#1e1f20] text-[#9aa0a6]"
                            >
                              {d}
                            </span>
                          ))}
                        </div>
                      </button>
                    );
                  })}
                </div>

                <form onSubmit={handleExecuteDagMission} className="space-y-3 pt-1">
                  <p className="text-[11px] text-[#9aa0a6]">
                    {presetId ? "服务端预设演练" : "自定义任务"}
                  </p>
                  <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                    <div className="space-y-1">
                      <label className="text-[11px] text-[#9aa0a6] block">
                        战役代号 / 标题
                      </label>
                      <input
                        required
                        value={missionTitle}
                        onChange={(e) => {
                          setSelectedPreset(null);
                          setMissionTitle(e.target.value);
                        }}
                        placeholder="输入跨部门联合作战标题..."
                        className="w-full bg-[#131314] border border-[#3c4043] focus:border-[#a8c7fa] rounded-lg px-3 py-2 text-xs text-[#e3e3e3] outline-none"
                      />
                    </div>
                    <div className="md:col-span-3 space-y-1">
                      <label className="text-[11px] text-[#9aa0a6] block">
                        跨部门联合作战简报与博弈边界条件
                      </label>
                      <textarea
                        required
                        rows={2}
                        value={missionBrief}
                        onChange={(e) => {
                          setSelectedPreset(null);
                          setMissionBrief(e.target.value);
                        }}
                        placeholder="详细描述涉及的客户诉求、价格/账期冲突、库存调拨约束或底线审计场景..."
                        className="w-full bg-[#131314] border border-[#3c4043] focus:border-[#a8c7fa] rounded-lg px-3 py-2 text-xs text-[#e3e3e3] outline-none"
                      />
                    </div>
                  </div>

                  {!presetId && (
                    <details className="rounded-lg border border-[#2d2e30] p-3 text-xs text-[#e3e3e3]">
                      <summary className="cursor-pointer">核算输入（可选）</summary>
                      <div className="grid gap-3 pt-2 md:grid-cols-2">
                        <label className="space-y-1">
                          <span>核算数值，每行填写一个字段</span>
                          <textarea
                            rows={3}
                            value={metricsText}
                            onChange={(e) => setMetricsText(e.target.value)}
                            placeholder={"quantity=12\nunit_price=100\navailable_stock=8"}
                            className="block w-full bg-[#131314] border border-[#3c4043] rounded-lg px-3 py-2 font-mono"
                          />
                        </label>
                        <label className="space-y-1">
                          <span>必需核算字段，用逗号分隔</span>
                          <input
                            value={requirementsText}
                            onChange={(e) => setRequirementsText(e.target.value)}
                            placeholder="quantity, unit_price"
                            className="block w-full bg-[#131314] border border-[#3c4043] rounded-lg px-3 py-2 font-mono"
                          />
                        </label>
                      </div>
                    </details>
                  )}
                  {inputError && <p role="alert" className="text-xs text-[#f28b82]">{inputError}</p>}

                  <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                    <div className="flex flex-wrap items-center gap-4">
                      <div className="flex items-center gap-2">
                        <span className="text-[11px] text-[#9aa0a6]">
                          跨部门底线博弈辩论轮数:
                        </span>
                        <div className="flex items-center gap-1">
                          {[1, 2, 3, 4].map((r) => (
                            <button
                              key={r}
                              type="button"
                              onClick={() => setMaxDebateRounds(r)}
                              className={`w-7 h-7 rounded-md font-mono text-xs border transition ${maxDebateRounds === r
                                  ? "bg-[#a8c7fa] text-[#062e6f] border-[#a8c7fa] font-bold"
                                  : "bg-[#131314] text-[#9aa0a6] border-[#3c4043] hover:text-[#e3e3e3]"
                                }`}
                            >
                              {r}
                            </button>
                          ))}
                        </div>
                      </div>

                      <label className="flex items-center gap-2 text-[11px] text-[#e3e3e3] cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={autoExecuteSkills}
                          onChange={(e) =>
                            setAutoExecuteSkills(e.target.checked)
                          }
                          className="rounded border-[#3c4043] bg-[#131314] text-[#81c995]"
                        />
                        <span>
                          自动触发参战岗位的隔离沙箱计算工具进行精确验算
                        </span>
                      </label>
                    </div>

                    <button
                      type="submit"
                      disabled={
                        runningDag ||
                        loadingPresets ||
                        Boolean(inputError) ||
                        !missionTitle.trim() ||
                        !missionBrief.trim()
                      }
                      className="px-5 py-2 rounded-lg bg-[#a8c7fa] hover:bg-[#b8d2fc] text-[#062e6f] font-semibold text-xs flex items-center gap-2 disabled:opacity-40 transition shadow-md"
                    >
                      {runningDag ? (
                        <>
                          <Loader2 className="w-4 h-4 animate-spin" />
                          <span>
                            正在调度多岗位协同推演、隔离沙箱直算与多轮辩论...
                          </span>
                        </>
                      ) : (
                        <>
                          <Zap className="w-4 h-4" />
                          <span>启动多岗位联合作战推演</span>
                        </>
                      )}
                    </button>
                  </div>
                </form>
              </div>

              {/* Loading Skeleton when running DAG */}
              {runningDag && (
                <div className="p-8 rounded-xl bg-[#18191b] border border-[#a8c7fa]/40 flex flex-col items-center justify-center gap-3 text-center">
                  <Loader2 className="w-7 h-7 text-[#a8c7fa] animate-spin" />
                  <div className="text-sm font-medium text-[#e3e3e3]">
                    正在并行唤醒跨部门岗位与隔离沙箱执行环境...
                  </div>
                  <p className="text-[11px] text-[#9aa0a6] max-w-xl">
                    正在依次执行：① 参战部门岗位业务模块加载与深度推演 → ② 隔离沙箱执行确定性免模型直算 → ③ {maxDebateRounds}{" "}
                    轮业务提案与财务/合规底线博弈辩论 → ④ 合成最终联合决议书
                  </p>
                </div>
              )}

              {/* DAG Campaign Execution Results */}
              {dagResult && (
                <div className="space-y-4">
                  {/* 1. Reasoning Telemetry Bar */}
                  <div className="p-3.5 rounded-xl bg-[#18191b] border border-[#2d2e30] flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-3">
                      <DagStatusBadge status={dagResult.status} />
                      <div>
                        <div className="text-xs font-semibold text-[#e3e3e3]">
                          {dagResult.mission_title}
                        </div>
                        <div className="text-[10px] text-[#9aa0a6]">
                          跨部门协同推演与沙箱核算记录
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2.5 text-[11px]">
                      <span className="px-2.5 py-1 rounded-md bg-[#fdd663]/15 text-[#fdd663] border border-[#fdd663]/30 font-semibold">
                        沙盘预演
                      </span>
                      <div className="px-2.5 py-1 rounded-md bg-[#131314] border border-[#2d2e30] flex items-center gap-1.5">
                        <span className="text-[#9aa0a6]">工具直算:</span>
                        <strong className="text-[#81c995]">
                          成功 {executions.filter((item) => item.executed_ok === true).length} 项
                        </strong>
                        {executions.some((item) => item.executed_ok === false) && (
                          <strong className="text-[#f28b82]">
                            · 失败 {executions.filter((item) => item.executed_ok === false).length} 项
                          </strong>
                        )}
                      </div>
                      <div className="px-2.5 py-1 rounded-md bg-[#131314] border border-[#2d2e30] flex items-center gap-1.5">
                        <Flame className="w-3.5 h-3.5 text-[#fdd663]" />
                        <span className="text-[#9aa0a6]">深度推演调用:</span>
                        <strong className="text-[#fdd663]">
                          {dagResult.token_telemetry?.llm_calls ?? 0} 次
                        </strong>
                      </div>
                      <div className="px-2.5 py-1 rounded-md bg-[#131314] border border-[#2d2e30] flex items-center gap-1.5">
                        <Cpu className="w-3.5 h-3.5 text-[#a8c7fa]" />
                        <span className="text-[#9aa0a6]">推演字数规模:</span>
                        <strong className="text-[#a8c7fa]">
                          {(
                            dagResult.token_telemetry?.estimated_tokens ?? 0
                          ).toLocaleString()}
                        </strong>
                      </div>
                      <div className="px-2.5 py-1 rounded-md bg-[#131314] border border-[#2d2e30] flex items-center gap-1.5">
                        <Clock className="w-3.5 h-3.5 text-[#81c995]" />
                        <span className="text-[#9aa0a6]">总耗时:</span>
                        <strong className="text-[#81c995]">
                          {Math.round(
                            dagResult.token_telemetry?.total_latency_ms ?? 0
                          )}{" "}
                          ms
                        </strong>
                      </div>
                    </div>
                  </div>

                  {/* 2. Node Topology Execution Stream */}
                  <div className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] space-y-3">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <GitMerge className="w-4 h-4 text-[#a8c7fa]" />
                        <span className="font-semibold text-[#e3e3e3]">
                          参战部门岗位推演流（参战岗位 · 适用业务模块 · 推演结论）
                        </span>
                      </div>
                      <span className="text-[11px] text-[#9aa0a6]">
                        共 {dagResult.dag_nodes?.length ?? 0} 个参战岗位
                      </span>
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      {(dagResult.dag_nodes ?? []).map((node, idx) => {
                        const balls =
                          node.mounted_balls ??
                          node.used_balls ??
                          node.ball_ids ??
                          [];
                        const conclusionText =
                          node.reasoning_summary ??
                          node.output_summary ??
                          node.conclusion ??
                          node.reasoning ??
                          node.proposal ??
                          (typeof node.output === "string"
                            ? node.output
                            : JSON.stringify(node.output ?? ""));
                        const displaySlotName = getSlotDisplayName(
                          node.slot_id,
                          ((node as unknown as Record<string, unknown>)
                            .slot_title as string | undefined) ?? node.slot_name
                        );
                        const stanceLabel = formatNodeStance(node.stance);
                        return (
                          <div
                            key={node.node_id ?? idx}
                            className="p-3.5 rounded-lg bg-[#131314] border border-[#2d2e30] space-y-2 flex flex-col justify-between"
                          >
                            <div className="space-y-2">
                              <div className="flex items-center justify-between gap-2">
                                <div className="flex items-center gap-2">
                                  <span className="w-5 h-5 rounded-full bg-[#a8c7fa]/20 border border-[#a8c7fa] text-[#a8c7fa] font-mono text-[10px] font-bold flex items-center justify-center">
                                    {node.step_index ?? idx + 1}
                                  </span>
                                  <div>
                                    <div className="font-semibold text-[#e3e3e3] text-xs">
                                      {displaySlotName}
                                    </div>
                                    <div className="text-[10px] text-[#9aa0a6]">
                                      {node.department ?? "核心业务部门"}
                                      {node.node_id && <> · <code>{node.node_id}</code></>}
                                    </div>
                                  </div>
                                </div>
                                <div className="flex items-center gap-1.5">
                                  <DagStatusBadge status={node.status} />
                                  {stanceLabel && (
                                    <span className="px-2 py-0.5 rounded text-[10px] bg-[#282a2c] text-[#fdd663] border border-[#3c4043]">
                                      {stanceLabel}
                                    </span>
                                  )}
                                </div>
                              </div>

                              {/* Mounted Capability Modules */}
                              {Array.isArray(balls) && balls.length > 0 && (
                                <div className="flex flex-wrap gap-1">
                                  {balls.map((b, bIdx) => {
                                    const rawLabel =
                                      typeof b === "string"
                                        ? b
                                        : String(
                                          (b as Record<string, unknown>)
                                            .title ??
                                          (b as Record<string, unknown>)
                                            .ball_id ??
                                          "业务模块"
                                        );
                                    const label = formatBallRef(rawLabel);
                                    const bTypeRaw =
                                      typeof b === "object" && b !== null
                                        ? String(
                                          (b as Record<string, unknown>)
                                            .ball_type ?? ""
                                        ).toUpperCase()
                                        : "";
                                    const bTypeLabel =
                                      BALL_TYPE_LABEL[bTypeRaw] ?? "";
                                    return (
                                      <span
                                        key={bIdx}
                                        className="px-2 py-0.5 rounded text-[10px] bg-[#1e1f20] text-[#a8c7fa] border border-[#2d2e30]"
                                      >
                                        {bTypeLabel ? `[${bTypeLabel}] ` : ""}
                                        {label}
                                      </span>
                                    );
                                  })}
                                </div>
                              )}

                              <DagInputProvenance kind="planned" fields={node.input_bindings} />

                              <div className="text-[11px] text-[#e3e3e3] leading-relaxed bg-[#18191b] p-2.5 rounded border border-[#2d2e30]/80 whitespace-pre-wrap">
                                {conclusionText}
                              </div>
                            </div>

                            {Array.isArray(node.risk_flags) &&
                              node.risk_flags.length > 0 && (
                                <div className="flex flex-wrap gap-1 pt-1">
                                  {node.risk_flags.map((rf, rIdx) => (
                                    <span
                                      key={rIdx}
                                      className="px-1.5 py-0.5 rounded text-[10px] bg-[#f28b82]/15 text-[#f28b82] border border-[#f28b82]/30"
                                    >
                                      风险提示: {rf}
                                    </span>
                                  ))}
                                </div>
                              )}
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {rules.length > 0 && (
                    <details className="rounded-xl border border-[#2d2e30] p-3">
                      <summary className="cursor-pointer">引用的规则文本（{rules.length} 条）</summary>
                      <ul className="mt-2 space-y-2">
                        {rules.map((rule, index) => <li key={index}><strong>{rule.title}</strong> {rule.summary}</li>)}
                      </ul>
                    </details>
                  )}
                  {/* 3. Sandbox Calculation Live Execution Panel */}
                  {executions.length > 0 && (
                      <div className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] space-y-3">
                        <div className="flex items-center justify-between">
                          <div className="flex items-center gap-2">
                            <Terminal className="w-4 h-4 text-[#81c995]" />
                            <span className="font-semibold text-[#e3e3e3]">
                              隔离沙箱计算工具实算面板（确定性免模型直算）
                            </span>
                          </div>
                          <span className="text-[11px] text-[#81c995]">
                            已触发 {executions.length} 项计算工具
                          </span>
                        </div>

                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                          {executions.map((sk, idx) => {
                            const inputObj =
                              sk.input_payload ?? sk.inputs ?? {};
                            const outputObj =
                              sk.sandbox_output ?? sk.output_payload ?? sk.output ?? sk.result ?? {};
                            const ok = sk.executed_ok === true;
                            const toolTitle =
                              sk.ball_title ??
                              sk.skill_name ??
                              (sk.ball_id ? formatBallRef(sk.ball_id) : null) ??
                              `计算工具 #${idx + 1}`;
                            return (
                              <div
                                key={sk.execution_id ?? idx}
                                className="p-3 rounded-lg bg-[#131314] border border-[#2d2e30] space-y-2 text-[11px]"
                              >
                                <div className="flex items-center justify-between">
                                  <span className="font-semibold text-[#81c995] flex items-center gap-1.5">
                                    <Code2 className="w-3.5 h-3.5" />
                                    <span>{toolTitle}</span>
                                  </span>
                                  <span
                                    className={`px-2 py-0.5 rounded text-[10px] font-semibold ${ok
                                        ? "bg-[#81c995]/15 text-[#81c995]"
                                        : "bg-[#f28b82]/15 text-[#f28b82]"
                                      }`}
                                  >
                                    {ok ? "隔离沙箱验证通过" : "待复核 / 执行异常"}
                                    {sk.latency_ms
                                      ? ` · ${Math.round(sk.latency_ms)}ms`
                                      : ""}
                                  </span>
                                </div>
                                {(sk.node_id || sk.execution_id) && (
                                  <div className="text-[#9aa0a6] break-all">
                                    {sk.node_id && <>节点 <code>{sk.node_id}</code></>}
                                    {sk.node_id && sk.execution_id && " · "}
                                    {sk.execution_id && <>回执 <code>{sk.execution_id}</code></>}
                                  </div>
                                )}
                                <div className="grid grid-cols-1 gap-1.5 font-mono">
                                  <div className="p-2 rounded bg-[#18191b] border border-[#2d2e30]">
                                    <div className="text-[10px] text-[#9aa0a6] mb-0.5 font-sans">
                                      输入参数:
                                    </div>
                                    <pre className="text-[10px] text-[#a8c7fa] overflow-x-auto whitespace-pre-wrap">
                                      {JSON.stringify(inputObj, null, 2)}
                                    </pre>
                                  </div>
                                  <DagInputProvenance kind="used" fields={sk.input_evidence} inputPayload={inputObj} />
                                  <div className="p-2 rounded bg-[#18191b] border border-[#2d2e30]">
                                    <div className="text-[10px] text-[#9aa0a6] mb-0.5 font-sans">
                                      沙箱实算结果:
                                    </div>
                                    <pre className="text-[10px] text-[#81c995] overflow-x-auto whitespace-pre-wrap">
                                      {JSON.stringify(outputObj, null, 2)}
                                    </pre>
                                  </div>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}

                  {/* 4. Multi-Round Cross-Department Redline Debate Transcript */}
                  {Array.isArray(dagResult.debate_transcript) &&
                    dagResult.debate_transcript.length > 0 && (
                      <div className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] space-y-3">
                        <div className="flex items-center justify-between">
                          <div className="flex items-center gap-2">
                            <Swords className="w-4 h-4 text-[#fdd663]" />
                            <span className="font-semibold text-[#e3e3e3]">
                              多轮跨部门底线博弈辩论实录
                            </span>
                          </div>
                          <span className="text-[11px] text-[#9aa0a6]">
                            业务方提案 vs 财务/审计底线反驳 vs 折中合成
                          </span>
                        </div>

                        <div className="space-y-3">
                          {dagResult.debate_transcript.map((turn, idx) => {
                            const roundNum =
                              turn.round ?? turn.round_index ?? idx + 1;
                            const hasStructuredColumns = Boolean(
                              turn.proposer_argument ||
                              turn.proposal ||
                              turn.reviewer_rebuttal ||
                              turn.rebuttal ||
                              turn.synthesis ||
                              turn.compromise
                            );

                            if (hasStructuredColumns) {
                              return (
                                <div
                                  key={idx}
                                  className="p-3.5 rounded-lg bg-[#131314] border border-[#2d2e30] space-y-2.5"
                                >
                                  <div className="flex items-center justify-between border-b border-[#2d2e30] pb-2">
                                    <span className="font-semibold text-[#fdd663] text-xs">
                                      第 {roundNum} 轮 · 跨部门底线交锋回合
                                    </span>
                                    {Array.isArray(turn.cited_balls) &&
                                      turn.cited_balls.length > 0 && (
                                        <div className="flex flex-wrap gap-1">
                                          {turn.cited_balls.map((cb, cIdx) => (
                                            <span
                                              key={cIdx}
                                              className="px-2 py-0.5 rounded text-[10px] bg-[#1e1f20] text-[#a8c7fa]"
                                            >
                                              引用规则: {formatBallRef(String(cb))}
                                            </span>
                                          ))}
                                        </div>
                                      )}
                                  </div>

                                  <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                                    <div className="p-2.5 rounded bg-[#18191b] border border-[#a8c7fa]/30 space-y-1">
                                      <div className="text-[10px] font-semibold text-[#a8c7fa]">
                                        业务方提案（
                                        {getSlotDisplayName(
                                          turn.proposer_slot_id,
                                          turn.proposer_name ?? "业务提案席"
                                        )}
                                        ）
                                      </div>
                                      <div className="text-[11px] text-[#e3e3e3] leading-relaxed whitespace-pre-wrap">
                                        {turn.proposer_argument ??
                                          turn.proposal ??
                                          "—"}
                                      </div>
                                    </div>

                                    <div className="p-2.5 rounded bg-[#18191b] border border-[#f28b82]/30 space-y-1">
                                      <div className="text-[10px] font-semibold text-[#f28b82]">
                                        财务/审计底线反驳（
                                        {getSlotDisplayName(
                                          turn.reviewer_slot_id,
                                          turn.reviewer_name ?? "风控审核席"
                                        )}
                                        ）
                                      </div>
                                      <div className="text-[11px] text-[#e3e3e3] leading-relaxed whitespace-pre-wrap">
                                        {turn.reviewer_rebuttal ??
                                          turn.rebuttal ??
                                          "—"}
                                      </div>
                                    </div>

                                    <div className="p-2.5 rounded bg-[#18191b] border border-[#81c995]/30 space-y-1">
                                      <div className="text-[10px] font-semibold text-[#81c995]">
                                        本轮折中合成与修正
                                      </div>
                                      <div className="text-[11px] text-[#e3e3e3] leading-relaxed whitespace-pre-wrap">
                                        {turn.synthesis ??
                                          turn.compromise ??
                                          turn.resolution_delta ??
                                          "继续下一轮博弈校准"}
                                      </div>
                                    </div>
                                  </div>
                                </div>
                              );
                            }

                            // Structured slot/stance/argument card or fallback
                            const slotTitle = (turn as Record<string,unknown>).slot_title as string | undefined ?? getSlotDisplayName((turn as Record<string,unknown>).slot_id as string | undefined, String(turn.speaker ?? (turn as Record<string,unknown>).department ?? `发言席 #${idx + 1}`));
                            const stanceCN = turn.stance ? formatNodeStance(String(turn.stance)) : null;
                            const argument = (turn as Record<string,unknown>).argument as string | undefined ?? turn.content ?? null;
                            const concession = ((turn as Record<string,unknown>).concession_or_demand ?? (turn as Record<string,unknown>).concession) as string | undefined ?? null;
                            const citedIds: string[] = Array.isArray((turn as Record<string,unknown>).cited_ball_ids) ? ((turn as Record<string,unknown>).cited_ball_ids as unknown[]).map(String) : [];
                            return (
                              <div
                                key={idx}
                                className="p-3 rounded-lg bg-[#131314] border border-[#2d2e30] space-y-1.5"
                              >
                                <div className="flex items-center justify-between">
                                  <span className="font-semibold text-[#a8c7fa] text-xs">
                                    [第 {roundNum} 轮] {slotTitle}
                                  </span>
                                  {stanceCN && (
                                    <span className="px-2 py-0.5 rounded text-[10px] bg-[#fdd663]/15 text-[#fdd663] border border-[#fdd663]/30">
                                      {stanceCN}
                                    </span>
                                  )}
                                </div>
                                {argument && (
                                  <div className="text-[11px] text-[#e3e3e3] leading-relaxed whitespace-pre-wrap">{argument}</div>
                                )}
                                {concession && (
                                  <div className="text-[11px] text-[#81c995] leading-relaxed">修正诉求: {concession}</div>
                                )}
                                {citedIds.length > 0 && (
                                  <div className="flex flex-wrap gap-1 pt-1">
                                    {citedIds.map((cb, ci) => (
                                      <span key={ci} className="px-1.5 py-0.5 rounded text-[10px] bg-[#1e1f20] text-[#a8c7fa]">
                                        引用规则: {formatBallRef(cb)}
                                      </span>
                                    ))}
                                  </div>
                                )}
                                {!argument && !concession && (
                                  <div className="text-[11px] text-[#9aa0a6] leading-relaxed whitespace-pre-wrap">
                                    {String((turn as Record<string,unknown>).summary ?? "")}
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}

                  {/* 5. Final Consensus Resolution */}
                  {dagResult.consensus_resolution && (
                    <div className="p-4 rounded-xl bg-gradient-to-r from-[#18191b] to-[#1e2229] border border-[#81c995]/50 space-y-3">
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <Gavel className="w-4 h-4 text-[#81c995]" />
                          <span className="font-semibold text-sm text-[#81c995]">
                            最终跨部门联合决议书
                          </span>
                        </div>
                        {dagResult.consensus_resolution.redline_compliance && (
                          <span className="px-2.5 py-0.5 rounded text-[10px] font-semibold bg-[#81c995]/15 text-[#81c995] border border-[#81c995]/30">
                            风控合规状态:{" "}
                            {String(dagResult.consensus_resolution.redline_compliance)
                              .replace(/COMPLIANT|PASS|PASSED|VERIFIED/gi, "合规通过")
                              .replace(/CONDITIONAL/gi, "附条件合规")
                              .replace(/VIOLATION|BLOCKED|FAIL/gi, "触发风控底线")}
                          </span>
                        )}
                      </div>

                      <div className="text-xs text-[#e3e3e3] leading-relaxed bg-[#131314] p-3.5 rounded-lg border border-[#2d2e30] whitespace-pre-wrap">
                        {dagResult.consensus_resolution.summary ??
                          dagResult.consensus_resolution.decision ??
                          dagResult.consensus_resolution.final_plan ??
                          dagResult.consensus_resolution.verdict ??
                          JSON.stringify(
                            dagResult.consensus_resolution,
                            null,
                            2
                          )}
                      </div>

                      {Array.isArray(
                        dagResult.consensus_resolution.action_items
                      ) &&
                        dagResult.consensus_resolution.action_items.length >
                        0 && (
                          <div className="space-y-1.5">
                            <div className="text-[11px] font-medium text-[#a8c7fa]">
                              跨部门执行动作清单:
                            </div>
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                              {dagResult.consensus_resolution.action_items.map(
                                (item, idx) => (
                                  <div
                                    key={idx}
                                    className="p-2 rounded bg-[#131314] border border-[#2d2e30] text-[11px] text-[#e3e3e3] flex items-start gap-2"
                                  >
                                    <CheckCircle2 className="w-3.5 h-3.5 text-[#81c995] shrink-0 mt-0.5" />
                                    <span>
                                      {typeof item === "string"
                                        ? item
                                        : JSON.stringify(item)}
                                    </span>
                                  </div>
                                )
                              )}
                            </div>
                          </div>
                        )}

                      {Array.isArray((dagResult.consensus_resolution as Record<string,unknown>).suggested_borrow_balls) &&
                        ((dagResult.consensus_resolution as Record<string,unknown>).suggested_borrow_balls as unknown[]).length > 0 && (
                          <div className="space-y-1.5">
                            <div className="text-[11px] font-medium text-[#fdd663]">
                              建议临时借调的能力模块:
                            </div>
                            <div className="flex flex-wrap gap-1.5">
                              {((dagResult.consensus_resolution as Record<string,unknown>).suggested_borrow_balls as unknown[]).map((b: unknown, idx: number) => {
                                if (typeof b === "string") {
                                  return (
                                    <span key={idx} className="px-2.5 py-1 rounded bg-[#fdd663]/10 border border-[#fdd663]/30 text-[11px] text-[#fdd663]">
                                      {formatBallRef(b)}
                                    </span>
                                  );
                                }
                                const obj = (b && typeof b === "object" ? b : {}) as Record<string, unknown>;
                                const rawTitle = obj.ball_title ?? obj.title ?? obj.ball_id ?? "";
                                const displayTitle = formatBallRef(String(rawTitle || "关联业务规则"));
                                const lenderSlot = obj.lender_slot_name ? String(obj.lender_slot_name) : "";
                                return (
                                  <span key={idx} className="px-2.5 py-1 rounded bg-[#fdd663]/10 border border-[#fdd663]/30 text-[11px] text-[#fdd663]">
                                    {displayTitle}
                                    {lenderSlot ? `（借自：${lenderSlot}）` : ""}
                                  </span>
                                );
                              })}
                            </div>
                          </div>
                        )}
                    </div>
                  )}
                </div>
              )}
            </>
          ) : (
            /* Tab 2: Dual-Slot Head-to-Head Adversarial Debate */
            <div className="space-y-4">
              <div className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Scale className="w-4 h-4 text-[#fdd663]" />
                    <span className="font-semibold text-[#e3e3e3]">
                      双岗位针锋相对博弈辩论配置台
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[11px] text-[#9aa0a6]">
                      典型冲突辩题一键装填:
                    </span>
                    {SAMPLE_DEBATE_TOPICS.map((t, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => setDebateTopic(t)}
                        className="px-2 py-0.5 rounded bg-[#131314] hover:bg-[#282a2c] border border-[#3c4043] text-[10px] text-[#fdd663]"
                      >
                        辩题 #{idx + 1}
                      </button>
                    ))}
                  </div>
                </div>

                {availableSlots.length === 0 && (
                  <div className="p-3 rounded-lg bg-[#fdd663]/10 border border-[#fdd663]/30 text-[11px] text-[#fdd663]">
                    当前暂无已加载的企业岗位数据，请先在工作台完成企业架构初始化后再发起双岗位辩论。
                  </div>
                )}

                <form
                  onSubmit={handleRunAdversarialDebate}
                  className="space-y-3"
                >
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                    <div className="space-y-1">
                      <label className="text-[11px] text-[#a8c7fa] font-medium block">
                        正方提案岗位
                      </label>
                      <select
                        value={proposerSlotId}
                        onChange={(e) => setProposerSlotId(e.target.value)}
                        disabled={availableSlots.length === 0}
                        className="w-full bg-[#131314] border border-[#a8c7fa]/50 rounded-lg px-3 py-2 text-xs text-[#e3e3e3] outline-none disabled:opacity-50"
                      >
                        {availableSlots.length === 0 ? (
                          <option value="">暂无可用岗位</option>
                        ) : (
                          availableSlots.map((s) => (
                            <option key={s.slot_id} value={s.slot_id}>
                              {formatSlotOption(s)}
                            </option>
                          ))
                        )}
                      </select>
                    </div>

                    <div className="space-y-1">
                      <label className="text-[11px] text-[#f28b82] font-medium block">
                        反方风控审核岗位
                      </label>
                      <select
                        value={reviewerSlotId}
                        onChange={(e) => setReviewerSlotId(e.target.value)}
                        disabled={availableSlots.length === 0}
                        className="w-full bg-[#131314] border border-[#f28b82]/50 rounded-lg px-3 py-2 text-xs text-[#e3e3e3] outline-none disabled:opacity-50"
                      >
                        {availableSlots.length === 0 ? (
                          <option value="">暂无可用岗位</option>
                        ) : (
                          availableSlots.map((s) => (
                            <option key={s.slot_id} value={s.slot_id}>
                              {formatSlotOption(s)}
                            </option>
                          ))
                        )}
                      </select>
                    </div>

                    <div className="space-y-1">
                      <label className="text-[11px] text-[#81c995] font-medium block">
                        终审裁决管理岗位
                      </label>
                      <select
                        value={arbiterSlotId}
                        onChange={(e) => setArbiterSlotId(e.target.value)}
                        disabled={availableSlots.length === 0}
                        className="w-full bg-[#131314] border border-[#81c995]/50 rounded-lg px-3 py-2 text-xs text-[#e3e3e3] outline-none disabled:opacity-50"
                      >
                        {availableSlots.length === 0 ? (
                          <option value="">暂无可用岗位</option>
                        ) : (
                          availableSlots.map((s) => (
                            <option key={s.slot_id} value={s.slot_id}>
                              {formatSlotOption(s)}
                            </option>
                          ))
                        )}
                      </select>
                    </div>
                  </div>

                  <div className="space-y-1">
                    <label className="text-[11px] text-[#9aa0a6] block">
                      对抗辩题与利益冲突焦点
                    </label>
                    <textarea
                      required
                      rows={2}
                      value={debateTopic}
                      onChange={(e) => setDebateTopic(e.target.value)}
                      placeholder="输入正反双方需要援引各自岗位业务规则展开交锋的具体业务议题..."
                      className="w-full bg-[#131314] border border-[#3c4043] focus:border-[#fdd663] rounded-lg px-3 py-2 text-xs text-[#e3e3e3] outline-none"
                    />
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-2">
                      <span className="text-[11px] text-[#9aa0a6]">
                        对抗交锋轮数:
                      </span>
                      {[1, 2, 3, 4].map((r) => (
                        <button
                          key={r}
                          type="button"
                          onClick={() => setDebateRoundsCount(r)}
                          className={`w-7 h-7 rounded-md font-mono text-xs border transition ${debateRoundsCount === r
                              ? "bg-[#fdd663] text-[#131314] border-[#fdd663] font-bold"
                              : "bg-[#131314] text-[#9aa0a6] border-[#3c4043]"
                            }`}
                        >
                          {r}
                        </button>
                      ))}
                    </div>

                    <button
                      type="submit"
                      disabled={
                        runningDebate ||
                        !debateTopic.trim() ||
                        availableSlots.length === 0 ||
                        !proposerSlotId ||
                        !reviewerSlotId
                      }
                      className="px-5 py-2 rounded-lg bg-[#fdd663] hover:bg-[#fde082] text-[#131314] font-semibold text-xs flex items-center gap-2 disabled:opacity-40 transition shadow-md"
                    >
                      {runningDebate ? (
                        <>
                          <Loader2 className="w-4 h-4 animate-spin" />
                          <span>
                            正反岗位正在援引业务规程条款进行多轮交锋...
                          </span>
                        </>
                      ) : (
                        <>
                          <Swords className="w-4 h-4" />
                          <span>启动双岗位多轮对抗辩论</span>
                        </>
                      )}
                    </button>
                  </div>
                </form>
              </div>

              {runningDebate && (
                <div className="p-8 rounded-xl bg-[#18191b] border border-[#fdd663]/40 flex flex-col items-center justify-center gap-3 text-center">
                  <Loader2 className="w-7 h-7 text-[#fdd663] animate-spin" />
                  <div className="text-sm font-medium text-[#e3e3e3]">
                    正方岗位（{getSlotDisplayName(proposerSlotId)}）与 反方岗位（
                    {getSlotDisplayName(reviewerSlotId)}）正在激辩...
                  </div>
                  <p className="text-[11px] text-[#9aa0a6]">
                    双方正在检索各自配置的业务资料、审批权限与风控底线条款进行针锋相对质证，随后由{" "}
                    {getSlotDisplayName(arbiterSlotId)} 出具终审裁决
                  </p>
                </div>
              )}

              {debateResult && (
                <div className="space-y-4">
                  {/* Telemetry Bar */}
                  <div className="p-3 rounded-xl bg-[#18191b] border border-[#2d2e30] flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <div className="flex items-center gap-2">
                      <span className="px-2 py-0.5 rounded bg-[#fdd663]/15 text-[#fdd663] border border-[#fdd663]/30 font-semibold">
                        沙盘预演 · 辩论实录
                      </span>
                      <span className="text-[#e3e3e3] font-medium">
                        {debateResult.topic}
                      </span>
                    </div>
                    <div className="flex items-center gap-3 text-[#9aa0a6]">
                      <span>
                        推演调用:{" "}
                        <strong className="text-[#fdd663]">
                          {debateResult.token_telemetry?.llm_calls ?? 0} 次
                        </strong>
                      </span>
                      <span>·</span>
                      <span>
                        字数规模:{" "}
                        <strong className="text-[#a8c7fa]">
                          {(
                            debateResult.token_telemetry?.estimated_tokens ?? 0
                          ).toLocaleString()}
                        </strong>
                      </span>
                      <span>·</span>
                      <span>
                        耗时:{" "}
                        <strong className="text-[#81c995]">
                          {Math.round(
                            debateResult.token_telemetry?.total_latency_ms ?? 0
                          )}
                          ms
                        </strong>
                      </span>
                    </div>
                  </div>

                  {/* Rounds List */}
                  <div className="space-y-3">
                    {(debateResult.rounds ?? []).map((rd, idx) => {
                      const rNum = rd.round ?? rd.round_number ?? idx + 1;
                      const propCitations =
                        rd.proposer_cited_balls ?? rd.proposer_citations ?? rd.cited_balls ?? [];
                      const revCitations = rd.reviewer_cited_balls ?? rd.reviewer_citations ?? [];
                      return (
                        <div
                          key={idx}
                          className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] space-y-3"
                        >
                          <div className="flex items-center justify-between border-b border-[#2d2e30] pb-2">
                            <span className="font-bold text-[#fdd663] text-xs">
                              第 {rNum} 轮针锋相对质证
                            </span>
                            {rd.clash_point && (
                              <span className="text-[11px] text-[#9aa0a6]">
                                交锋焦点:{" "}
                                <strong className="text-[#e3e3e3]">
                                  {rd.clash_point}
                                </strong>
                              </span>
                            )}
                          </div>

                          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                            {/* Proposer Card */}
                            <div className="p-3 rounded-lg bg-[#131314] border border-[#a8c7fa]/40 space-y-2">
                              <div className="flex items-center justify-between">
                                <span className="font-semibold text-[#a8c7fa] text-xs">
                                  正方提案席（
                                  {getSlotDisplayName(
                                    rd.proposer_slot_id ?? proposerSlotId,
                                    rd.proposer_name
                                  )}
                                  ）
                                </span>
                              </div>
                              <div className="text-[11px] text-[#e3e3e3] leading-relaxed whitespace-pre-wrap">
                                {rd.proposer_statement ??
                                  rd.proposer_argument ??
                                  "—"}
                              </div>
                              {Array.isArray(propCitations) &&
                                propCitations.length > 0 && (
                                  <div className="flex flex-wrap gap-1 pt-1">
                                    {propCitations.map((c, cIdx) => (
                                      <span
                                        key={cIdx}
                                        className="px-2 py-0.5 rounded text-[10px] bg-[#a8c7fa]/15 text-[#a8c7fa]"
                                      >
                                        引用条款: {formatBallRef(String(c))}
                                      </span>
                                    ))}
                                  </div>
                                )}
                            </div>

                            {/* Reviewer Card */}
                            <div className="p-3 rounded-lg bg-[#131314] border border-[#f28b82]/40 space-y-2">
                              <div className="flex items-center justify-between">
                                <span className="font-semibold text-[#f28b82] text-xs">
                                  反方风控审核席（
                                  {getSlotDisplayName(
                                    rd.reviewer_slot_id ?? reviewerSlotId,
                                    rd.reviewer_name
                                  )}
                                  ）
                                </span>
                              </div>
                              <div className="text-[11px] text-[#e3e3e3] leading-relaxed whitespace-pre-wrap">
                                {rd.reviewer_statement ??
                                  rd.reviewer_rebuttal ??
                                  "—"}
                              </div>
                              {Array.isArray(revCitations) &&
                                revCitations.length > 0 && (
                                  <div className="flex flex-wrap gap-1 pt-1">
                                    {revCitations.map((c, cIdx) => (
                                      <span
                                        key={cIdx}
                                        className="px-2 py-0.5 rounded text-[10px] bg-[#f28b82]/15 text-[#f28b82]"
                                      >
                                        引用底线: {formatBallRef(String(c))}
                                      </span>
                                    ))}
                                  </div>
                                )}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  {/* Arbiter Final Verdict */}
                  {debateResult.final_verdict && (
                    <div className="p-4 rounded-xl bg-gradient-to-r from-[#18191b] to-[#1f241d] border border-[#81c995]/60 space-y-2.5">
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <Gavel className="w-4 h-4 text-[#81c995]" />
                          <span className="font-semibold text-sm text-[#81c995]">
                            管理层终审判决书（
                            {getSlotDisplayName(
                              debateResult.final_verdict.arbiter_slot_id ??
                                arbiterSlotId,
                              debateResult.final_verdict.arbiter_name
                            )}
                            ）
                          </span>
                        </div>
                        {debateResult.final_verdict.winner && (
                          <span className="px-2.5 py-0.5 rounded text-[10px] font-semibold bg-[#81c995]/20 text-[#81c995] border border-[#81c995]/40">
                            裁决倾向:{" "}
                            {String(debateResult.final_verdict.winner)
                              .replace(/PROPOSER/gi, "支持正方提案")
                              .replace(/REVIEWER/gi, "采纳反方风控意见")
                              .replace(/COMPROMISE|BALANCED|CONDITIONAL/gi, "折中附条件放行")}
                          </span>
                        )}
                      </div>

                      {debateResult.final_verdict.verdict && (
                        <div className="flex items-center gap-2 text-[11px]">
                          <span className="text-[#9aa0a6]">终审状态：</span>
                          <span className="px-2 py-0.5 rounded bg-[#fdd663]/15 text-[#fdd663] border border-[#fdd663]/30 font-semibold">
                            {String(debateResult.final_verdict.verdict)
                              .replace(/PENDING_APPROVAL/gi, "待审批")
                              .replace(/APPROVED/gi, "已批准")
                              .replace(/REJECTED/gi, "已否决")
                              .replace(/CONDITIONAL/gi, "附条件批准")}
                          </span>
                        </div>
                      )}
                      <div className="text-xs text-[#e3e3e3] leading-relaxed bg-[#131314] p-3.5 rounded-lg border border-[#2d2e30] whitespace-pre-wrap">
                        {debateResult.final_verdict.summary ??
                          debateResult.final_verdict.rationale ??
                          debateResult.final_verdict.ruling ??
                          debateResult.final_verdict.decision ??
                          ""}
                      </div>

                      {Array.isArray(
                        (debateResult.final_verdict as Record<string,unknown>).mandatory_guardrails ??
                        debateResult.final_verdict.binding_conditions ??
                        debateResult.final_verdict.conditions
                      ) && (
                          <div className="flex flex-wrap gap-1.5 pt-1">
                            {(
                              ((debateResult.final_verdict as Record<string,unknown>).mandatory_guardrails as unknown[]) ??
                              debateResult.final_verdict.binding_conditions ??
                              debateResult.final_verdict.conditions ??
                              []
                            ).map((cond: unknown, idx: number) => (
                              <span
                                key={idx}
                                className="px-2.5 py-1 rounded bg-[#131314] border border-[#81c995]/30 text-[11px] text-[#81c995]"
                              >
                                ✓ 约束条件 #{idx + 1}: {String(cond)}
                              </span>
                            ))}
                          </div>
                        )}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
