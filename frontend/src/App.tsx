import React, { Suspense, useCallback, useEffect, useRef, useState } from "react";
import {
  ChevronDown,
  Cpu,
  Layers,
  LogOut,
  MessageSquare,
  Network,
  Orbit,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  UserCheck,
  X,
} from "lucide-react";
import {
  conveneBoard,
  decideBallRequest,
  decideBoardTransition,
  executeVaultRollback,
  fetchAuthAccounts,
  fetchCurrentAccount,
  AuthenticationError,
  onAuthenticationRequired,
  fetchProkaryoteStatus,
  fetchWorkspaceState,
  stepSimulation,
  runFullDaySimulation,
  resetDaySimulation,
  getStoredAuthToken,
  getStoredTokenPool,
  loginAccount,
  logoutAccount,
  probeAccountWithToken,
  removeAccountTokenFromPool,
  saveAccountTokenToPool,
  sendChatMessage,
  setStoredAuthToken,
  submitHumanToolCard,
  triggerSwarmDrill,
} from "./api";
import {
  connectAuthenticatedEvents,
  createRefreshScheduler,
} from "./sessionTransport";
import { BallCustodyPanel } from "./components/BallCustodyPanel";
import { ClusterOperationsBar } from "./components/ClusterOperationsBar";
import { LoginGateView } from "./components/LoginGateView";
import { WeComSimulatorPane } from "./components/WeComSimulatorPane";

const DaySimulationTimeline = React.lazy(() =>
  import("./components/DaySimulationTimeline").then((m) => ({
    default: m.DaySimulationTimeline,
  }))
);
const AIEngineQuickConnectModal = React.lazy(() =>
  import("./components/AIEngineQuickConnectModal").then((m) => ({
    default: m.AIEngineQuickConnectModal,
  }))
);
const CapabilityCenterView = React.lazy(() =>
  import("./components/CapabilityCenterView").then((m) => ({
    default: m.CapabilityCenterView,
  }))
);
const ExecutiveControlDeck = React.lazy(() =>
  import("./components/ExecutiveControlDeck").then((m) => ({
    default: m.ExecutiveControlDeck,
  }))
);
const SpiderTopologyFlow = React.lazy(() =>
  import("./components/SpiderTopologyFlow").then((m) => ({
    default: m.SpiderTopologyFlow,
  }))
);
const BacteriumJourneyTracker = React.lazy(() =>
  import("./components/BacteriumJourneyTracker").then((m) => ({
    default: m.BacteriumJourneyTracker,
  }))
);
const UniverseOSStage = React.lazy(() =>
  import("./universe/UniverseOSStage").then((m) => ({
    default: m.UniverseOSStage,
  }))
);
import type {
  UniverseSeedKind,
  UniverseTheme,
  UniverseWorldState,
} from "./universe/types";
import {
  AccountDirectoryEntry,
  DaySimulationStatus,
  CustodyBallItem,
  CustodyOverviewPayload,
  FacadeBotType,
  LLMTelemetrySnapshot,
  ProkaryoteStatusPayload,
  UnifiedOverviewPayload,
} from "./types";

type MainStageView = "stream" | "capabilities" | "canvas" | "governance";
type OsSurface = "universe" | "enterprise";

export const App: React.FC = () => {
  const [account, setAccount] = useState<AccountDirectoryEntry | null>(null);
  const [osSurface, setOsSurface] = useState<OsSurface>("universe");
  const [universeTheme, setUniverseTheme] = useState<UniverseTheme>("void-black");
  const [universeSeed, setUniverseSeed] = useState<UniverseSeedKind>("void");
  const universeWorldCacheRef = useRef<{
    userId: string;
    world: UniverseWorldState;
  } | null>(null);
  const [sessionChecking, setSessionChecking] = useState(!!getStoredAuthToken());
  const [sessionError, setSessionError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const identityGeneration = useRef(0);
  const stateInFlight = useRef<Promise<void> | null>(null);
  const [activeBot, setActiveBot] = useState<FacadeBotType>("COPILOT");
  const [stageView, setStageView] = useState<MainStageView>("stream");
  const [pendingQuickPrompt, setPendingQuickPrompt] = useState<{
    text: string;
    bot: FacadeBotType;
    nonce: number;
  } | null>(null);
  const [overview, setOverview] = useState<UnifiedOverviewPayload | null>(null);
  const [custody, setCustody] = useState<CustodyOverviewPayload | null>(null);
  const [simStatus, setSimStatus] = useState<DaySimulationStatus | null>(null);
  const [telemetry, setTelemetry] = useState<LLMTelemetrySnapshot | null>(null);
  const [prokaryoteStatus, setProkaryoteStatus] =
    useState<ProkaryoteStatusPayload | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [toast, setToast] = useState<{ text: string; kind: "ok" | "err" } | null>(
    null
  );
  const [wsConnected, setWsConnected] = useState<boolean>(false);
  const [showSimTimeline, setShowSimTimeline] = useState<boolean>(false);
  const [aiConfigOpen, setAiConfigOpen] = useState<boolean>(false);

  // Multi-account token pool & lightweight switch modal state
  const [directoryAccounts, setDirectoryAccounts] = useState<
    AccountDirectoryEntry[]
  >([]);
  const [switcherOpen, setSwitcherOpen] = useState<boolean>(false);
  const [lightLoginTarget, setLightLoginTarget] =
    useState<AccountDirectoryEntry | null>(null);
  const [lightLoginPassword, setLightLoginPassword] = useState<string>("");
  const [lightLoginBusy, setLightLoginBusy] = useState<boolean>(false);
  const [lightLoginError, setLightLoginError] = useState<string | null>(null);

  const showToast = useCallback((text: string, kind: "ok" | "err" = "ok") => {
    setToast({ text, kind });
    setTimeout(() => {
      setToast((prev) => (prev?.text === text ? null : prev));
    }, 4000);
  }, []);

  const clearIdentity = useCallback(() => {
    identityGeneration.current += 1;
    stateInFlight.current = null;
    universeWorldCacheRef.current = null;
    setStoredAuthToken(null);
    setAccount(null);
    setOverview(null);
    setCustody(null);
    setTelemetry(null);
    setSimStatus(null);
    setProkaryoteStatus(null);
    setWsConnected(false);
    setBusyAction(null);
    setSessionChecking(false);
  }, []);

  const restoreSession = useCallback(async () => {
    const currentToken = getStoredAuthToken();
    if (!currentToken) {
      setSessionChecking(false);
      return;
    }
    const generation = identityGeneration.current;
    setSessionChecking(true);
    setSessionError(null);
    try {
      const verified = await fetchCurrentAccount();
      saveAccountTokenToPool(verified.user_id, currentToken);
      if (generation === identityGeneration.current) setAccount(verified);
    } catch (error) {
      if (error instanceof AuthenticationError) clearIdentity();
      else
        setSessionError(
          error instanceof Error
            ? error.message
            : "当前连接繁忙或暂时中断，请点击下方按钮重试连接。"
        );
    } finally {
      setSessionChecking(false);
    }
  }, [clearIdentity]);

  useEffect(
    () =>
      onAuthenticationRequired(() => {
        clearIdentity();
        setSessionError("登录会话已过期，请重新验证账号密码。");
      }),
    [clearIdentity]
  );
  useEffect(() => {
    void restoreSession();
  }, [restoreSession]);

  // Load account directory for quick switching
  useEffect(() => {
    if (!account) return;
    fetchAuthAccounts()
      .then((raw) => {
        const list = Array.isArray(raw)
          ? raw
          : Array.isArray(raw?.accounts)
            ? raw.accounts
            : [];
        setDirectoryAccounts(list);
      })
      .catch(() => undefined);
  }, [account]);

  const handleSwitchAccount = useCallback(
    async (nextAcc: AccountDirectoryEntry) => {
      setSwitcherOpen(false);
      if (account && nextAcc.user_id === account.user_id) return;
      if (nextAcc.is_disabled) {
        showToast(`账号「${nextAcc.name}」已停用，无法切换`, "err");
        return;
      }

      const pool = getStoredTokenPool();
      const cachedToken = pool[nextAcc.user_id];

      if (cachedToken) {
        try {
          const verified = await probeAccountWithToken(cachedToken);
          if (verified.is_disabled) {
            removeAccountTokenFromPool(nextAcc.user_id);
            showToast(`账号「${verified.name}」已停用，无法切换`, "err");
            return;
          }
          identityGeneration.current += 1;
          stateInFlight.current = null;
          universeWorldCacheRef.current = null;
          setStoredAuthToken(cachedToken);
          saveAccountTokenToPool(verified.user_id, cachedToken);
          setSessionError(null);
          setLoadError(null);
          setAccount(verified);
          showToast(
            `已切换至：${verified.name}（${verified.department} · ${verified.title}）`
          );
          return;
        } catch {
          removeAccountTokenFromPool(nextAcc.user_id);
        }
      }

      // 缺凭证或已过期：弹出轻登录窗口，不销毁当前已登录会话，也不重置 stageView
      setLightLoginTarget(nextAcc);
      setLightLoginPassword("");
      setLightLoginError(null);
    },
    [account, showToast]
  );

  const handleQuickUse = useCallback(
    (promptText: string, ballType: CustodyBallItem["ball_type"]) => {
      const bot: FacadeBotType =
        ballType === "AUTHORITY" || ballType === "REDLINE"
          ? "GOVERNANCE"
          : "COPILOT";
      setActiveBot(bot);
      setStageView("stream");
      setPendingQuickPrompt({ text: promptText, bot, nonce: Date.now() });
    },
    []
  );

  const loadState = useCallback(async () => {
    if (!account) return;
    if (stateInFlight.current) return stateInFlight.current;
    const generation = identityGeneration.current;
    const request = (async () => {
      try {
        const [data, cust, tele, simulation] =
          await fetchWorkspaceState(account);
        if (generation !== identityGeneration.current) return;
        if (
          data?.current_user?.user_id &&
          (data.current_user.user_id !== account.user_id ||
            data.current_user.slot_id !== account.slot_id ||
            data.current_user.role_view !== account.role_view)
        ) {
          const currentToken = getStoredAuthToken();
          if (currentToken) {
            saveAccountTokenToPool(data.current_user.user_id, currentToken);
          }
          setAccount((prev) =>
            prev
              ? {
                  ...prev,
                  ...data.current_user,
                  department: data.current_user.department ?? prev.department,
                }
              : prev
          );
        }
        setOverview(data);
        setCustody(cust);
        setTelemetry(tele);
        setSimStatus(simulation);
        setLoadError(null);
        void fetchProkaryoteStatus().then((pk) => {
          if (generation === identityGeneration.current && pk) {
            setProkaryoteStatus(pk);
          }
        });
        void fetchAuthAccounts()
          .then((raw) => {
            if (generation !== identityGeneration.current) return;
            const list = Array.isArray(raw)
              ? raw
              : Array.isArray(raw?.accounts)
                ? raw.accounts
                : [];
            if (list.length > 0) setDirectoryAccounts(list);
          })
          .catch(() => undefined);
      } catch (error) {
        if (generation !== identityGeneration.current) return;
        if (error instanceof AuthenticationError) clearIdentity();
        else
          setLoadError(
            error instanceof Error
              ? error.message
              : "工作台数据同步超时，请点击重试连接。"
          );
      } finally {
        if (generation === identityGeneration.current) setLoading(false);
      }
    })();
    stateInFlight.current = request;
    try {
      await request;
    } finally {
      if (stateInFlight.current === request) stateInFlight.current = null;
    }
  }, [account, clearIdentity]);

  useEffect(() => {
    if (!account) return;
    setLoading(true);
    void loadState();
    if (account.role_view === "boss") {
      setActiveBot("BOARD_INSIDER");
    } else if (account.is_custodian_leader) {
      setActiveBot("GOVERNANCE");
    } else {
      setActiveBot("COPILOT");
    }
    setStageView((prev) =>
      prev === "governance" &&
      account.role_view !== "manager" &&
      account.role_view !== "boss"
        ? "stream"
        : prev
    );
  }, [account, loadState]);

  useEffect(() => {
    if (!account) return;
    const refresh = createRefreshScheduler(loadState);
    const disconnect = connectAuthenticatedEvents(
      setWsConnected,
      refresh.schedule
    );
    return () => {
      refresh.dispose();
      disconnect();
    };
  }, [account, loadState]);

  const handleLoginSuccess = (
    token: string,
    loggedAcc: AccountDirectoryEntry
  ) => {
    identityGeneration.current += 1;
    stateInFlight.current = null;
    universeWorldCacheRef.current = null;
    if (token) {
      saveAccountTokenToPool(loggedAcc.user_id, token);
    }
    setSessionError(null);
    setLoadError(null);
    setLightLoginTarget(null);
    setAccount(loggedAcc);
    // 保持当前 stageView（非管理角色在 useEffect 中自动从 governance 退回 stream）
    showToast(
      `欢迎进入工作台，${loggedAcc.name}（${loggedAcc.department} · ${loggedAcc.title}）`
    );
  };

  const handleLogout = () => {
    if (account) {
      removeAccountTokenFromPool(account.user_id);
    }
    const pendingLogout = logoutAccount();
    clearIdentity();
    void pendingLogout.catch(() => undefined);
  };

  const handleWorldChange = useCallback(
    (nextWorld: UniverseWorldState) => {
      if (!account) return;
      universeWorldCacheRef.current = {
        userId: account.user_id,
        world: nextWorld,
      };
    },
    [account]
  );

  if (sessionChecking || (sessionError && getStoredAuthToken() && !account)) {
    return (
      <div
        className="min-h-screen flex flex-col items-center justify-center gap-4 bg-[#131314] text-[#e3e3e3] p-6"
        role="status"
      >
        <p className="text-sm">
          {sessionChecking ? "正在验证登录身份并连接工作台…" : sessionError}
        </p>
        {!sessionChecking && (
          <div className="flex items-center gap-3 text-xs">
            <button
              onClick={() => void restoreSession()}
              className="px-4 py-2 rounded bg-[#a8c7fa] text-[#062e6f] font-medium"
            >
              重试连接工作台
            </button>
            <button
              onClick={handleLogout}
              className="px-4 py-2 rounded bg-[#282a2c] border border-[#3c4043] text-[#e3e3e3]"
            >
              返回登录页
            </button>
          </div>
        )}
      </div>
    );
  }

  if (!account) {
    return (
      <LoginGateView
        onLoginSuccess={handleLoginSuccess}
        notice={sessionError}
      />
    );
  }

  const isExecutive =
    account.role_view === "manager" || account.role_view === "boss";
  const canViewCanvas = true;
  const tokenPool = getStoredTokenPool();
  const shouldShowSimTimeline =
    showSimTimeline ||
    Boolean(
      simStatus &&
        (simStatus.current_index > 0 ||
          simStatus.status === "RUNNING" ||
          simStatus.status === "PENDING_REVIEW" ||
          simStatus.status === "FAILED")
    );

  const pendingActionCount =
    (overview?.pending_approval_cards?.length ??
      overview?.pending_cards?.length ??
      0) +
    (custody?.pending_subordinate_requests?.length ?? 0) +
    (account.role_view === "boss"
      ? (overview?.board_resolutions ?? []).filter(
          (r) => r.status === "PENDING_BOSS"
        ).length
      : 0);

  const performSimulation = async (action: "step" | "run" | "reset") => {
    const generation = identityGeneration.current;
    setBusyAction(`simulation-${action}`);
    try {
      const result = await (action === "step"
        ? stepSimulation()
        : action === "run"
          ? runFullDaySimulation()
          : resetDaySimulation());
      if (generation === identityGeneration.current) setSimStatus(result);
    } catch (error) {
      showToast(
        error instanceof Error ? error.message : "演练请求失败",
        "err"
      );
    } finally {
      setBusyAction(null);
    }
  };

  if (osSurface === "universe") {
    return (
      <Suspense
        fallback={
          <div className="h-screen w-screen bg-[#07080d] text-slate-200 flex items-center justify-center text-xs tracking-wide">
            正在唤醒 3D 细菌宇宙 OS…
          </div>
        }
      >
        <UniverseOSStage
          key={`${account.user_id}:${account.slot_id ?? ""}`}
          account={account}
          overview={overview}
          custody={custody}
          prokaryoteStatus={prokaryoteStatus}
          busyAction={busyAction}
          theme={universeTheme}
          onChangeTheme={setUniverseTheme}
          seed={universeSeed}
          onChangeSeed={setUniverseSeed}
          initialCachedWorld={
            universeWorldCacheRef.current?.userId === account.user_id
              ? universeWorldCacheRef.current.world
              : null
          }
          onWorldChange={handleWorldChange}
          onSwitchToEnterprise={(targetStage) => {
            if (targetStage) {
              setStageView(targetStage);
            }
            setOsSurface("enterprise");
          }}
          onSendAgentCommand={async (content) => {
            setBusyAction("chat");
            try {
              const result = await sendChatMessage({
                sender_id: account.user_id,
                role_view: account.role_view,
                facade_bot: activeBot,
                content,
                raw_wechat_forward: [],
              });
              await loadState();
              return result;
            } finally {
              setBusyAction(null);
            }
          }}
          onDecideCard={async (cardId, output) => {
            setBusyAction("card");
            try {
              const res = await submitHumanToolCard({
                actor_user_id: account.user_id,
                card_id: cardId,
                submitted_output: output,
              });
              await loadState();
              return res;
            } finally {
              setBusyAction(null);
            }
          }}
          onDecideBallRequest={async (reqId, approve) => {
            setBusyAction("decide_ball");
            try {
              await decideBallRequest(reqId, {
                actor_user_id: account.user_id,
                approve,
              });
              await loadState();
              showToast(
                approve ? "已批准权限申请并开通" : "已驳回权限申请"
              );
            } finally {
              setBusyAction(null);
            }
          }}
          onRefreshLiveState={loadState}
          onToast={showToast}
        />
      </Suspense>
    );
  }

  return (
    <div className="h-screen bg-[#131314] text-[#e3e3e3] flex flex-col overflow-hidden">
      {/* Top App Bar: Single-Row Human-Friendly Navigation */}
      <header className="app-header min-h-12 px-4 py-2 bg-[#1e1f20] border-b border-[#2d2e30] flex items-center justify-between gap-4 shrink-0">
        <div className="flex items-center gap-3 min-w-0">
          <div className="flex items-center gap-2 shrink-0">
            <SlidersHorizontal className="w-4 h-4 text-[#a8c7fa]" />
            <span className="text-sm font-medium tracking-tight">
              企业工作台
            </span>
          </div>
          <button
            type="button"
            onClick={() => setOsSurface("universe")}
            className="px-2.5 py-1 rounded-md bg-[#a8c7fa]/15 hover:bg-[#a8c7fa]/25 border border-[#a8c7fa]/45 text-[#a8c7fa] flex items-center gap-1.5 text-[11px] font-medium transition shrink-0"
            title="进入极简 3D 细菌宇宙 Agent OS"
          >
            <Orbit className="w-3.5 h-3.5" />
            <span>进入 3D 细菌宇宙</span>
          </button>
          <span className="text-xs text-[#9aa0a6] hidden xl:inline truncate">
            / {account.department} · {account.name}（{account.title}）
          </span>
        </div>

        {/* Center Stage Switcher */}
        <div className="flex items-center gap-1 bg-[#131314] p-0.5 rounded-lg border border-[#2d2e30] shrink-0">
          <button
            onClick={() => setStageView("stream")}
            className={`px-3 py-1 rounded-md text-xs transition flex items-center gap-1.5 ${
              stageView === "stream"
                ? "bg-[#282a2c] text-[#a8c7fa] font-medium border border-[#3c4043]"
                : "text-[#9aa0a6] hover:text-[#e3e3e3]"
            }`}
          >
            <MessageSquare className="w-3.5 h-3.5" />
            <span>工作对话</span>
            {pendingActionCount > 0 && (
              <span className="px-1.5 py-0.2 rounded-full bg-[#fdd663] text-[#131314] font-mono text-[10px] font-bold">
                {pendingActionCount}
              </span>
            )}
          </button>

          <button
            onClick={() => setStageView("capabilities")}
            className={`px-3 py-1 rounded-md text-xs transition flex items-center gap-1.5 ${
              stageView === "capabilities"
                ? "bg-[#282a2c] text-[#81c995] font-medium border border-[#3c4043]"
                : "text-[#9aa0a6] hover:text-[#e3e3e3]"
            }`}
          >
            <Layers className="w-3.5 h-3.5" />
            <span>能力中心</span>
          </button>

          {canViewCanvas && (
            <button
              onClick={() => setStageView("canvas")}
              className={`px-3 py-1 rounded-md text-xs transition flex items-center gap-1.5 ${
                stageView === "canvas"
                  ? "bg-[#282a2c] text-[#a8c7fa] font-medium border border-[#3c4043]"
                  : "text-[#9aa0a6] hover:text-[#e3e3e3]"
              }`}
            >
              <Network className="w-3.5 h-3.5" />
              <span>探索与织网</span>
            </button>
          )}

          {isExecutive && (
            <button
              onClick={() => setStageView("governance")}
              className={`px-3 py-1 rounded-md text-xs transition flex items-center gap-1.5 ${
                stageView === "governance"
                  ? "bg-[#282a2c] text-[#a8c7fa] font-medium border border-[#3c4043]"
                  : "text-[#9aa0a6] hover:text-[#e3e3e3]"
              }`}
            >
              <ShieldCheck className="w-3.5 h-3.5" />
              <span>经营后台</span>
            </button>
          )}
        </div>

        {/* Right: AI Quick Connect + More Tools + Refresh + Quick Switch Account + Logout */}
        <div className="flex items-center gap-2 text-xs shrink-0">
          {isExecutive && (
            <button
              type="button"
              onClick={() => setAiConfigOpen(true)}
              className="px-2.5 py-1 rounded-md bg-[#282a2c] hover:bg-[#35373a] border border-[#3c4043] text-[#e3e3e3] flex items-center gap-1.5 text-[11px] transition"
              title="无需重启，一键切换内置引擎、DeepSeek、OpenAI、阿里云百炼或本地 Ollama"
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  telemetry?.mode === "LIVE_CLOUD_HYBRID"
                    ? "bg-[#81c995]"
                    : "bg-[#a8c7fa]"
                }`}
              />
              <Cpu className="w-3 h-3 text-[#a8c7fa]" />
              <span>
                {telemetry?.mode === "LIVE_CLOUD_HYBRID"
                  ? "云端 AI 已连接"
                  : "AI 引擎 · 开箱即用"}
              </span>
            </button>
          )}
          {isExecutive && (
            <ClusterOperationsBar
              account={account}
              overview={overview}
              custody={custody}
              telemetry={telemetry}
              showSimTimeline={shouldShowSimTimeline}
              onToggleSimTimeline={() => setShowSimTimeline((v) => !v)}
              onOpenAiConfig={() => setAiConfigOpen(true)}
              onRefresh={loadState}
              onSwitchAccount={(nextAcc) => void handleSwitchAccount(nextAcc)}
              onToast={showToast}
            />
          )}
          <button
            onClick={() => void loadState()}
            className="p-1.5 rounded hover:bg-[#282a2c] text-[#9aa0a6] hover:text-[#e3e3e3]"
            title={wsConnected ? "实时通道在线 · 点击刷新" : "点击刷新工作台"}
          >
            <RefreshCw
              className={`w-3.5 h-3.5 ${wsConnected ? "" : "text-[#fdd663]"}`}
            />
          </button>

          <div className="relative">
            <button
              type="button"
              onClick={() => setSwitcherOpen((v) => !v)}
              className="px-2.5 py-1 rounded-md bg-[#282a2c] hover:bg-[#35373a] border border-[#3c4043] text-[#e3e3e3] flex items-center gap-1 text-[11px]"
            >
              <UserCheck className="w-3 h-3 text-[#a8c7fa]" />
              <span>切换账号</span>
              <ChevronDown className="w-3 h-3 text-[#9aa0a6]" />
            </button>

            {switcherOpen && (
              <>
                <div
                  className="fixed inset-0 z-40"
                  onClick={() => setSwitcherOpen(false)}
                />
                <div className="absolute right-0 mt-1.5 w-64 rounded-lg bg-[#1e1f20] border border-[#3c4043] shadow-2xl py-1.5 z-50 text-xs">
                  <div className="px-3 py-1 text-[10px] font-medium text-[#9aa0a6]">
                    快速切换岗位账号（已认证会话免密秒切）
                  </div>
                  <div className="max-h-60 overflow-y-auto">
                    {directoryAccounts.map((acc) => {
                      const isCurrent = acc.user_id === account.user_id;
                      const isDisabled = Boolean(acc.is_disabled);
                      const isCached = Boolean(tokenPool[acc.user_id]);
                      return (
                        <button
                          key={acc.user_id}
                          type="button"
                          disabled={isDisabled}
                          onClick={() => void handleSwitchAccount(acc)}
                          className={`w-full px-3 py-1.5 text-left hover:bg-[#282a2c] flex items-center justify-between gap-2 disabled:opacity-45 disabled:cursor-not-allowed ${
                            isCurrent
                              ? "text-[#81c995] font-medium"
                              : isDisabled
                                ? "text-[#9aa0a6] line-through"
                                : "text-[#e3e3e3]"
                          }`}
                        >
                          <div className="truncate">
                            <div>
                              {acc.name} · {acc.title}
                            </div>
                            <div className="text-[10px] text-[#9aa0a6]">
                              {acc.department}
                            </div>
                          </div>
                          <span
                            className={`text-[10px] px-1.5 py-0.2 rounded shrink-0 ${
                              isDisabled
                                ? "bg-[#f28b82]/15 text-[#f28b82]"
                                : isCurrent
                                  ? "bg-[#81c995]/20 text-[#81c995]"
                                  : isCached
                                    ? "bg-[#a8c7fa]/20 text-[#a8c7fa]"
                                    : "bg-[#282a2c] text-[#9aa0a6]"
                            }`}
                          >
                            {isDisabled
                              ? "已停用"
                              : isCurrent
                                ? "当前在线"
                                : isCached
                                  ? "已认证"
                                  : "验证登录"}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                  <div className="mt-1 pt-1 border-t border-[#2d2e30] px-2">
                    <button
                      type="button"
                      onClick={handleLogout}
                      className="w-full px-2 py-1.5 rounded hover:bg-[#282a2c] text-left text-[#f28b82] flex items-center gap-1.5 text-[11px]"
                    >
                      <LogOut className="w-3.5 h-3.5" />
                      <span>退出当前账号返回登录页</span>
                    </button>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      </header>

      {toast && (
        <div
          className={`px-4 py-1 border-b text-xs flex items-center justify-between shrink-0 ${
            toast.kind === "ok"
              ? "bg-[#1e1f20] border-[#3c4043] text-[#a8c7fa]"
              : "bg-[#282a2c] border-[#f28b82]/40 text-[#f28b82]"
          }`}
        >
          <span>{toast.text}</span>
          <button onClick={() => setToast(null)} className="text-[#9aa0a6]">
            ✕
          </button>
        </div>
      )}

      {/* Full-Day 12-Tick Simulation Timeline: Progressive disclosure (hidden while idle unless toggled) */}
      {shouldShowSimTimeline && (
        <Suspense fallback={<div className="px-4 py-2 text-xs text-[#9aa0a6]">正在加载演练时间轴…</div>}>
          <DaySimulationTimeline
            simStatus={simStatus}
            telemetry={telemetry}
            busyAction={busyAction}
            canControl={isExecutive}
            onStep={() => performSimulation("step")}
            onRunFullDay={() => performSimulation("run")}
            onResetDay={() => performSimulation("reset")}
          />
        </Suspense>
      )}

      {/* Live Prokaryote Bacterium Journey Visualizer */}
      {overview && (
        <Suspense fallback={null}>
          <BacteriumJourneyTracker
            overview={overview}
            prokaryoteStatus={prokaryoteStatus}
            custody={custody}
            busyAction={busyAction}
            stageView={stageView}
          />
        </Suspense>
      )}

      {/* Main Body: Left Personal Capability Rail + Right Main Stage */}
      <div className="business-layout flex-1 flex min-h-0 overflow-hidden">
        <aside className="business-sidebar w-72 border-r border-[#2d2e30] bg-[#1e1f20] p-3 overflow-y-auto shrink-0 space-y-4">
          {/* Personal Workstation Card */}
          <div className="p-3 rounded-lg bg-[#131314] border border-[#2d2e30] space-y-1.5 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-medium text-[#e3e3e3]">{account.name}</span>
              <span
                className={`px-1.5 py-0.2 rounded text-[10px] ${
                  account.is_custodian_leader
                    ? "bg-[#fdd663]/15 text-[#fdd663] border border-[#fdd663]/40"
                    : "bg-[#282a2c] text-[#a8c7fa]"
                }`}
              >
                {account.is_custodian_leader ? "部门负责人" : "岗位成员"}
              </span>
            </div>
            <div className="text-[11px] text-[#9aa0a6]">
              {account.department} · {account.title}
            </div>
            {overview && (
              <div className="pt-1.5 border-t border-[#2d2e30] flex items-center justify-between text-[11px]">
                <span className="text-[#9aa0a6] truncate">
                  {account.department}
                </span>
                <span className="text-[#81c995] font-mono shrink-0">
                  省时 {overview.current_user.employee_view.saved_hours}h · +
                  {overview.current_user.employee_view.innovation_bonus}分
                </span>
              </div>
            )}
          </div>

          {/* Left Rail Capability List */}
          <BallCustodyPanel
            custody={custody}
            userName={account.name}
            onRefresh={loadState}
            onToast={showToast}
            onQuickUse={handleQuickUse}
          />
        </aside>

        <main className="flex-1 min-w-0 overflow-hidden bg-[#131314]">
          {loadError && (
            <div
              role="alert"
              className="p-3 text-xs text-[#f28b82] bg-[#1e1f20] border-b border-[#3c4043] flex flex-wrap items-center justify-between gap-3"
            >
              <span>{loadError}</span>
              <button
                onClick={() => void loadState()}
                className="px-2.5 py-1 rounded bg-[#282a2c] border border-[#3c4043] text-[#e3e3e3] hover:bg-[#35373a]"
              >
                立即重连同步
              </button>
            </div>
          )}
          {loading || !overview ? (
            <div className="h-full flex items-center justify-center text-[#9aa0a6] text-xs">
              {loadError
                ? "工作台正在等待重新同步，请点击上方「立即重连同步」或切换账号。"
                : `正在加载 ${account.name} 的工作台…`}
            </div>
          ) : stageView === "stream" ? (
            <WeComSimulatorPane
              key={`${account.user_id}:${account.slot_id ?? ""}`}
              overview={overview}
              custody={custody}
              activeBot={activeBot}
              onSelectBot={setActiveBot}
              externalPrompt={pendingQuickPrompt}
              onSendChat={async (content, rawWechat, overrideBot, effect) => {
                setBusyAction("chat");
                try {
                  const result = await sendChatMessage({
                    sender_id: account.user_id,
                    role_view: account.role_view,
                    facade_bot: overrideBot ?? activeBot,
                    content,
                    raw_wechat_forward: rawWechat ?? [],
                    ...effect,
                  });
                  await loadState();
                  return result;
                } finally {
                  setBusyAction(null);
                }
              }}
              onSubmitCard={async (cardId, output) => {
                setBusyAction("card");
                try {
                  const res = await submitHumanToolCard({
                    actor_user_id: account.user_id,
                    card_id: cardId,
                    submitted_output: output,
                  });
                  await loadState();
                  return res;
                } finally {
                  setBusyAction(null);
                }
              }}
              onDecideResolution={async (resolutionId, approve) => {
                setBusyAction("decide");
                try {
                  await decideBoardTransition({
                    resolution_id: resolutionId,
                    approve,
                  });
                  await loadState();
                } finally {
                  setBusyAction(null);
                }
              }}
              onDecideBallRequest={async (reqId, approve) => {
                setBusyAction("decide_ball");
                try {
                  await decideBallRequest(reqId, {
                    actor_user_id: account.user_id,
                    approve,
                  });
                  await loadState();
                  showToast(
                    approve ? "已批准权限申请并开通" : "已驳回权限申请"
                  );
                } finally {
                  setBusyAction(null);
                }
              }}
            />
          ) : stageView === "capabilities" ? (
            <Suspense fallback={<div className="p-4 text-xs text-[#9aa0a6]">正在加载能力中心…</div>}>
              <CapabilityCenterView
                key={`${account.user_id}:${account.slot_id ?? ""}`}
                account={account}
                onQuickUse={handleQuickUse}
                onRefreshAll={loadState}
                onToast={showToast}
              />
            </Suspense>
          ) : stageView === "canvas" ? (
            <div className="h-full p-2.5">
              <Suspense fallback={<div className="p-4 text-xs text-[#9aa0a6]">正在加载拓扑画布…</div>}>
                <SpiderTopologyFlow
                  key={`${account.user_id}:${account.slot_id ?? ""}`}
                  nodesData={overview.topology_nodes ?? []}
                  canControlDrills={isExecutive}
                  roleView={account.role_view}
                  busyAction={busyAction}
                  onRefreshAll={loadState}
                  onQuickUse={handleQuickUse}
                  onToast={showToast}
                  onDrill={async (mode) => {
                    setBusyAction(mode);
                    try {
                      await triggerSwarmDrill({ mode });
                      await loadState();
                    } finally {
                      setBusyAction(null);
                    }
                  }}
                />
              </Suspense>
            </div>
          ) : (
            <div className="h-full p-3">
              <Suspense fallback={<div className="p-4 text-xs text-[#9aa0a6]">正在加载管理控制台…</div>}>
                <ExecutiveControlDeck
                  key={`${account.user_id}:${account.slot_id ?? ""}`}
                  overview={overview}
                  custody={custody}
                  directoryAccounts={directoryAccounts}
                  actorUserId={account.user_id}
                  busyAction={busyAction}
                  onRefreshAll={loadState}
                  onToast={showToast}
                  onConveneBoard={async (agenda, targetSlotId, forceVeto) => {
                    setBusyAction("convene");
                    try {
                      await conveneBoard({
                        agenda,
                        target_slot_id: targetSlotId,
                        force_security_veto: forceVeto,
                      });
                      await loadState();
                    } finally {
                      setBusyAction(null);
                    }
                  }}
                  onDecideResolution={async (resolutionId, approve) => {
                    setBusyAction("decide");
                    try {
                      await decideBoardTransition({
                        resolution_id: resolutionId,
                        approve,
                      });
                      await loadState();
                    } finally {
                      setBusyAction(null);
                    }
                  }}
                  onRollbackVault={async (scope, subtreeRootId, reason) => {
                    setBusyAction("rollback");
                    try {
                      await executeVaultRollback({
                        scope,
                        subtree_root_id: subtreeRootId,
                        reason: reason ?? "管理员执行部门状态恢复",
                      });
                      await loadState();
                    } finally {
                      setBusyAction(null);
                    }
                  }}
                />
              </Suspense>
            </div>
          )}
        </main>
      </div>

      {/* Lightweight Login Modal for Uncached Account Switch */}
      {lightLoginTarget && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4">
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!lightLoginPassword.trim() || lightLoginBusy) return;
              setLightLoginBusy(true);
              setLightLoginError(null);
              try {
                const res = await loginAccount(
                  lightLoginTarget.username || lightLoginTarget.user_id,
                  lightLoginPassword.trim()
                );
                handleLoginSuccess(res.token, res.account);
              } catch (err) {
                setLightLoginError(
                  err instanceof Error
                    ? err.message
                    : "密码验证未通过，请重试。"
                );
              } finally {
                setLightLoginBusy(false);
              }
            }}
            className="w-full max-w-sm rounded-xl bg-[#1e1f20] border border-[#3c4043] shadow-2xl p-4 space-y-3 text-xs"
          >
            <div className="flex items-center justify-between">
              <span className="font-medium text-sm text-[#e3e3e3]">
                验证密码切换账号
              </span>
              <button
                type="button"
                onClick={() => setLightLoginTarget(null)}
                className="text-[#9aa0a6] hover:text-[#e3e3e3]"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="text-[#9aa0a6]">
              即将切换至：
              <span className="text-[#e3e3e3] font-medium">
                {lightLoginTarget.name}（{lightLoginTarget.department} ·{" "}
                {lightLoginTarget.title}）
              </span>
            </div>
            <input
              type="password"
              required
              autoFocus
              value={lightLoginPassword}
              onChange={(e) => setLightLoginPassword(e.target.value)}
              placeholder="输入该账号登录密码..."
              className="w-full bg-[#131314] border border-[#3c4043] focus:border-[#a8c7fa] outline-none rounded-md px-3 py-2 text-xs text-[#e3e3e3]"
            />
            {lightLoginError && (
              <div className="text-[#f28b82] text-[11px]">
                {lightLoginError}
              </div>
            )}
            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setLightLoginTarget(null)}
                className="px-3 py-1.5 rounded bg-[#282a2c] text-[#e3e3e3]"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={lightLoginBusy || !lightLoginPassword.trim()}
                className="px-4 py-1.5 rounded bg-[#a8c7fa] hover:bg-[#b8d2fc] text-[#062e6f] font-medium disabled:opacity-40"
              >
                {lightLoginBusy ? "验证中…" : "确认切换"}
              </button>
            </div>
          </form>
        </div>
      )}

      {aiConfigOpen && (
        <Suspense fallback={null}>
          <AIEngineQuickConnectModal
            open={aiConfigOpen}
            onClose={() => setAiConfigOpen(false)}
            onConfigUpdated={loadState}
            onToast={showToast}
          />
        </Suspense>
      )}
    </div>
  );
};

export default App;
