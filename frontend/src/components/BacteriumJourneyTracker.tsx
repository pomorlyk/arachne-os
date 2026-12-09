import React, { useEffect, useMemo, useState } from "react";
import {
  ChevronDown,
  ChevronUp,
  Pause,
  Play,
  Route,
  Sparkles,
} from "lucide-react";
import {
  CustodyOverviewPayload,
  ProkaryoteStatusPayload,
  UnifiedOverviewPayload,
} from "../types";

export type BacteriumStationId =
  | "DORMANT"
  | "SENSING"
  | "METABOLIZING"
  | "MITOSIS_WAIT"
  | "SUSPENDED"
  | "COMPLETED";

export interface BacteriumStationMeta {
  id: BacteriumStationId;
  shortLabel: string;
  title: string;
  locationBadge: string;
  summary: string;
  nextHint: string;
  accentHex: string;
}

export const BACTERIUM_STATIONS: readonly BacteriumStationMeta[] = [
  {
    id: "DORMANT",
    shortLabel: "休眠待命",
    title: "休眠巢穴（0 功耗）",
    locationBadge: "PassiveECM 脱水态",
    summary: "小细菌正在休眠池安静待命，不烧模型算力、不占线程资源。",
    nextHint: "一旦收到业务对话、工单或外部回调，立即进入「细胞膜嗅探」。",
    accentHex: "#9aa0a6",
  },
  {
    id: "SENSING",
    shortLabel: "细胞膜嗅探",
    title: "细胞膜入口（只读探路）",
    locationBadge: "Membrane + 探路菌毛",
    summary: "先只看不改：检查发言人权能、拦截成本底价红线、按 64KB 白名单读取库存与统计。",
    nextHint: "身份与权限核清后，马上载入「质粒代谢工坊」精确算账。",
    accentHex: "#a8c7fa",
  },
  {
    id: "METABOLIZING",
    shortLabel: "质粒算账",
    title: "质粒代谢工坊（洁净室计算）",
    locationBadge: "cleanroom-enzyme-mcp",
    summary: "把规则装进隔离质粒（运费/发票/库存锁库/返利），逐行对平才会放行。",
    nextHint: "若遇到跨岗位盲核送入「分裂盲审」，触发高压线则送「人工黑盒」，全部自足直接落盘。",
    accentHex: "#81c995",
  },
  {
    id: "MITOSIS_WAIT",
    shortLabel: "分裂盲审",
    title: "菌落信息素板（异源互证）",
    locationBadge: "colony-board-mcp",
    summary: "分裂派给另一岗位独立细胞盲查，双方不透底牌，专防单边漏行或自己审自己。",
    nextHint: "独立证据与 WORM 血缘凑齐后，ReadOnlyEventPump 出队唤醒并转下一步。",
    accentHex: "#c58af9",
  },
  {
    id: "SUSPENDED",
    shortLabel: "黑盒拍板",
    title: "人工黑盒工作台（企微 / 审批 / 数电）",
    locationBadge: "blackbox-human-mcp",
    summary: "原细胞已脱水挂起，只把最小必要字段发给组长/财务/法务或外部系统等待拍板回执。",
    nextHint: "真人签收或外部签名回调一到，立刻穿透格式核验进入「黑匣落盘入账」。",
    accentHex: "#fdd663",
  },
  {
    id: "COMPLETED",
    shortLabel: "黑匣落盘",
    title: "WORM 黑匣子与芽孢沉淀",
    locationBadge: "worm-provenance-mcp",
    summary: "业务账单写进防篡改链式账本（增量 WAL 秒级落盘），成熟经验固化成岗位新质粒。",
    nextHint: "本轮任务闭环，小细菌即将脱水回到「休眠巢穴」，下一单直接降维复用！",
    accentHex: "#34d399",
  },
] as const;

export interface BacteriumJourneySnapshot {
  currentIndex: number;
  nextIndex: number;
  currentStation: BacteriumStationMeta;
  nextStation: BacteriumStationMeta;
  visitedIndices: number[];
  whereNowText: string;
  whereNextText: string;
  alertMode: boolean;
  alertReason: string;
  isDemoMode: boolean;
  metricsChip: {
    plasmidsTotal: number;
    pendingCount: number;
    atpFree: string;
    auditAlerts: number;
  };
}

export function deriveBacteriumJourney(params: {
  overview: UnifiedOverviewPayload | null;
  prokaryoteStatus: ProkaryoteStatusPayload | null;
  custody: CustodyOverviewPayload | null;
  busyAction?: string | null;
  demoStep?: number | null;
  stageView?: string;
}): BacteriumJourneySnapshot {
  const {
    overview,
    prokaryoteStatus,
    custody,
    busyAction = null,
    demoStep = null,
    stageView = "stream",
  } = params;

  const pendingCardsCount =
    overview?.pending_approval_cards?.length ?? overview?.pending_cards?.length ?? 0;
  const pendingCustodyCount = custody?.pending_subordinate_requests?.length ?? 0;
  const pendingBoardCount = (overview?.board_resolutions ?? []).filter(
    (r) => r.status === "PENDING_BOSS"
  ).length;
  const totalPendingHumans = pendingCardsCount + pendingCustodyCount + pendingBoardCount;

  const openTuples = Object.values(prokaryoteStatus?.tuples ?? {}).filter(
    (t) => t.state === "OPEN" || t.state === "PENDING" || t.state === "MITOSIS_WAIT"
  ).length;
  const pendingWakeups = prokaryoteStatus?.pending_wakeups?.length ?? 0;
  const auditTotal = Object.values(prokaryoteStatus?.audit_counters ?? {}).reduce(
    (sum, v) => sum + Number(v || 0),
    0
  );
  const ledgerFrozen = Boolean(prokaryoteStatus?.ledger?.frozen);
  const alertNode = (overview?.topology_nodes ?? []).some(
    (n) => n.status === "ALERT" || n.status === "ROLLING_BACK"
  );
  const alertMode = demoStep === null && (ledgerFrozen || alertNode);
  const alertReason = ledgerFrozen
    ? "E13 账本已锁定（等待独立仲裁解冻）"
    : alertNode
      ? "检测到高压红线或局部回滚保护"
      : "";

  const plasmidsTotal =
    prokaryoteStatus?.plasmid_counts?.total ??
    Math.max(
      10,
      (overview?.all_balls ?? overview?.accessible_balls ?? []).filter(
        (b) => b.ball_type === "SKILL" && b.status === "ACTIVE"
      ).length
    );

  const metricsChip = {
    plasmidsTotal,
    pendingCount: totalPendingHumans + openTuples + pendingWakeups,
    atpFree: prokaryoteStatus?.ledger?.free ?? "100",
    auditAlerts: auditTotal,
  };

  if (typeof demoStep === "number" && Number.isFinite(demoStep)) {
    const idx = ((Math.trunc(demoStep) % 6) + 6) % 6;
    const nextIdx = (idx + 1) % 6;
    const cur = BACTERIUM_STATIONS[idx];
    const nxt = BACTERIUM_STATIONS[nextIdx];
    const visited: number[] = [];
    for (let i = 0; i <= idx; i += 1) visited.push(i);
    return {
      currentIndex: idx,
      nextIndex: nextIdx,
      currentStation: cur,
      nextStation: nxt,
      visitedIndices: visited,
      whereNowText: `【演练第 ${idx + 1}/6 站】正在「${cur.title}」— ${cur.summary}`,
      whereNextText: `下一站去「${nxt.shortLabel}」：${cur.nextHint}`,
      alertMode: false,
      alertReason: "",
      isDemoMode: true,
      metricsChip,
    };
  }

  let idx = 0;
  let nextIdx = 1;
  let customNow = "";
  let customNext = "";

  const hasTickets = (overview?.tickets?.length ?? overview?.my_tickets?.length ?? 0) > 0;
  const hasChat = (overview?.chat_history?.length ?? 0) > 0;
  const latestTicket = (overview?.tickets ?? overview?.my_tickets ?? []).at(-1);

  if (busyAction === "chat" || busyAction === "simulation-step" || busyAction === "simulation-run") {
    idx = 1;
    nextIdx = 2;
    customNow = "小细菌刚被新消息唤醒，正在细胞膜前核对权限、过滤红线并裁剪只读数据。";
    customNext = "安全检查一过，马上进入「质粒算账」加载业务计算酶。";
  } else if (busyAction === "card" || busyAction === "decide" || busyAction === "decide_ball") {
    idx = 2;
    nextIdx = 5;
    customNow = "小细菌正在「质粒代谢工坊」里核对提交金额、票号或权能边界…";
    customNext = "校对无误后直接推进「黑匣落盘」，把结果写进 WORM 链式账本。";
  } else if (openTuples > 0 || pendingWakeups > 0) {
    idx = 3;
    nextIdx = 4;
    customNow = `小细菌在菌落板上发布了 ${openTuples + pendingWakeups} 项异源信息素任务，等独立岗位盲审。`;
    customNext = "独立同事细胞交回证据后，事件泵唤醒它走向「黑盒拍板」或直接「黑匣落盘」。";
  } else if (totalPendingHumans > 0) {
    idx = 4;
    nextIdx = 5;
    customNow = `AI 已推进到「人工黑盒」关卡，当前有 ${totalPendingHumans} 项审批/开票/决议等你拍板；小细菌正零功耗等回执。`;
    customNext = "你在右侧或工作台点击批准/提交后，它立刻醒来校验入账「黑匣落盘」。";
  } else if (latestTicket && latestTicket.status === "COMPLETED") {
    idx = 5;
    nextIdx = 0;
    customNow = `上一笔「${latestTicket.summary || latestTicket.ticket_id}」已完结并封印进 WORM 黑匣。`;
    customNext = "即将脱水回到「休眠巢穴」省电待命，下一笔同类业务会零分裂瞬间复用！";
  } else if (stageView === "canvas") {
    idx = 1;
    nextIdx = 2;
    customNow = "当前正在「探索与织网」视图嗅探企业组织拓扑、岗位权能与只读盲点。";
    customNext = "探索到成熟规律后，送入「质粒算账」与洁净室沉淀为岗位技能。";
  } else if (hasTickets || hasChat) {
    idx = 2;
    nextIdx = 4;
    customNow = "正在结合历史工单上下文运行质粒算子，随时准备应对新的业务指令。";
    customNext = "遇常规单直接「黑匣落盘」，遇超限/破价立刻转交「黑盒拍板」。";
  } else {
    idx = 0;
    nextIdx = 1;
    customNow = BACTERIUM_STATIONS[0].summary;
    customNext = BACTERIUM_STATIONS[0].nextHint;
  }

  const visited: number[] = [];
  for (let i = 0; i <= idx; i += 1) visited.push(i);

  return {
    currentIndex: idx,
    nextIndex: nextIdx,
    currentStation: BACTERIUM_STATIONS[idx],
    nextStation: BACTERIUM_STATIONS[nextIdx],
    visitedIndices: visited,
    whereNowText: alertMode ? `${alertReason}：${customNow}` : customNow,
    whereNextText: alertMode
      ? "安全机制已锁止后续自动放行，请先查看「风险拦截至账」或等待负责人裁决解冻。"
      : customNext,
    alertMode,
    alertReason,
    isDemoMode: false,
    metricsChip,
  };
}

interface BacteriumCharacterProps {
  accentHex: string;
  alertMode: boolean;
}

const BacteriumCharacter: React.FC<BacteriumCharacterProps> = ({
  accentHex,
  alertMode,
}) => {
  const bodyColor = alertMode ? "#f28b82" : accentHex;
  return (
    <svg
      role="img"
      viewBox="0 0 64 40"
      className="w-11 h-7 bacterium-bob select-none shrink-0"
    >
      <title>原核小细菌实时状态图示</title>
      {/* Waving flagellum tail */}
      <path
        d="M18 22 C13 15, 8 28, 3 20"
        fill="none"
        stroke={bodyColor}
        strokeWidth="2.4"
        strokeLinecap="round"
        className="bacterium-tail"
      />
      {/* Tiny top pili antennae */}
      <line x1="30" y1="9" x2="27" y2="3" stroke={bodyColor} strokeWidth="1.8" strokeLinecap="round" />
      <line x1="40" y1="9" x2="43" y2="3" stroke={bodyColor} strokeWidth="1.8" strokeLinecap="round" />
      <circle cx="27" cy="3" r="1.6" fill="#fdd663" />
      <circle cx="43" cy="3" r="1.6" fill="#fdd663" />
      {/* Bacterium outer capsule membrane */}
      <rect
        x="17"
        y="9"
        width="38"
        height="24"
        rx="12"
        fill="#131314"
        stroke={bodyColor}
        strokeWidth="2.5"
      />
      {/* Plasmid circular DNA inside cell */}
      <circle
        cx="27"
        cy="21"
        r="4.5"
        fill="none"
        stroke="#81c995"
        strokeWidth="1.8"
        strokeDasharray="3 2"
      />
      {/* Friendly eyes looking right toward the next station */}
      <circle cx="40" cy="19" r="3" fill="#e3e3e3" />
      <circle cx="49" cy="19" r="3" fill="#e3e3e3" />
      <circle cx="41" cy="19" r="1.3" fill="#131314" />
      <circle cx="50" cy="19" r="1.3" fill="#131314" />
      {/* Tiny smile / alert mouth */}
      {alertMode ? (
        <path d="M41 26 L48 26" stroke="#f28b82" strokeWidth="1.8" strokeLinecap="round" />
      ) : (
        <path d="M41 25 Q44.5 28 48 25" fill="none" stroke={bodyColor} strokeWidth="1.8" strokeLinecap="round" />
      )}
    </svg>
  );
};

interface Props {
  overview: UnifiedOverviewPayload | null;
  prokaryoteStatus: ProkaryoteStatusPayload | null;
  custody: CustodyOverviewPayload | null;
  busyAction?: string | null;
  stageView?: string;
}

export const BacteriumJourneyTracker: React.FC<Props> = ({
  overview,
  prokaryoteStatus,
  custody,
  busyAction = null,
  stageView = "stream",
}) => {
  const [expanded, setExpanded] = useState<boolean>(true);
  const [paused, setPaused] = useState<boolean>(false);
  const [demoStep, setDemoStep] = useState<number | null>(null);

  useEffect(() => {
    if (demoStep === null || paused) return undefined;
    const timer = setInterval(() => {
      setDemoStep((prev) => (prev === null ? null : (prev + 1) % 6));
    }, 2200);
    return () => clearInterval(timer);
  }, [demoStep, paused]);

  const journey = useMemo(
    () =>
      deriveBacteriumJourney({
        overview,
        prokaryoteStatus,
        custody,
        busyAction,
        demoStep,
        stageView,
      }),
    [overview, prokaryoteStatus, custody, busyAction, demoStep, stageView]
  );

  const toggleDemo = () => {
    setDemoStep((prev) => (prev === null ? 0 : null));
  };

  return (
    <section
      aria-label="原核小细菌行踪追踪器"
      data-paused={paused ? "true" : "false"}
      className="px-4 py-2 bg-[#1a1b1d] border-b border-[#2d2e30] text-xs shrink-0"
    >
      {/* Top status bar: Always visible */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5 min-w-0 flex-1">
          <BacteriumCharacter
            accentHex={journey.currentStation.accentHex}
            alertMode={journey.alertMode}
          />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-medium text-[#e3e3e3]">
                小细菌现在在：{journey.currentStation.title}
              </span>
              <span
                className="px-1.5 py-0.5 rounded border text-[10px] font-mono"
                style={{
                  borderColor: `${journey.currentStation.accentHex}55`,
                  color: journey.alertMode ? "#f28b82" : journey.currentStation.accentHex,
                  backgroundColor: `${journey.currentStation.accentHex}14`,
                }}
              >
                {journey.currentStation.locationBadge}
              </span>
              <span className="text-[#9aa0a6] hidden sm:inline" aria-hidden="true">
                → 下一步：{journey.nextStation.shortLabel}
              </span>
            </div>
            <p
              aria-live="polite"
              className="text-[11px] text-[#c4c7c5] truncate"
            >
              {journey.whereNowText}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
          <span className="hidden lg:inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#131314] border border-[#2d2e30] text-[10px] text-[#9aa0a6]">
            <Sparkles className="w-3 h-3 text-[#81c995]" aria-hidden="true" />
            <span>
              {journey.metricsChip.plasmidsTotal} 枚质粒 · 7 MCP · 能量{" "}
              {journey.metricsChip.atpFree}
            </span>
          </span>

          <button
            type="button"
            onClick={toggleDemo}
            className={`min-h-[28px] px-2.5 py-1 rounded border text-[11px] flex items-center gap-1 transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#a8c7fa] ${
              journey.isDemoMode
                ? "bg-[#a8c7fa] text-[#062e6f] border-[#a8c7fa] font-medium"
                : "bg-[#282a2c] hover:bg-[#35373a] border-[#3c4043] text-[#e3e3e3]"
            }`}
          >
            <Route className="w-3 h-3" aria-hidden="true" />
            <span>{journey.isDemoMode ? "回到实况" : "带小菌跑一圈"}</span>
          </button>

          <button
            type="button"
            onClick={() => setPaused((v) => !v)}
            className="min-h-[28px] px-2 py-1 rounded bg-[#282a2c] hover:bg-[#35373a] border border-[#3c4043] text-[#c4c7c5] text-[11px] flex items-center gap-1 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#a8c7fa]"
          >
            {paused ? (
              <Play className="w-3 h-3 text-[#81c995]" aria-hidden="true" />
            ) : (
              <Pause className="w-3 h-3 text-[#fdd663]" aria-hidden="true" />
            )}
            <span>{paused ? "继续动画" : "暂停动画"}</span>
          </button>

          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
            className="min-h-[28px] px-2 py-1 rounded bg-[#131314] hover:bg-[#282a2c] border border-[#2d2e30] text-[#9aa0a6] hover:text-[#e3e3e3] text-[11px] flex items-center gap-1 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#a8c7fa]"
          >
            <span>{expanded ? "收起" : "展开"}</span>
            {expanded ? (
              <ChevronUp className="w-3 h-3" aria-hidden="true" />
            ) : (
              <ChevronDown className="w-3 h-3" aria-hidden="true" />
            )}
          </button>
        </div>
      </div>

      {/* Expandable 6-stage visual track showing history -> current -> next destination */}
      {expanded && (
        <div className="mt-2 pt-2 border-t border-[#2d2e30] space-y-2">
          {/* Pure compositor-transform horizontal track */}
          <div
            className="hidden md:block relative h-3 rounded-full bg-[#131314] border border-[#2d2e30] overflow-hidden"
            aria-hidden="true"
          >
            <div
              className="h-full bg-[#81c995]/30 bacterium-glide origin-left"
              style={{
                transform: `scaleX(${(journey.currentIndex + 1) / BACTERIUM_STATIONS.length})`,
              }}
            />
            <div
              className="absolute inset-y-0 left-0 w-1/6 flex items-center justify-center bacterium-glide"
              style={{
                transform: `translateX(${journey.currentIndex * 100}%)`,
              }}
            >
              <span
                className="w-2.5 h-2.5 rounded-full shadow"
                style={{
                  backgroundColor: journey.alertMode
                    ? "#f28b82"
                    : journey.currentStation.accentHex,
                }}
              />
            </div>
          </div>

          <div className="grid grid-cols-3 md:grid-cols-6 gap-1.5">
            {BACTERIUM_STATIONS.map((station, idx) => {
              const isCurrent = idx === journey.currentIndex;
              const isNext = idx === journey.nextIndex && !journey.alertMode;
              const isVisited = idx < journey.currentIndex;

              return (
                <button
                  key={station.id}
                  type="button"
                  onClick={() => setDemoStep(idx)}
                  className={`relative text-left px-2 py-1.5 rounded-md border transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#a8c7fa] ${
                    isCurrent
                      ? "bg-[#282a2c] border-[#81c995] text-[#e3e3e3]"
                      : isNext
                        ? "bg-[#131314] border-dashed border-[#a8c7fa]/70 text-[#e3e3e3]"
                        : isVisited
                          ? "bg-[#131314] border-[#81c995]/30 text-[#c4c7c5]"
                          : "bg-[#131314] border-[#2d2e30] text-[#9aa0a6] hover:border-[#3c4043]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1 text-[10px]">
                    <span className="font-mono">
                      0{idx + 1} · {station.shortLabel}
                    </span>
                    {isCurrent && (
                      <span className="px-1 rounded bg-[#81c995]/20 text-[#81c995]">
                        在这
                      </span>
                    )}
                    {isNext && (
                      <span className="px-1 rounded bg-[#a8c7fa]/20 text-[#a8c7fa] bacterium-next-pulse">
                        下一站
                      </span>
                    )}
                    {isVisited && (
                      <span className="text-[#81c995]" aria-hidden="true">
                        ✓
                      </span>
                    )}
                  </div>
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] px-1">
            <span className="text-[#a8c7fa]">
              <b className="font-medium">下一步往哪走：</b>
              {journey.whereNextText}
            </span>
            <span className="text-[10px] text-[#9aa0a6]">
              点击任意站点可预览 AI 在该站做什么
            </span>
          </div>
        </div>
      )}
    </section>
  );
};
