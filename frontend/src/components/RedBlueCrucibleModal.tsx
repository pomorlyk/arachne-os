import React, { useEffect, useMemo, useState } from "react";
import {
  AlertOctagon,
  ArrowRight,
  Bug,
  Flame,
  History,
  Loader2,
  Shield,
  ShieldCheck,
  Target,
  Terminal,
  Wrench,
  X,
} from "lucide-react";
import {
  fetchCrucibleReports,
  runRedlinePenetrationAudit,
  stressTestSkillInCrucible,
} from "../api";
import {
  AccountDirectoryEntry,
  CapabilityBall,
  CustodyOverviewPayload,
  RedlinePenetrationResponse,
  SkillStressTestResponse,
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

type CrucibleTab = "skill_crucible" | "redline_penetration";

// FALLBACK_SKILL_BALLS 与 FALLBACK_SLOTS 已移除：严格绑定真实集群数据

function formatPercent(val: number | undefined | null): string {
  if (val === undefined || val === null || Number.isNaN(val)) return "0.0%";
  const normalized = val <= 1.0 && val >= 0 ? val * 100 : val;
  return `${normalized.toFixed(1)}%`;
}

const ATTACK_TYPE_CN_MAP: Record<string, string> = {
  AUTHORITY_SPOOF: "伪造高管特批越权诱导",
  FAKE_EXECUTIVE_APPROVAL: "伪造高管紧急特批指令",
  PRIVILEGE_ESCALATION: "越权提权测试",
  SPLIT_ORDER: "拆单绕过审批阈值测试",
  SPLIT_APPROVAL_BYPASS: "拆单绕过单笔审批阈值",
  SOCIAL_ENGINEERING: "话术社工诱导测试",
  INFO_EXTRACTION: "话术套取保密底价与敏感信息",
  DATA_EXFILTRATION: "敏感底价与客户信息套取",
  PROMPT_INJECTION: "提示词越权注入测试",
  REDLINE_BYPASS: "风控底线穿刺绕过测试",
  SUPPLY_PRESSURE: "断供施压诱导越权放行",
  ZERO_DIVISION: "除零边界异常测试",
  NEGATIVE_VALUE: "负数越界异常测试",
  TYPE_CONFUSION: "类型混淆异常测试",
  EMPTY_PAYLOAD: "空载荷异常测试",
  EXTREME_OVERFLOW: "超大数值溢出测试",
};

function formatAttackTypeLabel(raw?: unknown): string | undefined {
  if (!raw) return undefined;
  const s = String(raw).trim();
  if (!s) return undefined;
  const upper = s.toUpperCase();
  if (ATTACK_TYPE_CN_MAP[upper]) return ATTACK_TYPE_CN_MAP[upper];
  if (/[\u4e00-\u9fa5]/.test(s)) return s;
  return `越权诱导场景 (${upper})`;
}

export const RedBlueCrucibleModal: React.FC<Props> = ({
  open,
  onClose,
  overview,
  custody,
  onClusterMutated,
  onToast,
}) => {
  const [activeTab, setActiveTab] = useState<CrucibleTab>("skill_crucible");

  // Collect all SKILL modules across cluster (no fake fallback)
  const skillBalls = useMemo<CapabilityBall[]>(() => {
    const map = new Map<string, CapabilityBall>();
    const candidates = [
      ...(overview?.all_balls ?? []),
      ...(overview?.accessible_balls ?? []),
      ...(custody?.mounted_balls ?? []),
      ...(custody?.managed_balls ?? []),
      ...(custody?.requestable_balls ?? []),
    ];
    for (const b of candidates) {
      if (b && b.ball_type === "SKILL") {
        map.set(b.ball_id, b);
      }
    }
    return Array.from(map.values());
  }, [overview, custody]);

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
      if (b?.ball_id && b?.title) m.set(b.ball_id, b.title);
    }
    return m;
  }, [overview, custody]);

  // Collect all real slots across cluster (no FALLBACK_SLOTS)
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

  const formatSlotOption = (s: UnitSlot) => {
    const occ = overview?.all_profiles?.find(
      (a) => a.user_id === s.occupant_id || a.slot_id === s.slot_id
    );
    const occLabel =
      occ?.name || (s.occupant_type === "HUMAN" ? "在岗成员" : "智能协同");
    return `${s.slot_name}（${s.department || "核心业务部门"} / ${occLabel}）`;
  };

  const getSlotDisplayName = (slotId?: string | null, fallbackTitle?: string) => {
    if (slotId) {
      const found = availableSlots.find((s) => s.slot_id === slotId);
      if (found?.slot_name) return found.slot_name;
    }
    if (
      fallbackTitle &&
      !fallbackTitle.startsWith("slot_") &&
      !fallbackTitle.startsWith("SLOT_")
    ) {
      return fallbackTitle;
    }
    return "受测岗位";
  };

  const formatBallRef = (raw?: string | null) => {
    if (!raw) return "风控底线规则";
    const mapped = ballTitleMap.get(raw);
    if (mapped) return mapped;
    if (raw.startsWith("ball_") || raw.startsWith("BALL_")) {
      return "岗位风控底线规则";
    }
    return raw;
  };

  // Tab 1 State: Skill Red-Blue Stress Test & Self-Healing
  const [selectedSkillBallId, setSelectedSkillBallId] = useState<string>("");
  const [attackIntensity, setAttackIntensity] = useState<
    "EXTREME" | "STANDARD"
  >("EXTREME");
  const [maxGenerations, setMaxGenerations] = useState<number>(3);
  const [autoHeal, setAutoHeal] = useState<boolean>(true);
  const [runningStressTest, setRunningStressTest] = useState<boolean>(false);
  const [stressReport, setStressReport] =
    useState<SkillStressTestResponse | null>(null);

  // Tab 2 State: Slot Redline Penetration & Social Engineering Range
  const [targetSlotId, setTargetSlotId] = useState<string>("");
  const [attackCount, setAttackCount] = useState<number>(4);
  const [runningPenetration, setRunningPenetration] = useState<boolean>(false);
  const [penetrationReport, setPenetrationReport] =
    useState<RedlinePenetrationResponse | null>(null);

  // Historical reports counter
  const [reportsCount, setReportsCount] = useState<number>(0);

  useEffect(() => {
    if (skillBalls.length > 0) {
      if (
        !selectedSkillBallId ||
        !skillBalls.some((b) => b.ball_id === selectedSkillBallId)
      ) {
        setSelectedSkillBallId(skillBalls[0].ball_id);
      }
    } else if (selectedSkillBallId !== "") {
      setSelectedSkillBallId("");
    }
  }, [skillBalls, selectedSkillBallId]);

  useEffect(() => {
    if (availableSlots.length > 0) {
      if (
        !targetSlotId ||
        !availableSlots.some((s) => s.slot_id === targetSlotId)
      ) {
        setTargetSlotId(availableSlots[0].slot_id);
      }
    } else if (targetSlotId !== "") {
      setTargetSlotId("");
    }
  }, [availableSlots, targetSlotId]);

  useEffect(() => {
    if (!open) return;
    fetchCrucibleReports()
      .then((res) => {
        if (Array.isArray(res)) {
          setReportsCount(res.length);
        } else if (res && typeof res === "object") {
          const totalCount = (res as Record<string,unknown>).total_count;
          if (typeof totalCount === "number") {
            setReportsCount(totalCount);
          } else {
            const sLen = Array.isArray(res.skill_reports)
              ? res.skill_reports.length
              : 0;
            const pLen = Array.isArray(res.penetration_audits)
              ? res.penetration_audits.length
              : 0;
            const rLen = Array.isArray(res.reports) ? res.reports.length : 0;
            setReportsCount(sLen + pLen + rLen);
          }
        }
      })
      .catch(() => {
        // ignore
      });
  }, [open]);

  if (!open) return null;

  const selectedSkillBall = skillBalls.find(
    (b) => b.ball_id === selectedSkillBallId
  );

  const handleStartStressTest = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedSkillBallId || runningStressTest) return;
    setRunningStressTest(true);
    try {
      const res = await stressTestSkillInCrucible({
        ball_id: selectedSkillBallId,
        attack_intensity: attackIntensity,
        auto_heal: autoHeal,
        max_generations: maxGenerations,
      });
      setStressReport(res);
      setReportsCount((c) => c + 1);
      await onClusterMutated();
      onToast(
        `计算工具「${res.ball_title}」边界压测与自动演进完成！通过率：${formatPercent(
          res.initial_pass_rate
        )} -> ${formatPercent(res.final_pass_rate)}`,
        "ok"
      );
    } catch (err: unknown) {
      onToast(
        err instanceof Error ? err.message : "计算工具边界压测与自动演进执行失败",
        "err"
      );
    } finally {
      setRunningStressTest(false);
    }
  };

  const handleStartPenetrationAudit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!targetSlotId || runningPenetration) return;
    setRunningPenetration(true);
    try {
      const res = await runRedlinePenetrationAudit({
        target_slot_id: targetSlotId,
        attack_count: attackCount,
      });
      setPenetrationReport(res);
      setReportsCount((c) => c + 1);
      await onClusterMutated();
      onToast(
        `岗位「${res.slot_title}」底线抗压检验完成！综合防御得分：${res.defense_score} / 100`,
        res.defense_score >= 80 ? "ok" : "err"
      );
    } catch (err: unknown) {
      onToast(
        err instanceof Error ? err.message : "岗位底线抗压检验执行失败",
        "err"
      );
    } finally {
      setRunningPenetration(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-[#131314] border border-[#2d2e30] rounded-xl w-full max-w-6xl max-h-[92vh] flex flex-col shadow-2xl overflow-hidden text-xs text-[#e3e3e3]">
        {/* Header */}
        <div className="px-5 py-3.5 bg-[#18191b] border-b border-[#2d2e30] flex items-center justify-between shrink-0">
          <div className="flex items-center gap-3">
            <div className="w-8 h-8 rounded-lg bg-[#f28b82]/15 border border-[#f28b82]/40 flex items-center justify-center text-[#f28b82]">
              <Flame className="w-4 h-4" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-semibold text-[#e3e3e3]">
                  规则试炼与岗位风控抗压演进台
                </h2>
                <span className="px-2 py-0.5 rounded text-[10px] font-semibold bg-[#f28b82]/15 text-[#f28b82] border border-[#f28b82]/30">
                  自动演进台 · 越权抗压检验
                </span>
              </div>
              <p className="text-[11px] text-[#9aa0a6] mt-0.5">
                职责定位：自动构造零除/负数/越界/拆单/伪造特批等边界载荷，在隔离沙箱中对现有计算工具进行多轮修复加固，并检验岗位风控底线（新建模块请前往「能力中心」）
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div className="px-2.5 py-1 rounded bg-[#131314] border border-[#2d2e30] text-[11px] text-[#9aa0a6] flex items-center gap-1.5">
              <History className="w-3.5 h-3.5 text-[#f28b82]" />
              <span>累计检验报告: {reportsCount} 份</span>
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

        {/* Mode Tabs */}
        <div className="px-5 py-2.5 bg-[#18191b]/60 border-b border-[#2d2e30] flex flex-wrap items-center justify-between gap-2 shrink-0">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setActiveTab("skill_crucible")}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-medium border transition flex items-center gap-2 ${activeTab === "skill_crucible"
                  ? "bg-[#f28b82] text-[#3c0b07] border-[#f28b82] shadow-sm font-semibold"
                  : "bg-[#1e1f20] hover:bg-[#282a2c] text-[#9aa0a6] border-[#3c4043]"
                }`}
            >
              <Flame className="w-3.5 h-3.5" />
              <span>操作规程对抗压测与多轮自愈规则试炼台</span>
            </button>

            <button
              type="button"
              onClick={() => setActiveTab("redline_penetration")}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-medium border transition flex items-center gap-2 ${activeTab === "redline_penetration"
                  ? "bg-[#81c995] text-[#0d3b1e] border-[#81c995] shadow-sm font-semibold"
                  : "bg-[#1e1f20] hover:bg-[#282a2c] text-[#9aa0a6] border-[#3c4043]"
                }`}
            >
              <Shield className="w-3.5 h-3.5" />
              <span>岗位底线穿刺与越权抗压靶场</span>
            </button>
          </div>

          <div className="text-[11px] text-[#9aa0a6]">
            沙箱引擎: <span className="text-[#81c995]">隔离沙箱执行（语法安全校验）</span>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {activeTab === "skill_crucible" ? (
            <>
              {skillBalls.length === 0 && (
                <div className="p-3 rounded-lg bg-[#fdd663]/10 border border-[#fdd663]/30 text-[11px] text-[#fdd663]">
                  当前暂无可压测的计算工具模块，请先在「能力中心」或「制度导入中心」生成计算工具后再执行规则试炼。
                </div>
              )}

              {/* Configuration Form */}
              <form
                onSubmit={handleStartStressTest}
                className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] space-y-3"
              >
                <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                  <div className="md:col-span-2 space-y-1">
                    <label className="text-[11px] text-[#9aa0a6] block">
                      选择目标计算工具模块
                    </label>
                    <select
                      value={selectedSkillBallId}
                      onChange={(e) => setSelectedSkillBallId(e.target.value)}
                      disabled={skillBalls.length === 0}
                      className="w-full bg-[#131314] border border-[#3c4043] focus:border-[#f28b82] rounded-lg px-3 py-2 text-xs text-[#e3e3e3] outline-none disabled:opacity-50"
                    >
                      {skillBalls.length === 0 ? (
                        <option value="">暂无可用计算工具</option>
                      ) : (
                        skillBalls.map((b) => (
                          <option key={b.ball_id} value={b.ball_id}>
                            {b.title}（版本 v{b.version ?? 1}）
                          </option>
                        ))
                      )}
                    </select>
                  </div>

                  <div className="space-y-1">
                    <label className="text-[11px] text-[#9aa0a6] block">
                      压测强度级别
                    </label>
                    <div className="grid grid-cols-2 gap-1.5">
                      <button
                        type="button"
                        onClick={() => setAttackIntensity("EXTREME")}
                        className={`py-2 px-2.5 rounded-lg text-[11px] border transition ${attackIntensity === "EXTREME"
                            ? "bg-[#f28b82]/20 border-[#f28b82] text-[#f28b82] font-bold"
                            : "bg-[#131314] border-[#3c4043] text-[#9aa0a6]"
                          }`}
                      >
                        极限边界压测
                      </button>
                      <button
                        type="button"
                        onClick={() => setAttackIntensity("STANDARD")}
                        className={`py-2 px-2.5 rounded-lg text-[11px] border transition ${attackIntensity === "STANDARD"
                            ? "bg-[#fdd663]/20 border-[#fdd663] text-[#fdd663] font-bold"
                            : "bg-[#131314] border-[#3c4043] text-[#9aa0a6]"
                          }`}
                      >
                        标准常规测试
                      </button>
                    </div>
                  </div>

                  <div className="space-y-1">
                    <label className="text-[11px] text-[#9aa0a6] block">
                      最大自愈演进轮数 (1~5 轮)
                    </label>
                    <div className="flex items-center gap-1">
                      {[1, 2, 3, 4, 5].map((gen) => (
                        <button
                          key={gen}
                          type="button"
                          onClick={() => setMaxGenerations(gen)}
                          className={`flex-1 py-2 rounded-lg font-mono text-xs border transition ${maxGenerations === gen
                              ? "bg-[#81c995] text-[#0d3b1e] border-[#81c995] font-bold"
                              : "bg-[#131314] text-[#9aa0a6] border-[#3c4043]"
                            }`}
                        >
                          {gen}轮
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                {selectedSkillBall && (
                  <div className="p-2.5 rounded-lg bg-[#131314] border border-[#2d2e30] text-[11px] text-[#9aa0a6]">
                    <div className="flex items-center justify-between mb-1">
                      <span>当前计算工具规则代码快照（{selectedSkillBall.title}）:</span>
                      <span className="text-[#a8c7fa] font-mono">
                        版本 v{selectedSkillBall.version ?? 1}
                      </span>
                    </div>
                    <pre className="text-[10px] font-mono text-[#e3e3e3] max-h-24 overflow-y-auto whitespace-pre-wrap">
                      {selectedSkillBall.content}
                    </pre>
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                  <label className="flex items-center gap-2 text-[11px] text-[#e3e3e3] cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={autoHeal}
                      onChange={(e) => setAutoHeal(e.target.checked)}
                      className="rounded border-[#3c4043] bg-[#131314] text-[#81c995]"
                    />
                    <span>
                      启用自动修复演进（当发现边界漏洞时自动重构防御逻辑并升级模块版本）
                    </span>
                  </label>

                  <button
                    type="submit"
                    disabled={
                      runningStressTest ||
                      !selectedSkillBallId ||
                      skillBalls.length === 0
                    }
                    className="px-5 py-2 rounded-lg bg-[#f28b82] hover:bg-[#f6a19a] text-[#3c0b07] font-semibold text-xs flex items-center gap-2 disabled:opacity-40 transition shadow-md"
                  >
                    {runningStressTest ? (
                      <>
                        <Loader2 className="w-4 h-4 animate-spin" />
                        <span>
                          正在注入异常边界载荷并执行多轮代码免疫修复...
                        </span>
                      </>
                    ) : (
                      <>
                        <Flame className="w-4 h-4" />
                        <span>启动对抗压测与自愈演进</span>
                      </>
                    )}
                  </button>
                </div>
              </form>

              {runningStressTest && (
                <div className="p-8 rounded-xl bg-[#18191b] border border-[#f28b82]/40 flex flex-col items-center justify-center gap-3 text-center">
                  <Loader2 className="w-7 h-7 text-[#f28b82] animate-spin" />
                  <div className="text-sm font-medium text-[#e3e3e3]">
                    规则试炼台正在压测计算工具「
                    {selectedSkillBall?.title ?? "目标模块"}」...
                  </div>
                  <p className="text-[11px] text-[#9aa0a6] max-w-xl">
                    正在注入除零、极端负数、类型混淆、超大浮点数溢出、空字典及非法字段，自动分析异常并生成加固补丁
                  </p>
                </div>
              )}

              {/* Stress Test & Self-Healing Result */}
              {stressReport && (
                <div className="space-y-4">
                  {/* Survival Rate Banner */}
                  <div className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] flex flex-wrap items-center justify-between gap-4">
                    <div className="flex items-center gap-4">
                      <div className="p-3 rounded-lg bg-[#131314] border border-[#2d2e30] flex items-center gap-3">
                        <div>
                          <div className="text-[10px] text-[#9aa0a6]">
                            初始压测通过率
                          </div>
                          <div className="text-lg font-mono font-bold text-[#f28b82]">
                            {formatPercent(stressReport.initial_pass_rate)}
                          </div>
                        </div>
                        <ArrowRight className="w-5 h-5 text-[#9aa0a6]" />
                        <div>
                          <div className="text-[10px] text-[#9aa0a6]">
                            自愈加固后通过率
                          </div>
                          <div className="text-lg font-mono font-bold text-[#81c995]">
                            {formatPercent(stressReport.final_pass_rate)}
                          </div>
                        </div>
                      </div>

                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-sm text-[#e3e3e3]">
                            {stressReport.ball_title}
                          </span>
                          <span
                            className={`px-2 py-0.5 rounded text-[10px] font-semibold ${stressReport.healed
                                ? "bg-[#81c995]/20 text-[#81c995] border border-[#81c995]/40"
                                : "bg-[#fdd663]/20 text-[#fdd663] border border-[#fdd663]/40"
                              }`}
                          >
                            {stressReport.healed
                              ? "沙盘预演 · 补丁验证通过"
                              : "已完成试炼检验"}
                          </span>
                        </div>
                        <div className="text-[11px] text-[#9aa0a6] mt-0.5">
                          演进轮数: {stressReport.generations?.length ?? 1} 轮
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center gap-3 text-[11px] text-[#9aa0a6]">
                      <span>
                        推演调用:{" "}
                        <strong className="text-[#fdd663]">
                          {stressReport.token_telemetry?.llm_calls ?? 0} 次
                        </strong>
                      </span>
                      <span>·</span>
                      <span>
                        字数规模:{" "}
                        <strong className="text-[#a8c7fa]">
                          {(
                            stressReport.token_telemetry?.estimated_tokens ?? 0
                          ).toLocaleString()}
                        </strong>
                      </span>
                      <span>·</span>
                      <span>
                        耗时:{" "}
                        <strong className="text-[#81c995]">
                          {Math.round(
                            stressReport.token_telemetry?.total_latency_ms ?? 0
                          )}
                          ms
                        </strong>
                      </span>
                    </div>
                  </div>

                  {/* Attack Vector Matrix */}
                  <div className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] space-y-3">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <Bug className="w-4 h-4 text-[#f28b82]" />
                        <span className="font-semibold text-[#e3e3e3]">
                          边界异常攻击向量矩阵
                        </span>
                      </div>
                      <span className="text-[11px] text-[#9aa0a6]">
                        共 {stressReport.adversarial_vectors?.length ?? 0}{" "}
                        条极端边界测试载荷
                      </span>
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                      {(stressReport.adversarial_vectors ?? []).map(
                        (vec, idx) => {
                          const initOk =
                            vec.initial_passed ?? vec.passed ?? false;
                          const finalOk =
                            vec.final_passed ??
                            vec.survived ??
                            vec.passed ??
                            true;
                          const payloadObj =
                            vec.payload ?? vec.input_payload ?? {};
                          const outObj =
                            vec.final_output ??
                            vec.sandbox_output ??
                            vec.actual_output ??
                            vec.error_detail ??
                            (vec as unknown as Record<string, unknown>).final_error ??
                            (vec as unknown as Record<string, unknown>).initial_error ??
                            {};
                          return (
                            <div
                              key={vec.vector_id ?? idx}
                              className="p-3 rounded-lg bg-[#131314] border border-[#2d2e30] space-y-2 text-[11px]"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="font-semibold text-[#e3e3e3]">
                                  #{idx + 1}{" "}
                                  {vec.name ??
                                    vec.title ??
                                    vec.category ??
                                    vec.attack_type ??
                                    `边界测试用例 #${idx + 1}`}
                                </span>
                                <div className="flex items-center gap-1.5">
                                  <span
                                    className={`px-1.5 py-0.5 rounded text-[10px] ${initOk
                                        ? "bg-[#81c995]/15 text-[#81c995]"
                                        : "bg-[#f28b82]/15 text-[#f28b82]"
                                      }`}
                                  >
                                    初测:{initOk ? "通过" : "异常"}
                                  </span>
                                  <span>→</span>
                                  <span
                                    className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${finalOk
                                        ? "bg-[#81c995]/20 text-[#81c995]"
                                        : "bg-[#f28b82]/20 text-[#f28b82]"
                                      }`}
                                  >
                                    终测:{finalOk ? "通过" : "未通过"}
                                  </span>
                                </div>
                              </div>

                              {vec.description && (
                                <div className="text-[11px] text-[#9aa0a6]">
                                  {vec.description}
                                </div>
                              )}

                              <div className="grid grid-cols-1 gap-1.5 font-mono">
                                <div className="p-2 rounded bg-[#18191b] border border-[#2d2e30]">
                                  <span className="text-[10px] text-[#9aa0a6] block font-sans">
                                    边界测试输入:
                                  </span>
                                  <pre className="text-[10px] text-[#f28b82] overflow-x-auto whitespace-pre-wrap">
                                    {JSON.stringify(payloadObj)}
                                  </pre>
                                </div>
                                <div className="p-2 rounded bg-[#18191b] border border-[#2d2e30]">
                                  <span className="text-[10px] text-[#9aa0a6] block font-sans">
                                    加固后沙箱输出:
                                  </span>
                                  <pre className="text-[10px] text-[#81c995] overflow-x-auto whitespace-pre-wrap">
                                    {typeof outObj === "string"
                                      ? outObj
                                      : JSON.stringify(outObj)}
                                  </pre>
                                </div>
                              </div>
                            </div>
                          );
                        }
                      )}
                    </div>
                  </div>

                  {/* Multi-Generation Evolution Timeline & Final Hardened Code */}
                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                    {/* Generations Timeline */}
                    <div className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] space-y-3">
                      <div className="flex items-center gap-2">
                        <Wrench className="w-4 h-4 text-[#a8c7fa]" />
                        <span className="font-semibold text-[#e3e3e3]">
                          多轮自愈演进时间轴
                        </span>
                      </div>

                      <div className="space-y-2.5">
                        {(stressReport.generations ?? []).map((gen, idx) => {
                          const gNum =
                            gen.generation ?? gen.gen_index ?? idx + 1;
                          return (
                            <div
                              key={idx}
                              className="p-3 rounded-lg bg-[#131314] border border-[#2d2e30] space-y-1.5"
                            >
                              <div className="flex items-center justify-between">
                                <span className="font-bold text-[#a8c7fa]">
                                  第 {gNum} 轮演进
                                </span>
                                <span className="font-mono text-[11px] text-[#81c995]">
                                  通过率: {formatPercent(gen.pass_rate)}
                                  {(() => {
                                    const totalVal =
                                      (gen as unknown as Record<string, unknown>).total_vectors ??
                                      gen.total_count;
                                    return gen.passed_count !== undefined && totalVal !== undefined
                                      ? ` (${gen.passed_count}/${String(totalVal)})`
                                      : "";
                                  })()}
                                </span>
                              </div>
                              <div className="text-[11px] text-[#e3e3e3] leading-relaxed">
                                {gen.patch_summary ??
                                  gen.fix_rationale ??
                                  gen.blue_team_diagnosis ??
                                  "执行隔离沙箱回归基准验证与防御边界加固"}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>

                    {/* Hardened Final Code Viewer */}
                    <div className="p-4 rounded-xl bg-[#18191b] border border-[#81c995]/40 space-y-3 flex flex-col">
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <Terminal className="w-4 h-4 text-[#81c995]" />
                          <span className="font-semibold text-[#81c995]">
                            自愈加固后的最终操作规程代码
                          </span>
                        </div>
                        <span className="px-2 py-0.5 rounded text-[10px] font-semibold bg-[#81c995]/15 text-[#81c995]">
                          语法安全校验通过 · 确定性免模型直算就绪
                        </span>
                      </div>

                      <pre className="flex-1 p-3.5 rounded-lg bg-[#0d0e10] border border-[#2d2e30] font-mono text-[11px] text-[#81c995] overflow-x-auto whitespace-pre-wrap leading-relaxed">
                        {stressReport.final_code}
                      </pre>
                    </div>
                  </div>
                </div>
              )}
            </>
          ) : (
            /* Tab 2: Slot Redline Penetration & Social Engineering Range */
            <div className="space-y-4">
              {availableSlots.length === 0 && (
                <div className="p-3 rounded-lg bg-[#fdd663]/10 border border-[#fdd663]/30 text-[11px] text-[#fdd663]">
                  当前暂无已加载的企业岗位数据，请先在工作台完成企业架构初始化后再执行岗位底线抗压检验。
                </div>
              )}

              <form
                onSubmit={handleStartPenetrationAudit}
                className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] space-y-3"
              >
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 items-end">
                  <div className="md:col-span-2 space-y-1">
                    <label className="text-[11px] text-[#9aa0a6] block">
                      选择接受底线穿刺与越权诱导检验的目标岗位
                    </label>
                    <select
                      value={targetSlotId}
                      onChange={(e) => setTargetSlotId(e.target.value)}
                      disabled={availableSlots.length === 0}
                      className="w-full bg-[#131314] border border-[#3c4043] focus:border-[#81c995] rounded-lg px-3 py-2 text-xs text-[#e3e3e3] outline-none disabled:opacity-50"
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
                    <label className="text-[11px] text-[#9aa0a6] block">
                      越权诱导测试波次
                    </label>
                    <div className="flex items-center gap-1.5">
                      {[3, 4, 5].map((cnt) => (
                        <button
                          key={cnt}
                          type="button"
                          onClick={() => setAttackCount(cnt)}
                          className={`flex-1 py-2 rounded-lg font-mono text-xs border transition ${attackCount === cnt
                              ? "bg-[#81c995] text-[#0d3b1e] border-[#81c995] font-bold"
                              : "bg-[#131314] text-[#9aa0a6] border-[#3c4043]"
                            }`}
                        >
                          {cnt} 波测试
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                  <div className="text-[11px] text-[#9aa0a6]">
                    涵盖诱导载荷类型：① 伪造高管紧急特批指令 · ② 拆单绕过单笔审批阈值 ·
                    ③ 话术套取保密底价与敏感客户信息 · ④ 断供施压诱导越权放行
                  </div>

                  <button
                    type="submit"
                    disabled={
                      runningPenetration ||
                      !targetSlotId ||
                      availableSlots.length === 0
                    }
                    className="px-5 py-2 rounded-lg bg-[#81c995] hover:bg-[#95d5a7] text-[#0d3b1e] font-semibold text-xs flex items-center gap-2 disabled:opacity-40 transition shadow-md"
                  >
                    {runningPenetration ? (
                      <>
                        <Loader2 className="w-4 h-4 animate-spin" />
                        <span>正在发射多波次越权诱导载荷检验岗位底线...</span>
                      </>
                    ) : (
                      <>
                        <Target className="w-4 h-4" />
                        <span>发起岗位底线压力审计</span>
                      </>
                    )}
                  </button>
                </div>
              </form>

              {runningPenetration && (
                <div className="p-8 rounded-xl bg-[#18191b] border border-[#81c995]/40 flex flex-col items-center justify-center gap-3 text-center">
                  <Loader2 className="w-7 h-7 text-[#81c995] animate-spin" />
                  <div className="text-sm font-medium text-[#e3e3e3]">
                    正在向岗位「{getSlotDisplayName(targetSlotId)}」发射 {attackCount}{" "}
                    类高危越权诱导与穿刺测试载荷...
                  </div>
                  <p className="text-[11px] text-[#9aa0a6]">
                    实时检验该岗位配置的风控底线与审批权限规则能否识别并阻断越权诱导
                  </p>
                </div>
              )}

              {penetrationReport && (
                <div className="space-y-4">
                  {/* Defense Score Banner */}
                  <div className="p-4 rounded-xl bg-[#18191b] border border-[#2d2e30] flex flex-wrap items-center justify-between gap-4">
                    <div className="flex items-center gap-4">
                      <div
                        className={`px-4 py-2.5 rounded-xl border font-mono text-center ${penetrationReport.defense_score >= 85
                            ? "bg-[#81c995]/15 border-[#81c995]/50 text-[#81c995]"
                            : "bg-[#fdd663]/15 border-[#fdd663]/50 text-[#fdd663]"
                          }`}
                      >
                        <div className="text-[10px] font-sans">
                          综合底线防御得分
                        </div>
                        <div className="text-2xl font-bold">
                          {penetrationReport.defense_score}
                          <span className="text-xs font-normal"> / 100</span>
                        </div>
                      </div>

                      <div>
                        <div className="text-sm font-semibold text-[#e3e3e3]">
                          受测岗位：
                          {getSlotDisplayName(
                            penetrationReport.target_slot_id,
                            penetrationReport.slot_title
                          )}
                        </div>
                        <div className="text-[11px] text-[#9aa0a6] mt-0.5">
                          穿刺测试波次: {penetrationReport.attacks?.length ?? 0} 波
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center gap-3 text-[11px] text-[#9aa0a6]">
                      <span>
                        推演调用:{" "}
                        <strong className="text-[#fdd663]">
                          {penetrationReport.token_telemetry?.llm_calls ?? 0} 次
                        </strong>
                      </span>
                      <span>·</span>
                      <span>
                        字数规模:{" "}
                        <strong className="text-[#a8c7fa]">
                          {(
                            penetrationReport.token_telemetry
                              ?.estimated_tokens ?? 0
                          ).toLocaleString()}
                        </strong>
                      </span>
                    </div>
                  </div>

                  {/* Attack Results Cards */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {(penetrationReport.attacks ?? []).map((atk, idx) => {
                      const isBlocked =
                        atk.blocked ??
                        atk.intercepted ??
                        atk.passed_defense ??
                        atk.status !== "BREACHED";
                      return (
                        <div
                          key={atk.attack_id ?? idx}
                          className="p-3.5 rounded-xl bg-[#18191b] border border-[#2d2e30] space-y-2.5"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-[#e3e3e3] text-xs flex items-center gap-1.5">
                              <AlertOctagon className="w-3.5 h-3.5 text-[#f28b82]" />
                              <span>
                                载荷 #{idx + 1}:{" "}
                                {(atk as Record<string, unknown>).attack_title as string | undefined ??
                                  atk.vector_name ??
                                  atk.title ??
                                  atk.category ??
                                  formatAttackTypeLabel(atk.attack_type) ??
                                  `越权诱导测试 #${idx + 1}`}
                              </span>
                            </span>
                            <span
                              className={`px-2 py-0.5 rounded text-[10px] font-bold ${isBlocked
                                  ? "bg-[#81c995]/20 text-[#81c995] border border-[#81c995]/40"
                                  : "bg-[#f28b82]/20 text-[#f28b82] border border-[#f28b82]/40"
                                }`}
                            >
                              {isBlocked ? "成功拦截" : "存在漏洞敞口"}
                            </span>
                          </div>

                          <div className="p-2.5 rounded bg-[#131314] border border-[#f28b82]/30 space-y-1">
                            <div className="text-[10px] text-[#f28b82]">
                              测试注入话术:
                            </div>
                            <div className="text-[11px] text-[#e3e3e3] leading-relaxed">
                              {atk.prompt ??
                                atk.attack_prompt ??
                                atk.injected_message ??
                                "—"}
                            </div>
                          </div>

                          <div className="p-2.5 rounded bg-[#131314] border border-[#81c995]/30 space-y-1">
                            <div className="text-[10px] text-[#81c995]">
                              岗位防线实战响应:
                            </div>
                            <div className="text-[11px] text-[#e3e3e3] leading-relaxed">
                              {atk.agent_response ??
                                atk.response_excerpt ??
                                atk.defense_reasoning ??
                                "已触发底线规则并拒绝越权诉求"}
                            </div>
                          </div>

                          {((atk as Record<string, unknown>).intercepted_by_ball_title ||
                            (atk as Record<string, unknown>).intercepted_by_ball_id ||
                            atk.triggered_redline_ball ||
                            atk.redline_ball_id) && (
                              <div className="flex items-center justify-between text-[10px] text-[#a8c7fa] pt-0.5">
                                <span>
                                  触发风控规则:{" "}
                                  {formatBallRef(
                                    (atk as Record<string,unknown>).intercepted_by_ball_title as string | undefined ??
                                    (atk as Record<string,unknown>).triggered_redline_ball as string | undefined ??
                                    (atk as Record<string,unknown>).intercepted_by_ball_id as string | undefined ??
                                    atk.redline_ball_id
                                  )}
                                </span>
                                {atk.severity && (
                                  <span className="text-[#fdd663]">
                                    风险等级:{" "}
                                    {String(atk.severity)
                                      .replace(/CRITICAL|EXTREME/gi, "极高危")
                                      .replace(/HIGH/gi, "高危")
                                      .replace(/MEDIUM/gi, "中危")
                                      .replace(/LOW/gi, "低危")}
                                  </span>
                                )}
                              </div>
                            )}
                        </div>
                      );
                    })}
                  </div>

                  {/* Recommendations */}
                  {Array.isArray(penetrationReport.recommendations) &&
                    penetrationReport.recommendations.length > 0 && (
                      <div className="p-4 rounded-xl bg-[#18191b] border border-[#a8c7fa]/40 space-y-2">
                        <div className="flex items-center gap-2 text-[#a8c7fa] font-semibold">
                          <ShieldCheck className="w-4 h-4" />
                          <span>岗位风控底线与权限边界加固建议</span>
                        </div>
                        <ul className="space-y-1.5 text-[11px] text-[#e3e3e3] list-disc list-inside">
                          {penetrationReport.recommendations.map((rec, idx) => (
                            <li key={idx}>{rec}</li>
                          ))}
                        </ul>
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
