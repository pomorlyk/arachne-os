import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowUp,
  ArrowUpRight,
  Check,
  FlaskConical,
  Layers,
  Moon,
  MoreHorizontal,
  Pause,
  Play,
  ShieldAlert,
  Sparkles,
  Sun,
  X,
} from "lucide-react";
import type {
  AccountDirectoryEntry,
  BlackBoxTaskCard,
  CustodyOverviewPayload,
  ProkaryoteStatusPayload,
  UnifiedOverviewPayload,
} from "../types";
import { MOOD_BADGE_MAP } from "./pixelSprites";
import {
  executeUniversePlasmid,
  fetchAllPlasmidsForUniverse,
  fetchMcpCatalogForUniverse,
  getDefaultPlasmidPreset,
  type McpServerCatalog,
  type UniversePlasmidExecutionResponse,
  type UniversePlasmidItem,
} from "./prokaryoteClient";
import type {
  BacteriumMood,
  PixelBacteriumEntity,
  PlanetKind,
  UniverseNode3D,
  UniverseSeedKind,
  UniverseTheme,
  UniverseWorldState,
} from "./types";
import {
  appendChildNodesAtPath,
  buildEnterpriseGalaxyFromLive,
  buildGeneralTemplateGalaxy,
  createVoidGenesisState,
  resolveUniverseLevel,
  spawnDiscoveryFromPrompt,
  triggerMitosisExploreStep,
} from "./universeBuilder";
import { UniverseCanvas3D } from "./UniverseCanvas3D";

export interface UniverseOSStageProps {
  account: AccountDirectoryEntry;
  overview: UnifiedOverviewPayload | null;
  custody: CustodyOverviewPayload | null;
  prokaryoteStatus: ProkaryoteStatusPayload | null;
  busyAction?: string | null;
  theme?: UniverseTheme;
  onChangeTheme?: (theme: UniverseTheme) => void;
  seed?: UniverseSeedKind;
  onChangeSeed?: (seed: UniverseSeedKind) => void;
  initialCachedWorld?: UniverseWorldState | null;
  onWorldChange?: (world: UniverseWorldState) => void;
  onSwitchToEnterprise: (
    targetStage?: "stream" | "capabilities" | "canvas" | "governance"
  ) => void;
  onSendAgentCommand?: (content: string) => Promise<unknown>;
  onDecideCard?: (
    cardId: string,
    output: Record<string, unknown>
  ) => Promise<{ status: number; data: Record<string, unknown> }>;
  onDecideBallRequest?: (requestId: string, approve: boolean) => Promise<void>;
  onRefreshLiveState?: () => Promise<void>;
  onToast?: (text: string, kind?: "ok" | "err") => void;
}

const SEED_OPTIONS: ReadonlyArray<{
  seed: UniverseSeedKind;
  label: string;
  desc: string;
}> = [
  { seed: "void", label: "从虚无开始", desc: "纯白/纯黑极简奇点与初号菌" },
  {
    seed: "enterprise",
    label: "挂载企业生态星系",
    desc: "映射实时岗位、质粒、MCP 与待审批",
  },
  {
    seed: "research",
    label: "科研探索星系",
    desc: "基因与药物发现 3 层通用星海",
  },
  {
    seed: "coding",
    label: "代码工程星系",
    desc: "分布式软件工程 3 层通用星海",
  },
];

const PLANET_KIND_META: Record<
  PlanetKind,
  { label: string; darkChip: string; lightChip: string }
> = {
  origin: {
    label: "奇点 ORIGIN",
    darkChip: "bg-white/15 text-white border-white/30",
    lightChip: "bg-slate-900 text-white border-slate-900",
  },
  galaxy: {
    label: "星云 GALAXY",
    darkChip: "bg-sky-500/20 text-sky-200 border-sky-400/40",
    lightChip: "bg-blue-50 text-blue-900 border-blue-300",
  },
  data: {
    label: "资料 DATA",
    darkChip: "bg-cyan-500/20 text-cyan-200 border-cyan-400/40",
    lightChip: "bg-sky-50 text-sky-900 border-sky-300",
  },
  skill: {
    label: "质粒 SKILL",
    darkChip: "bg-emerald-500/20 text-emerald-200 border-emerald-400/40",
    lightChip: "bg-emerald-50 text-emerald-900 border-emerald-300",
  },
  authority: {
    label: "审批 AUTHORITY",
    darkChip: "bg-amber-500/20 text-amber-200 border-amber-400/40",
    lightChip: "bg-amber-50 text-amber-900 border-amber-300",
  },
  redline: {
    label: "红线 REDLINE",
    darkChip: "bg-rose-500/20 text-rose-200 border-rose-400/40",
    lightChip: "bg-rose-50 text-rose-900 border-rose-300",
  },
  wormhole: {
    label: "虫洞 MCP",
    darkChip: "bg-purple-500/20 text-purple-200 border-purple-400/40",
    lightChip: "bg-purple-50 text-purple-900 border-purple-300",
  },
  memory: {
    label: "记忆 MEMORY",
    darkChip: "bg-teal-500/20 text-teal-200 border-teal-400/40",
    lightChip: "bg-teal-50 text-teal-900 border-teal-300",
  },
  slot: {
    label: "岗位 SLOT",
    darkChip: "bg-blue-500/20 text-blue-200 border-blue-400/40",
    lightChip: "bg-indigo-50 text-indigo-900 border-indigo-300",
  },
};

const MOOD_LABEL_MAP: Record<BacteriumMood, string> = {
  sleeping: "休眠蓄能",
  curious: "趋化探测",
  working: "质粒催化",
  splitting: "有丝分裂",
  alert: "红线警觉",
  happy: "达成点亮",
};

function mergeLiveEnterpriseWithUserDiscoveries(
  freshEnterprise: UniverseWorldState,
  prevWorld: UniverseWorldState
): UniverseWorldState {
  const customNodes = prevWorld.rootNodes.filter(
    (n) => n.id.startsWith("prompt-") || n.id.startsWith("auto-scout-")
  );
  const customIds = new Set(customNodes.map((n) => n.id));
  const customEdges = prevWorld.rootEdges.filter(
    (e) => customIds.has(e.from) || customIds.has(e.to)
  );
  const mergedRootNodes =
    customNodes.length > 0
      ? [...freshEnterprise.rootNodes, ...customNodes]
      : freshEnterprise.rootNodes;
  const mergedRootEdges =
    customEdges.length > 0
      ? [...freshEnterprise.rootEdges, ...customEdges]
      : freshEnterprise.rootEdges;

  // Keep user's current fractal depth path if still valid in merged tree
  let nextDepthPath = prevWorld.depthPath;
  if (nextDepthPath.length > 0) {
    const resolved = resolveUniverseLevel(
      { ...freshEnterprise, rootNodes: mergedRootNodes, rootEdges: mergedRootEdges },
      nextDepthPath
    );
    if (resolved.breadcrumbs.length !== nextDepthPath.length) {
      nextDepthPath = [];
    }
  }

  return {
    ...freshEnterprise,
    depthPath: nextDepthPath,
    rootNodes: mergedRootNodes,
    rootEdges: mergedRootEdges,
    discoveriesCount: Math.max(
      freshEnterprise.discoveriesCount,
      prevWorld.discoveriesCount
    ),
  };
}

function formatMetaValue(val: string | number | boolean): string {
  if (typeof val === "boolean") return val ? "是" : "否";
  return String(val);
}

export const UniverseOSStage: React.FC<UniverseOSStageProps> = ({
  account,
  overview,
  custody,
  prokaryoteStatus,
  busyAction = null,
  theme: controlledTheme,
  onChangeTheme,
  seed: controlledSeed,
  onChangeSeed,
  initialCachedWorld = null,
  onWorldChange,
  onSwitchToEnterprise,
  onSendAgentCommand,
  onDecideCard,
  onDecideBallRequest,
  onRefreshLiveState,
  onToast,
}) => {
  const [internalTheme, setInternalTheme] = useState<UniverseTheme>("void-black");
  const theme = controlledTheme ?? internalTheme;
  const setTheme = useCallback(
    (next: UniverseTheme) => {
      if (onChangeTheme) onChangeTheme(next);
      else setInternalTheme(next);
    },
    [onChangeTheme]
  );

  const [internalSeed, setInternalSeed] = useState<UniverseSeedKind>(
    initialCachedWorld?.seed ?? "void"
  );
  const activeSeed = controlledSeed ?? internalSeed;
  const setActiveSeed = useCallback(
    (next: UniverseSeedKind) => {
      if (onChangeSeed) onChangeSeed(next);
      else setInternalSeed(next);
    },
    [onChangeSeed]
  );

  const [plasmids, setPlasmids] = useState<UniversePlasmidItem[]>([]);
  const [mcpServers, setMcpServers] = useState<McpServerCatalog>({});

  const buildWorldForSeed = useCallback(
    (seedKind: UniverseSeedKind): UniverseWorldState => {
      if (seedKind === "enterprise") {
        return buildEnterpriseGalaxyFromLive({
          overview,
          prokaryoteStatus,
          plasmids,
          mcpServers,
          custody,
          isBoss: account.role_view === "boss",
        });
      }
      if (seedKind === "research" || seedKind === "coding") {
        return buildGeneralTemplateGalaxy(seedKind);
      }
      return createVoidGenesisState();
    },
    [account.role_view, custody, mcpServers, overview, plasmids, prokaryoteStatus]
  );

  const [world, setWorld] = useState<UniverseWorldState>(() => {
    if (
      initialCachedWorld &&
      (!controlledSeed || initialCachedWorld.seed === controlledSeed)
    ) {
      return initialCachedWorld;
    }
    return buildWorldForSeed(controlledSeed ?? "void");
  });

  const [paused, setPaused] = useState<boolean>(false);
  const [diveNonce, setDiveNonce] = useState<number>(0);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [inspectedBacterium, setInspectedBacterium] =
    useState<PixelBacteriumEntity | null>(null);
  const [controlMenuOpen, setControlMenuOpen] = useState<boolean>(false);
  const [promptInput, setPromptInput] = useState<string>("");
  const [commandSending, setCommandSending] = useState<boolean>(false);

  // Cleanroom plasmid execution state inside Inspector Drawer
  const [plasmidPayloadText, setPlasmidPayloadText] = useState<string>("{}");
  const [plasmidPayloadOpen, setPlasmidPayloadOpen] = useState<boolean>(false);
  const [plasmidRunning, setPlasmidRunning] = useState<boolean>(false);
  const [plasmidResult, setPlasmidResult] =
    useState<UniversePlasmidExecutionResponse | null>(null);
  const [plasmidError, setPlasmidError] = useState<string | null>(null);

  // Authority decision state inside Inspector Drawer
  const [authorityBusy, setAuthorityBusy] = useState<boolean>(false);
  const [authorityError, setAuthorityError] = useState<string | null>(null);

  const controlMenuRef = useRef<HTMLDivElement | null>(null);

  // Persist world changes upward to App cache if provided
  useEffect(() => {
    onWorldChange?.(world);
  }, [world, onWorldChange]);

  // Pre-fetch real plasmids & MCP catalog silently
  useEffect(() => {
    let cancelled = false;
    void Promise.all([
      fetchAllPlasmidsForUniverse(),
      fetchMcpCatalogForUniverse(),
    ]).then(([loadedPlasmids, loadedMcp]) => {
      if (cancelled) return;
      if (loadedPlasmids.length > 0) setPlasmids(loadedPlasmids);
      if (Object.keys(loadedMcp).length > 0) setMcpServers(loadedMcp);
    });
    return () => {
      cancelled = true;
    };
  }, [account.user_id]);

  // Keep live enterprise galaxy synchronized when live backend state changes
  useEffect(() => {
    if (world.seed !== "enterprise") return;
    const freshEnterprise = buildEnterpriseGalaxyFromLive({
      overview,
      prokaryoteStatus,
      plasmids,
      mcpServers,
      custody,
      isBoss: account.role_view === "boss",
    });
    setWorld((prev) => {
      if (prev.seed !== "enterprise") return prev;
      return mergeLiveEnterpriseWithUserDiscoveries(freshEnterprise, prev);
    });
  }, [
    account.role_view,
    custody,
    mcpServers,
    overview,
    plasmids,
    prokaryoteStatus,
    world.seed,
  ]);

  // Current fractal level
  const level = useMemo(
    () => resolveUniverseLevel(world, world.depthPath),
    [world]
  );

  const selectedNode = useMemo(
    () =>
      selectedNodeId
        ? level.activeNodes.find((n) => n.id === selectedNodeId) ?? null
        : null,
    [level.activeNodes, selectedNodeId]
  );

  // Sync preset payload when switching inspected plasmid node
  const selectedPlasmidId = useMemo(() => {
    if (!selectedNode || selectedNode.kind !== "skill") return null;
    if (selectedNode.plasmidId) return selectedNode.plasmidId;
    if (typeof selectedNode.meta?.plasmidId === "string") {
      return selectedNode.meta.plasmidId;
    }
    return null;
  }, [selectedNode]);

  useEffect(() => {
    setPlasmidResult(null);
    setPlasmidError(null);
    setPlasmidPayloadOpen(false);
    setAuthorityError(null);
    if (selectedPlasmidId) {
      const preset = getDefaultPlasmidPreset(selectedPlasmidId);
      setPlasmidPayloadText(JSON.stringify(preset.payload, null, 2));
    } else {
      setPlasmidPayloadText("{}");
    }
  }, [selectedNode?.id, selectedPlasmidId]);

  // Keyboard Escape & outside click for control menu popover
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (controlMenuOpen) {
          setControlMenuOpen(false);
          return;
        }
        setSelectedNodeId(null);
        setInspectedBacterium(null);
      }
    };
    const onPointerDownOutside = (e: MouseEvent) => {
      if (
        controlMenuOpen &&
        controlMenuRef.current &&
        !controlMenuRef.current.contains(e.target as Node)
      ) {
        setControlMenuOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("mousedown", onPointerDownOutside);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("mousedown", onPointerDownOutside);
    };
  }, [controlMenuOpen]);

  const handleSelectSeed = useCallback(
    (nextSeed: UniverseSeedKind) => {
      setControlMenuOpen(false);
      setSelectedNodeId(null);
      setInspectedBacterium(null);
      setPlasmidResult(null);
      setPlasmidError(null);
      setAuthorityError(null);
      setActiveSeed(nextSeed);
      setWorld(buildWorldForSeed(nextSeed));
      setDiveNonce((n) => n + 1);

      if (nextSeed === "enterprise") {
        void onRefreshLiveState?.();
        if (plasmids.length === 0 || Object.keys(mcpServers).length === 0) {
          void Promise.all([
            fetchAllPlasmidsForUniverse(),
            fetchMcpCatalogForUniverse(),
          ]).then(([loadedPlasmids, loadedMcp]) => {
            if (loadedPlasmids.length > 0) setPlasmids(loadedPlasmids);
            if (Object.keys(loadedMcp).length > 0) setMcpServers(loadedMcp);
          });
        }
      }
    },
    [
      buildWorldForSeed,
      mcpServers,
      onRefreshLiveState,
      plasmids.length,
      setActiveSeed,
    ]
  );

  const handleDiveIntoNode = useCallback((node: UniverseNode3D) => {
    setControlMenuOpen(false);
    setInspectedBacterium(null);
    setSelectedNodeId(null);
    setPlasmidResult(null);
    setPlasmidError(null);
    setAuthorityError(null);
    setDiveNonce((n) => n + 1);

    setWorld((prev) => {
      const nextPath = [...prev.depthPath, node.id];
      if (node.children && node.children.length > 0) {
        return {
          ...prev,
          depthPath: nextPath,
          lastNarrative: `已跃迁进入「${node.label}」内部空间（L${nextPath.length} · ${node.children.length} 颗子星）。`,
          nextNarrative:
            "可点击子星检视详情、在底部继续追问裂变，或双击任意子星深潜。",
        };
      }
      // Allow infinite fractal drilling on leaf particles
      const expanded = appendChildNodesAtPath(
        prev,
        nextPath,
        `${node.label} 微粒拆分`
      );
      return {
        ...expanded,
        depthPath: nextPath,
        lastNarrative: `已在「${node.label}」深层内腔裂变出新微粒群（L${nextPath.length}）。`,
        nextNarrative: "继续输入指令生长子星，或点左上「←」返回上一层。",
      };
    });
  }, []);

  const handleJumpToDepth = useCallback((targetDepth: number) => {
    setControlMenuOpen(false);
    setSelectedNodeId(null);
    setInspectedBacterium(null);
    setPlasmidResult(null);
    setPlasmidError(null);
    setAuthorityError(null);
    setDiveNonce((n) => n + 1);

    setWorld((prev) => {
      const nextPath = prev.depthPath.slice(0, Math.max(0, targetDepth));
      return {
        ...prev,
        depthPath: nextPath,
        lastNarrative:
          nextPath.length === 0
            ? `已返回「${prev.title}」宇宙星海全景。`
            : `已跃迁回 L${nextPath.length} 分形层。`,
        nextNarrative: "点击任意天体展开极简浮舱，或输入指令继续生长。",
      };
    });
  }, []);

  const handleMitosisExplore = useCallback(() => {
    setControlMenuOpen(false);
    setWorld((prev) => triggerMitosisExploreStep(prev));
  }, []);

  const handleSelectNode = useCallback((node: UniverseNode3D | null) => {
    setControlMenuOpen(false);
    setInspectedBacterium(null);
    setSelectedNodeId(node?.id ?? null);
  }, []);

  const handleBacteriumInspect = useCallback((bact: PixelBacteriumEntity) => {
    setControlMenuOpen(false);
    setSelectedNodeId(null);
    setInspectedBacterium(bact);
  }, []);

  const handleSubmitPrompt = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = promptInput.trim();
    if (!trimmed) return;
    setPromptInput("");
    setControlMenuOpen(false);

    setWorld((prev) =>
      prev.depthPath.length > 0
        ? appendChildNodesAtPath(prev, prev.depthPath, trimmed)
        : spawnDiscoveryFromPrompt(prev, trimmed)
    );

    if (world.seed === "enterprise" && onSendAgentCommand) {
      setCommandSending(true);
      try {
        const res = (await onSendAgentCommand(trimmed)) as {
          ticket?: { ticket_id?: string; status?: string };
        } | void;
        if (res && typeof res === "object" && res.ticket?.ticket_id) {
          setWorld((prev) => ({
            ...prev,
            lastNarrative: `企业实况已同步工单 ${res.ticket!.ticket_id}（${res.ticket!.status || "已受理"}）并在 3D 星系生长对应微粒。`,
            nextNarrative: "可点开企业节点检视或继续输入指令推进流程。",
          }));
        }
      } catch (err) {
        onToast?.(
          err instanceof Error ? err.message : "企业实况指令发送失败",
          "err"
        );
      } finally {
        setCommandSending(false);
      }
    }
  };

  const handleRunPlasmid = async () => {
    if (!selectedPlasmidId || plasmidRunning) return;
    let parsedPayload: Record<string, unknown> = {};
    try {
      const parsed = JSON.parse(plasmidPayloadText || "{}");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        setPlasmidError("输入参数必须是 JSON 对象格式（如 {}）。");
        return;
      }
      parsedPayload = parsed as Record<string, unknown>;
    } catch {
      setPlasmidError("JSON 参数格式有误，请检查括号与引号。");
      return;
    }

    setPlasmidRunning(true);
    setPlasmidError(null);
    try {
      const response = await executeUniversePlasmid(
        selectedPlasmidId,
        parsedPayload,
        selectedNode?.slotId
      );
      setPlasmidResult(response);
      setWorld((prev) => ({
        ...prev,
        lastNarrative: `洁净室已试跑质粒「${selectedNode?.label ?? selectedPlasmidId}」，获得确定性回执。`,
        nextNarrative: "可在右侧浮舱查看结构化输出，或钻入质粒内部看黄金用例。",
      }));
      onToast?.(`质粒 ${selectedPlasmidId} 洁净室试跑完成`, "ok");
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "质粒洁净室试跑未能通过";
      setPlasmidError(msg);
      onToast?.(msg, "err");
    } finally {
      setPlasmidRunning(false);
    }
  };

  // Match pending approval card or subordinate request for authority nodes
  const matchedApprovalCard: BlackBoxTaskCard | null = useMemo(() => {
    if (!selectedNode || selectedNode.kind !== "authority") return null;
    const cardId =
      selectedNode.cardId ??
      (typeof selectedNode.meta?.cardId === "string"
        ? selectedNode.meta.cardId
        : null);
    if (!cardId) return null;
    const allCards = [
      ...(overview?.pending_approval_cards ?? []),
      ...(overview?.pending_cards ?? []),
    ];
    return allCards.find((c) => c.card_id === cardId) ?? null;
  }, [overview?.pending_approval_cards, overview?.pending_cards, selectedNode]);

  const matchedBallRequest = useMemo(() => {
    if (!selectedNode || !selectedNode.id.startsWith("auth-req-")) return null;
    const reqId = selectedNode.id.slice("auth-req-".length);
    return (
      (custody?.pending_subordinate_requests ?? []).find(
        (r) => r.request_id === reqId
      ) ?? null
    );
  }, [custody?.pending_subordinate_requests, selectedNode]);

  const handleDecidePendingCard = async (decision: "APPROVE" | "REJECT") => {
    if (!matchedApprovalCard || !onDecideCard || authorityBusy) return;
    setAuthorityBusy(true);
    setAuthorityError(null);
    try {
      const res = await onDecideCard(matchedApprovalCard.card_id, {
        decision,
        comment:
          decision === "APPROVE"
            ? "在 3D 细菌宇宙浮舱直接批准放行"
            : "在 3D 细菌宇宙浮舱驳回",
      });
      if (res.status >= 400) {
        const errs = Array.isArray(res.data?.validation_errors)
          ? (res.data.validation_errors as string[]).join("；")
          : String(res.data?.detail || "审批提交未通过校验");
        setAuthorityError(errs);
        return;
      }
      setSelectedNodeId(null);
      onToast?.(
        decision === "APPROVE" ? "已批准黑盒审批卡，小细菌已唤醒推进" : "已驳回黑盒审批卡",
        "ok"
      );
    } catch (err) {
      setAuthorityError(
        err instanceof Error ? err.message : "审批操作执行失败"
      );
    } finally {
      setAuthorityBusy(false);
    }
  };

  const handleDecideSubordinateReq = async (approve: boolean) => {
    if (!matchedBallRequest || !onDecideBallRequest || authorityBusy) return;
    setAuthorityBusy(true);
    setAuthorityError(null);
    try {
      await onDecideBallRequest(matchedBallRequest.request_id, approve);
      setSelectedNodeId(null);
    } catch (err) {
      setAuthorityError(
        err instanceof Error ? err.message : "权限审批操作失败"
      );
    } finally {
      setAuthorityBusy(false);
    }
  };

  const isLight = theme === "lab-white";

  // Ultra-minimalist monochrome glass surfaces
  const pillSurface = isLight
    ? "bg-white/86 border border-slate-900/10 text-slate-900 shadow-[0_12px_36px_rgba(15,23,42,0.08)]"
    : "bg-[#0c0e14]/82 border border-white/10 text-slate-100 shadow-[0_14px_40px_rgba(0,0,0,0.65)]";

  const focusRing = isLight
    ? "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-900 focus-visible:ring-offset-1 focus-visible:ring-offset-white"
    : "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80 focus-visible:ring-offset-1 focus-visible:ring-offset-[#07080d]";

  const subtleBtn = isLight
    ? "bg-slate-900/5 hover:bg-slate-900/10 text-slate-800 border border-slate-900/10"
    : "bg-white/8 hover:bg-white/14 text-slate-100 border border-white/12";

  const primaryBtn = isLight
    ? "bg-slate-900 hover:bg-slate-800 text-white"
    : "bg-white hover:bg-slate-200 text-slate-950";

  // Live single-line whisper subtitle (Where bacterium is / What happened)
  const leadBacterium = inspectedBacterium ?? world.bacteria[0] ?? null;
  const targetPlanetLabel =
    level.activeNodes.find((n) => n.id === leadBacterium?.targetNodeId)?.label ??
    level.parentNode?.label ??
    "虚无";
  const singleLineStatus = leadBacterium
    ? `${leadBacterium.name} · ${targetPlanetLabel}`
    : world.lastNarrative;

  const drawerOpen = Boolean(selectedNode || inspectedBacterium);

  return (
    <div
      data-universe-theme={theme}
      data-universe-seed={world.seed}
      className={`relative w-screen h-screen overflow-hidden transition-colors duration-300 ${
        isLight ? "bg-[#f7f8fa] text-slate-900" : "bg-[#07080d] text-slate-100"
      }`}
    >
      {/* Full-viewport 3D Perspective Galaxy + Pixel Bacteria Canvas */}
      <div className="absolute inset-0">
        <UniverseCanvas3D
          theme={theme}
          nodes={level.activeNodes}
          edges={level.activeEdges}
          bacteria={world.bacteria}
          selectedNodeId={selectedNodeId}
          paused={paused}
          diveNonce={diveNonce}
          onSelectNode={handleSelectNode}
          onDiveIntoNode={handleDiveIntoNode}
          onBacteriumInspect={handleBacteriumInspect}
        />
      </div>

      {/* Top HUD Overlay: Frameless Whisper Breadcrumb + 2 Minimal Icon Triggers */}
      <header className="absolute top-5 left-6 right-6 z-20 flex items-center justify-between gap-4 pointer-events-none">
        {/* Top-Left: Frameless Minimal Breadcrumbs */}
        <nav
          aria-label="宇宙分形路径"
          className="pointer-events-auto flex flex-wrap items-center gap-1.5 text-xs tracking-wide"
        >
          {world.depthPath.length > 0 && (
            <button
              type="button"
              aria-label="返回上一层"
              onClick={() => handleJumpToDepth(world.depthPath.length - 1)}
              className={`mr-1 p-1 rounded-full transition ${focusRing} ${
                isLight
                  ? "text-slate-500 hover:text-slate-900 hover:bg-slate-900/5"
                  : "text-slate-400 hover:text-white hover:bg-white/10"
              }`}
            >
              <ArrowLeft className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}

          <button
            type="button"
            onClick={() => handleJumpToDepth(0)}
            className={`px-1 py-0.5 rounded transition ${focusRing} ${
              world.depthPath.length === 0
                ? isLight
                  ? "font-medium text-slate-900/80"
                  : "font-medium text-white/85"
                : isLight
                  ? "text-slate-500 hover:text-slate-900"
                  : "text-slate-400 hover:text-white"
            }`}
          >
            宇宙星海
          </button>

          {level.breadcrumbs.map((crumb, idx) => {
            const isLast = idx === level.breadcrumbs.length - 1;
            return (
              <React.Fragment key={crumb.id}>
                <span
                  aria-hidden="true"
                  className={isLight ? "text-slate-300" : "text-white/25"}
                >
                  /
                </span>
                <button
                  type="button"
                  onClick={() => handleJumpToDepth(idx + 1)}
                  className={`px-1 py-0.5 rounded max-w-[140px] truncate transition ${focusRing} ${
                    isLast
                      ? isLight
                        ? "font-medium text-slate-900"
                        : "font-medium text-white"
                      : isLight
                        ? "text-slate-500 hover:text-slate-900"
                        : "text-slate-400 hover:text-white"
                  }`}
                >
                  {crumb.label}
                </button>
              </React.Fragment>
            );
          })}
        </nav>

        {/* Top-Right: Two Minimalist 32px Icon Circles (Theme + Overflow Menu) */}
        <div
          ref={controlMenuRef}
          className="pointer-events-auto relative flex items-center gap-2"
        >
          <button
            type="button"
            aria-label="切换黑夜虚空 / 纯白培养皿"
            title={isLight ? "切换黑夜虚空" : "切换纯白培养皿"}
            onClick={() => setTheme(isLight ? "void-black" : "lab-white")}
            className={`w-8 h-8 rounded-full flex items-center justify-center backdrop-blur-md transition border ${focusRing} ${
              isLight
                ? "bg-white/75 hover:bg-white border-slate-900/10 text-slate-600 hover:text-slate-900"
                : "bg-white/5 hover:bg-white/12 border-white/10 text-slate-300 hover:text-white"
            }`}
          >
            {isLight ? (
              <Moon className="w-3.5 h-3.5" aria-hidden="true" />
            ) : (
              <Sun className="w-3.5 h-3.5" aria-hidden="true" />
            )}
          </button>

          <button
            type="button"
            aria-label="展开宇宙控制菜单"
            aria-expanded={controlMenuOpen}
            aria-haspopup="menu"
            onClick={() => setControlMenuOpen((v) => !v)}
            className={`w-8 h-8 rounded-full flex items-center justify-center backdrop-blur-md transition border ${focusRing} ${
              isLight
                ? "bg-white/75 hover:bg-white border-slate-900/10 text-slate-600 hover:text-slate-900"
                : "bg-white/5 hover:bg-white/12 border-white/10 text-slate-300 hover:text-white"
            }`}
          >
            <MoreHorizontal className="w-4 h-4" aria-hidden="true" />
          </button>

          {controlMenuOpen && (
            <div
              role="menu"
              aria-label="宇宙控制菜单"
              className={`absolute right-0 top-10 w-56 rounded-2xl p-1.5 z-40 backdrop-blur-xl ${pillSurface}`}
            >
              <div
                className={`px-2.5 pt-1.5 pb-1 text-[10px] tracking-wider ${
                  isLight ? "text-slate-400" : "text-slate-500"
                }`}
              >
                空间种子
              </div>

              {SEED_OPTIONS.map((opt) => {
                const isActive = activeSeed === opt.seed;
                return (
                  <button
                    key={opt.seed}
                    type="button"
                    role="menuitem"
                    onClick={() => handleSelectSeed(opt.seed)}
                    className={`w-full text-left px-2.5 py-1.5 rounded-xl text-xs transition flex items-center justify-between gap-2 ${focusRing} ${
                      isActive
                        ? isLight
                          ? "bg-slate-900 text-white"
                          : "bg-white/14 text-white"
                        : isLight
                          ? "hover:bg-slate-900/5 text-slate-700"
                          : "hover:bg-white/8 text-slate-300"
                    }`}
                  >
                    <span className="truncate">{opt.label}</span>
                    {isActive && <Check className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />}
                  </button>
                );
              })}

              <div
                className={`my-1.5 h-px ${
                  isLight ? "bg-slate-900/8" : "bg-white/10"
                }`}
              />

              <button
                type="button"
                role="menuitem"
                onClick={handleMitosisExplore}
                className={`w-full text-left px-2.5 py-1.5 rounded-xl text-xs transition flex items-center gap-2 ${focusRing} ${
                  isLight
                    ? "hover:bg-slate-900/5 text-slate-700"
                    : "hover:bg-white/8 text-slate-200"
                }`}
              >
                <Sparkles className="w-3.5 h-3.5 opacity-70" aria-hidden="true" />
                <span>自主探索一跳</span>
              </button>

              {/* Pause / Resume Animation (no aria-pressed alongside changing text) */}
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setPaused((p) => !p);
                  setControlMenuOpen(false);
                }}
                className={`w-full text-left px-2.5 py-1.5 rounded-xl text-xs transition flex items-center gap-2 ${focusRing} ${
                  isLight
                    ? "hover:bg-slate-900/5 text-slate-700"
                    : "hover:bg-white/8 text-slate-200"
                }`}
              >
                {paused ? (
                  <>
                    <Play className="w-3.5 h-3.5 opacity-70" aria-hidden="true" />
                    <span>继续动画</span>
                  </>
                ) : (
                  <>
                    <Pause className="w-3.5 h-3.5 opacity-70" aria-hidden="true" />
                    <span>暂停动画</span>
                  </>
                )}
              </button>

              <div
                className={`my-1.5 h-px ${
                  isLight ? "bg-slate-900/8" : "bg-white/10"
                }`}
              />

              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setControlMenuOpen(false);
                  onSwitchToEnterprise();
                }}
                className={`w-full text-left px-2.5 py-1.5 rounded-xl text-xs font-medium transition flex items-center justify-between gap-2 ${focusRing} ${
                  isLight
                    ? "hover:bg-slate-900/5 text-slate-900"
                    : "hover:bg-white/10 text-white"
                }`}
              >
                <span>企业经典工作台 ↗</span>
              </button>
            </div>
          )}
        </div>
      </header>

      {/* Right Collapsible Minimal Atomic Inspector Drawer (appears only on click) */}
      {drawerOpen && (
        <aside
          aria-label="宇宙原子检视浮舱"
          className={`universe-drawer-in absolute top-16 right-6 bottom-24 z-20 w-[min(320px,calc(100vw-2rem))] backdrop-blur-xl rounded-2xl p-4 flex flex-col gap-3 overflow-y-auto ${pillSurface}`}
        >
          {selectedNode ? (
            <>
              <div className="flex items-start justify-between gap-2">
                <div className="space-y-1.5 min-w-0">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span
                      className={`text-[10px] font-medium px-2 py-0.5 rounded-full border ${
                        isLight
                          ? PLANET_KIND_META[selectedNode.kind].lightChip
                          : PLANET_KIND_META[selectedNode.kind].darkChip
                      }`}
                    >
                      {PLANET_KIND_META[selectedNode.kind].label}
                    </span>
                    <span
                      className={`text-[10px] px-1.5 py-0.5 rounded-full ${
                        selectedNode.discovered
                          ? isLight
                            ? "bg-emerald-100/80 text-emerald-800"
                            : "bg-emerald-500/15 text-emerald-300"
                          : isLight
                            ? "bg-slate-200/80 text-slate-700"
                            : "bg-white/10 text-slate-300"
                      }`}
                    >
                      {selectedNode.discovered ? "已点亮" : "未探测"}
                    </span>
                  </div>
                  <h2 className="text-sm font-semibold leading-snug break-words">
                    {selectedNode.label}
                  </h2>
                </div>
                <button
                  type="button"
                  aria-label="收起检视浮舱"
                  onClick={() => setSelectedNodeId(null)}
                  className={`p-1 rounded-lg transition shrink-0 ${focusRing} ${
                    isLight
                      ? "text-slate-500 hover:bg-slate-200 hover:text-slate-900"
                      : "text-slate-400 hover:bg-white/10 hover:text-white"
                  }`}
                >
                  <X className="w-4 h-4" aria-hidden="true" />
                </button>
              </div>

              <p
                className={`text-xs leading-relaxed ${
                  isLight ? "text-slate-600" : "text-slate-300"
                }`}
              >
                {selectedNode.subtitle}
              </p>

              {/* Child particle & metadata summary */}
              <div
                className={`rounded-xl p-2.5 text-[11px] space-y-1.5 border ${
                  isLight
                    ? "bg-slate-50/80 border-slate-900/8 text-slate-700"
                    : "bg-white/5 border-white/10 text-slate-300"
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 font-medium">
                    <Layers className="w-3.5 h-3.5 opacity-75" aria-hidden="true" />
                    <span>内部质点数</span>
                  </span>
                  <span className="font-mono font-semibold">
                    {selectedNode.children?.length ?? 0} 枚
                    {(!selectedNode.children ||
                      selectedNode.children.length === 0) &&
                      "（支持继续裂变）"}
                  </span>
                </div>

                {selectedNode.meta &&
                  Object.entries(selectedNode.meta)
                    .slice(0, 4)
                    .map(([k, v]) => (
                      <div
                        key={k}
                        className="flex items-center justify-between gap-2 text-[10px] opacity-80"
                      >
                        <span className="truncate">{k}</span>
                        <span className="font-mono truncate max-w-[160px]">
                          {formatMetaValue(v)}
                        </span>
                      </div>
                    ))}
              </div>

              {/* Fractal Drill-Down Button */}
              <button
                type="button"
                onClick={() => handleDiveIntoNode(selectedNode)}
                className={`w-full py-2 px-3 rounded-xl text-xs font-medium flex items-center justify-center gap-1.5 transition ${focusRing} ${primaryBtn}`}
              >
                <span>进入质点内部 ↳</span>
              </button>

              {/* Origin Quick Seed Mounts when in void */}
              {selectedNode.kind === "origin" && world.seed === "void" && (
                <div
                  className={`rounded-xl p-2.5 border space-y-2 ${
                    isLight
                      ? "bg-slate-50/80 border-slate-900/8"
                      : "bg-white/5 border-white/10"
                  }`}
                >
                  <div className="text-[11px] opacity-75">
                    快速挂载预设星系：
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {SEED_OPTIONS.filter((o) => o.seed !== "void").map((opt) => (
                      <button
                        key={opt.seed}
                        type="button"
                        onClick={() => handleSelectSeed(opt.seed)}
                        className={`px-2.5 py-1 rounded-lg text-[11px] transition ${focusRing} ${subtleBtn}`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* Skill Plasmid Cleanroom Execution */}
              {selectedNode.kind === "skill" && selectedPlasmidId && (
                <div
                  className={`rounded-xl p-3 border space-y-2.5 ${
                    isLight
                      ? "bg-emerald-50/60 border-emerald-700/15"
                      : "bg-emerald-500/10 border-emerald-400/20"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold flex items-center gap-1.5">
                      <FlaskConical className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>洁净室质粒试跑</span>
                    </span>
                    <span className="text-[10px] font-mono opacity-80 truncate max-w-[140px]">
                      {selectedPlasmidId}
                    </span>
                  </div>

                  <p className="text-[11px] opacity-85 leading-snug">
                    {getDefaultPlasmidPreset(selectedPlasmidId).description}
                  </p>

                  <button
                    type="button"
                    onClick={() => setPlasmidPayloadOpen((v) => !v)}
                    className={`text-[10px] underline underline-offset-2 opacity-75 hover:opacity-100 ${focusRing}`}
                  >
                    {plasmidPayloadOpen ? "收起试跑入参 JSON" : "查看 / 编辑试跑入参 JSON"}
                  </button>

                  {plasmidPayloadOpen && (
                    <textarea
                      aria-label="质粒试跑入参 JSON"
                      rows={5}
                      value={plasmidPayloadText}
                      onChange={(e) => setPlasmidPayloadText(e.target.value)}
                      className={`w-full rounded-lg p-2 text-[11px] font-mono border outline-none ${
                        isLight
                          ? "bg-white border-slate-300 text-slate-900 focus:border-slate-900"
                          : "bg-[#07080d] border-white/15 text-slate-100 focus:border-emerald-400"
                      }`}
                    />
                  )}

                  <button
                    type="button"
                    disabled={plasmidRunning}
                    onClick={() => void handleRunPlasmid()}
                    className={`w-full py-2 px-3 rounded-xl text-xs font-semibold flex items-center justify-center gap-1.5 transition disabled:opacity-50 ${focusRing} ${
                      isLight
                        ? "bg-emerald-700 hover:bg-emerald-800 text-white"
                        : "bg-emerald-400 hover:bg-emerald-300 text-slate-950"
                    }`}
                  >
                    <FlaskConical className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>
                      {plasmidRunning ? "洁净室试跑中…" : "在洁净室试跑质粒"}
                    </span>
                  </button>

                  {plasmidError && (
                    <div
                      role="alert"
                      className={`p-2 rounded-lg text-[11px] border ${
                        isLight
                          ? "bg-rose-50 border-rose-300 text-rose-800"
                          : "bg-rose-500/15 border-rose-400/40 text-rose-200"
                      }`}
                    >
                      {plasmidError}
                    </div>
                  )}

                  {plasmidResult && (
                    <div
                      className={`rounded-lg p-2 text-[11px] border space-y-1 ${
                        isLight
                          ? "bg-white border-emerald-700/20 text-slate-800"
                          : "bg-black/45 border-emerald-400/30 text-emerald-100"
                      }`}
                    >
                      <div className="font-semibold text-[10px]">
                        洁净室实测回执（{plasmidResult.plasmid_id}）
                      </div>
                      <pre className="text-[10px] font-mono whitespace-pre-wrap break-all max-h-48 overflow-y-auto">
                        {JSON.stringify(plasmidResult.result, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              )}

              {/* Authority Card Approval / Enterprise Deep Processing */}
              {selectedNode.kind === "authority" && (
                <div
                  className={`rounded-xl p-3 border space-y-2.5 ${
                    isLight
                      ? "bg-amber-50/70 border-amber-700/20"
                      : "bg-amber-500/10 border-amber-400/25"
                  }`}
                >
                  <div className="flex items-center gap-1.5 text-xs font-semibold">
                    <ShieldAlert className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>人工黑盒决策门</span>
                  </div>

                  {matchedApprovalCard ? (
                    <>
                      <div className="text-[11px] space-y-1 opacity-90">
                        <div>
                          类型：
                          <span className="font-mono font-medium">
                            {matchedApprovalCard.card_kind}
                          </span>
                        </div>
                        {Object.entries(
                          matchedApprovalCard.minimized_payload ?? {}
                        )
                          .slice(0, 4)
                          .map(([k, v]) => (
                            <div
                              key={k}
                              className="flex items-center justify-between gap-2 text-[10px]"
                            >
                              <span className="opacity-75 truncate">{k}</span>
                              <span className="font-mono truncate max-w-[160px]">
                                {String(v)}
                              </span>
                            </div>
                          ))}
                      </div>

                      {matchedApprovalCard.card_kind === "LEADER_APPROVAL" &&
                        onDecideCard && (
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              disabled={authorityBusy}
                              onClick={() => void handleDecidePendingCard("APPROVE")}
                              className={`flex-1 py-1.5 px-2.5 rounded-lg text-xs font-semibold flex items-center justify-center gap-1 transition disabled:opacity-50 ${focusRing} ${
                                isLight
                                  ? "bg-emerald-700 hover:bg-emerald-800 text-white"
                                  : "bg-emerald-400 hover:bg-emerald-300 text-slate-950"
                              }`}
                            >
                              <Check className="w-3.5 h-3.5" aria-hidden="true" />
                              <span>批准放行</span>
                            </button>
                            <button
                              type="button"
                              disabled={authorityBusy}
                              onClick={() => void handleDecidePendingCard("REJECT")}
                              className={`px-3 py-1.5 rounded-lg text-xs font-medium transition disabled:opacity-50 ${focusRing} ${subtleBtn}`}
                            >
                              驳回
                            </button>
                          </div>
                        )}
                    </>
                  ) : matchedBallRequest && onDecideBallRequest ? (
                    <>
                      <div className="text-[11px] opacity-90 space-y-1">
                        <div>
                          申请人：{matchedBallRequest.requester_name} · 《
                          {matchedBallRequest.ball_title}》
                        </div>
                        <div className="text-[10px] opacity-80">
                          事由：{matchedBallRequest.reason}
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          disabled={authorityBusy}
                          onClick={() => void handleDecideSubordinateReq(true)}
                          className={`flex-1 py-1.5 px-2.5 rounded-lg text-xs font-semibold flex items-center justify-center gap-1 transition disabled:opacity-50 ${focusRing} ${
                            isLight
                              ? "bg-emerald-700 hover:bg-emerald-800 text-white"
                              : "bg-emerald-400 hover:bg-emerald-300 text-slate-950"
                          }`}
                        >
                          <Check className="w-3.5 h-3.5" aria-hidden="true" />
                          <span>批准开通</span>
                        </button>
                        <button
                          type="button"
                          disabled={authorityBusy}
                          onClick={() => void handleDecideSubordinateReq(false)}
                          className={`px-3 py-1.5 rounded-lg text-xs font-medium transition disabled:opacity-50 ${focusRing} ${subtleBtn}`}
                        >
                          驳回
                        </button>
                      </div>
                    </>
                  ) : (
                    <p className="text-[11px] opacity-85">
                      该节点涉及权限阈值与人为决策门禁。
                    </p>
                  )}

                  {authorityError && (
                    <div
                      role="alert"
                      className={`p-2 rounded-lg text-[11px] border ${
                        isLight
                          ? "bg-rose-50 border-rose-300 text-rose-800"
                          : "bg-rose-500/15 border-rose-400/40 text-rose-200"
                      }`}
                    >
                      {authorityError}
                    </div>
                  )}

                  {world.seed === "enterprise" && (
                    <button
                      type="button"
                      onClick={() => onSwitchToEnterprise("stream")}
                      className={`w-full py-1.5 px-2.5 rounded-lg text-[11px] font-medium flex items-center justify-center gap-1 transition ${focusRing} ${subtleBtn}`}
                    >
                      <span>前往企业工作台深度处理</span>
                      <ArrowUpRight className="w-3.5 h-3.5" aria-hidden="true" />
                    </button>
                  )}
                </div>
              )}
            </>
          ) : inspectedBacterium ? (
            <>
              <div className="flex items-start justify-between gap-2">
                <div className="space-y-1 min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span
                      className={`text-[10px] font-medium px-2 py-0.5 rounded-full border ${
                        isLight
                          ? "bg-slate-900 text-white border-slate-900"
                          : "bg-white/15 text-white border-white/25"
                      }`}
                    >
                      {MOOD_BADGE_MAP[inspectedBacterium.mood]}{" "}
                      {MOOD_LABEL_MAP[inspectedBacterium.mood]}
                    </span>
                    <span className="text-[10px] opacity-70">
                      {inspectedBacterium.isBaby ? "分裂幼菌" : "原核主株"}
                    </span>
                  </div>
                  <h2 className="text-sm font-semibold truncate">
                    {inspectedBacterium.name}
                  </h2>
                </div>
                <button
                  type="button"
                  aria-label="收起检视浮舱"
                  onClick={() => setInspectedBacterium(null)}
                  className={`p-1 rounded-lg transition shrink-0 ${focusRing} ${
                    isLight
                      ? "text-slate-500 hover:bg-slate-200 hover:text-slate-900"
                      : "text-slate-400 hover:bg-white/10 hover:text-white"
                  }`}
                >
                  <X className="w-4 h-4" aria-hidden="true" />
                </button>
              </div>

              <div
                className={`rounded-xl p-3 border text-xs space-y-2 ${
                  isLight
                    ? "bg-slate-50/80 border-slate-900/8 text-slate-800"
                    : "bg-white/5 border-white/10 text-slate-200"
                }`}
              >
                <div>
                  <div className="text-[10px] font-medium opacity-60 mb-0.5">
                    当前探索
                  </div>
                  <p className="leading-relaxed">{inspectedBacterium.thought}</p>
                </div>
                <div>
                  <div className="text-[10px] font-medium opacity-60 mb-0.5">
                    下一步趋向
                  </div>
                  <p className="leading-relaxed opacity-90">
                    {inspectedBacterium.nextHint}
                  </p>
                </div>
              </div>

              {inspectedBacterium.targetNodeId &&
                level.activeNodes.some(
                  (n) => n.id === inspectedBacterium.targetNodeId
                ) && (
                  <button
                    type="button"
                    onClick={() => {
                      const target = level.activeNodes.find(
                        (n) => n.id === inspectedBacterium.targetNodeId
                      );
                      if (target) {
                        handleSelectNode(target);
                      }
                    }}
                    className={`w-full py-2 px-3 rounded-xl text-xs font-medium transition ${focusRing} ${primaryBtn}`}
                  >
                    检视目标质点 ↳
                  </button>
                )}
            </>
          ) : null}
        </aside>
      )}

      {/* Bottom Dock: Single Slender Floating Input + Frameless Whisper Line */}
      <div className="absolute bottom-6 left-1/2 -translate-x-1/2 z-20 w-[min(440px,calc(100vw-2.5rem))] flex flex-col items-center gap-2 pointer-events-none">
        <form
          onSubmit={(e) => void handleSubmitPrompt(e)}
          className={`pointer-events-auto w-full rounded-full backdrop-blur-xl pl-4 pr-1.5 py-1.5 flex items-center gap-2 transition ${
            isLight
              ? "bg-white/85 border border-slate-900/12 text-slate-900 shadow-[0_8px_28px_rgba(15,23,42,0.06)] focus-within:border-slate-900/35"
              : "bg-white/[0.06] border border-white/12 text-slate-100 shadow-[0_10px_32px_rgba(0,0,0,0.45)] focus-within:border-white/35"
          }`}
        >
          <input
            type="text"
            aria-label="奇点指令输入框"
            value={promptInput}
            onChange={(e) => setPromptInput(e.target.value)}
            placeholder={
              world.seed === "enterprise"
                ? "输入指令或业务探针，唤醒星系…"
                : "输入任何想法，唤醒微粒生长…"
            }
            className={`flex-1 min-w-0 bg-transparent outline-none text-xs py-1 ${
              isLight
                ? "text-slate-900 placeholder:text-slate-400"
                : "text-slate-100 placeholder:text-white/35"
            }`}
          />
          <button
            type="submit"
            aria-label="发送奇点指令"
            disabled={!promptInput.trim() || commandSending}
            className={`w-7 h-7 rounded-full flex items-center justify-center transition disabled:opacity-25 shrink-0 ${focusRing} ${primaryBtn}`}
          >
            <ArrowUp className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        </form>

        {/* Frameless 1-line whisper caption (never boxed) */}
        <div
          role="status"
          aria-live="polite"
          title={world.lastNarrative}
          className={`max-w-full px-2 text-[10px] tracking-wide truncate ${
            isLight ? "text-slate-900/45" : "text-white/45"
          }`}
        >
          {commandSending || busyAction === "chat"
            ? "微粒正在同步实况并生长…"
            : singleLineStatus}
        </div>
      </div>
    </div>
  );
};

export default UniverseOSStage;
