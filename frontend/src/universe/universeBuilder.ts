import type {
  CapabilityBall,
  CustodyOverviewPayload,
  ProkaryoteStatusPayload,
  UnifiedOverviewPayload,
  UnitSlot,
} from "../types";
import type { UniversePlasmidItem } from "./prokaryoteClient";
import type {
  BacteriumMood,
  PixelBacteriumEntity,
  PlanetKind,
  UniverseEdge3D,
  UniverseNode3D,
  UniverseWorldState,
  Vec3,
} from "./types";

const MAX_BACTERIA = 8;

const BACTERIUM_HUES = [
  "#22d3ee",
  "#34d399",
  "#fbbf24",
  "#a78bfa",
  "#f472b6",
  "#38bdf8",
  "#fb923c",
  "#4ade80",
] as const;

const CANONICAL_MCP_CATALOG: Record<string, string[]> = {
  "colony-board-mcp": [
    "publish_gap",
    "claim_tuple",
    "grant_borrowed_lease",
    "consume_followup",
  ],
  "atp-ledger-mcp": [
    "reserve_atp",
    "release_hold",
    "settle_step",
    "resolve_dispute",
    "get_budget_state",
  ],
  "worm-provenance-mcp": [
    "register_ingested_artifact",
    "verify_lineage_independence",
    "append_worm_record",
  ],
  "cleanroom-enzyme-mcp": ["run_enzyme", "verify_contract_e11"],
  "chemotaxis-probe-mcp": [
    "estimate_fission_cost",
    "inspect_source_schema",
    "read_blind_document",
  ],
  "blackbox-human-mcp": ["dispatch_human_card", "record_blackbox_callback"],
  "external-connector-mcp": [
    "normalize_inbound_message",
    "dispatch_external_webhook",
    "verify_inbound_callback",
    "replay_dlq",
  ],
};

function hashText(input: string): number {
  let hash = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function sphericalPosition(
  index: number,
  total: number,
  shellRadius: number,
  phaseOffset = 0,
  verticalScale = 0.68
): Vec3 {
  const safeTotal = Math.max(1, total);
  const goldenAngle = Math.PI * (3 - Math.sqrt(5));
  const t = (index + 0.5) / safeTotal;
  const yNorm = 1 - t * 2;
  const radial = Math.sqrt(Math.max(0.08, 1 - yNorm * yNorm));
  const theta = index * goldenAngle + phaseOffset;
  return {
    x: Math.round(Math.cos(theta) * radial * shellRadius * 10) / 10,
    y: Math.round(yNorm * shellRadius * verticalScale * 10) / 10,
    z: Math.round(Math.sin(theta) * radial * shellRadius * 10) / 10,
  };
}

function quadrantPosition(index: number, shellRadius: number, seedJitter: number): Vec3 {
  const octants: Array<[number, number, number]> = [
    [1, 0.72, 0.9],
    [-1, 0.65, -0.85],
    [0.9, -0.7, -0.95],
    [-0.95, -0.62, 0.88],
    [0.55, 0.92, -0.65],
    [-0.6, 0.88, 0.72],
    [0.65, -0.88, 0.6],
    [-0.72, -0.85, -0.62],
  ];
  const [ox, oy, oz] = octants[index % octants.length];
  const angle = (seedJitter % 628) / 100 + index * 0.42;
  const cosA = Math.cos(angle);
  const sinA = Math.sin(angle);
  const rx = ox * cosA - oz * sinA;
  const rz = ox * sinA + oz * cosA;
  const norm = Math.sqrt(rx * rx + oy * oy + rz * rz) || 1;
  return {
    x: Math.round((rx / norm) * shellRadius * 10) / 10,
    y: Math.round((oy / norm) * shellRadius * 10) / 10,
    z: Math.round((rz / norm) * shellRadius * 10) / 10,
  };
}

function buildGalaxyEdges(
  nodes: UniverseNode3D[],
  existingEdges: UniverseEdge3D[] = [],
  edgeKind: UniverseEdge3D["kind"] = "synapse",
  prefix = "edge"
): UniverseEdge3D[] {
  const idSet = new Set(nodes.map((n) => n.id));
  const validExisting = existingEdges.filter(
    (e) => e.from !== e.to && idSet.has(e.from) && idSet.has(e.to)
  );
  if (nodes.length <= 1) {
    return validExisting;
  }

  const pairKeys = new Set(
    validExisting.map((e) => (e.from < e.to ? `${e.from}::${e.to}` : `${e.to}::${e.from}`))
  );
  const result = [...validExisting];
  const hub = nodes.find((n) => n.kind === "origin") ?? nodes[0];

  const addPair = (
    fromNode: UniverseNode3D,
    toNode: UniverseNode3D,
    kind: UniverseEdge3D["kind"]
  ) => {
    if (fromNode.id === toNode.id) return;
    const key =
      fromNode.id < toNode.id
        ? `${fromNode.id}::${toNode.id}`
        : `${toNode.id}::${fromNode.id}`;
    if (pairKeys.has(key)) return;
    pairKeys.add(key);
    result.push({
      id: `${prefix}-${fromNode.id}-${toNode.id}`,
      from: fromNode.id,
      to: toNode.id,
      kind,
      active: fromNode.discovered && toNode.discovered,
    });
  };

  if (validExisting.length === 0) {
    for (let i = 0; i < nodes.length; i += 1) {
      const curr = nodes[i];
      if (curr.id !== hub.id) {
        const inferredKind: UniverseEdge3D["kind"] =
          curr.kind === "wormhole"
            ? "wormhole"
            : curr.kind === "skill"
              ? "dependency"
              : curr.kind === "memory"
                ? "lineage"
                : edgeKind;
        addPair(hub, curr, inferredKind);
      }
      if (nodes.length >= 3 && i > 0) {
        const next = nodes[(i + 1) % nodes.length];
        if (next.id !== hub.id) {
          addPair(curr, next, "lineage");
        }
      }
    }
  } else {
    const connected = new Set<string>();
    for (const e of result) {
      connected.add(e.from);
      connected.add(e.to);
    }
    for (const node of nodes) {
      if (!connected.has(node.id) && node.id !== hub.id) {
        addPair(hub, node, edgeKind);
      }
    }
  }

  return result;
}

function summarizePromptTopic(prompt: string): {
  shortTopic: string;
  clauses: string[];
  cleanPrompt: string;
} {
  const cleanPrompt = prompt.trim() || "未知领域";
  const rawClauses = cleanPrompt
    .split(/[，,。.;；、\n]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  const firstClause = rawClauses[0] ?? cleanPrompt;
  const shortTopic =
    firstClause.length > 7 ? `${firstClause.slice(0, 7)}…` : firstClause;
  return { shortTopic, clauses: rawClauses, cleanPrompt };
}

function makeNestedParticleTree(
  baseId: string,
  topic: string,
  kind: PlanetKind,
  subtitle: string,
  pos: Vec3,
  radius: number,
  parentId: string | null,
  depthRemaining: number,
  discovered = true
): UniverseNode3D {
  const node: UniverseNode3D = {
    id: baseId,
    label: topic,
    subtitle,
    kind,
    position: pos,
    radius,
    discovered,
    pulseIntensity: discovered ? 0.82 : 0.45,
    orbitSpeed: 0.25 + ((hashText(baseId) % 25) / 100),
    parentId,
    meta: {
      topic,
      layerDepth: depthRemaining,
    },
  };

  if (depthRemaining <= 0) {
    return node;
  }

  const subSpecs: Array<{ suffix: string; label: string; kind: PlanetKind; sub: string }> =
    depthRemaining >= 2
      ? [
          {
            suffix: "schema",
            label: `${topic} · 结构契约`,
            kind: "data",
            sub: "第一性原理边界与字段约束切片",
          },
          {
            suffix: "enzyme",
            label: `${topic} · 执行微粒`,
            kind: "skill",
            sub: "可重复执行的洁净室逻辑单元",
          },
          {
            suffix: "trace",
            label: `${topic} · 溯源锚点`,
            kind: "memory",
            sub: "抗幻觉因果血缘与历史状态索引",
          },
        ]
      : [
          {
            suffix: "vector-a",
            label: `${topic} · 正向基线`,
            kind: "data",
            sub: "基准对照输入与确定性预期断言",
          },
          {
            suffix: "vector-b",
            label: `${topic} · 对抗边界`,
            kind: "memory",
            sub: "极值、空值与权限越界防御探针",
          },
        ];

  const children = subSpecs.map((spec, idx) =>
    makeNestedParticleTree(
      `${baseId}__${spec.suffix}`,
      spec.label,
      spec.kind,
      spec.sub,
      sphericalPosition(idx, subSpecs.length, 135, hashText(baseId) * 0.01),
      Math.max(13, radius - 4),
      baseId,
      depthRemaining - 1,
      discovered
    )
  );

  node.children = children;
  node.childEdges = buildGalaxyEdges(children, [], "lineage", `${baseId}-edge`);
  return node;
}

function buildPromptDiscoveryNodes(
  prompt: string,
  existingNodes: UniverseNode3D[],
  parentId: string | null,
  batchSeed: number
): UniverseNode3D[] {
  const { shortTopic, clauses, cleanPrompt } = summarizePromptTopic(prompt);
  const baseIdx = existingNodes.length;
  const uid = `${hashText(`${cleanPrompt}-${batchSeed}-${baseIdx}`).toString(36).slice(0, 6)}`;

  const shouldAddAuthority =
    cleanPrompt.length > 12 ||
    /审批|风控|红线|权限|合规|发布|预算|复核|安全|audit|approve|gate/i.test(cleanPrompt);

  const blueprints: Array<{
    key: string;
    kind: PlanetKind;
    label: string;
    subtitle: string;
    radius: number;
  }> = [
    {
      key: "data",
      kind: "data",
      label: `数据 · ${shortTopic}`,
      subtitle: `由指令「${clauses[0] ?? shortTopic}」萃取的结构化事实场`,
      radius: 20,
    },
    {
      key: "skill",
      kind: "skill",
      label: `质粒 · ${shortTopic}`,
      subtitle: `针对「${shortTopic}」自发组装的可验证执行能力`,
      radius: 21,
    },
    {
      key: "memory",
      kind: "memory",
      label: `记忆 · ${
        clauses[1]
          ? clauses[1].length > 7
            ? `${clauses[1].slice(0, 7)}…`
            : clauses[1]
          : shortTopic
      }`,
      subtitle: `沉淀长期演化路径与未知边界线索`,
      radius: 18,
    },
  ];

  if (shouldAddAuthority) {
    blueprints.push({
      key: "authority",
      kind: "authority",
      label: `决策 · ${shortTopic}`,
      subtitle: `高风险分支最小化人类复核灯塔`,
      radius: 19,
    });
  }

  const shellBase = parentId ? 148 : 172;
  return blueprints.map((bp, idx) =>
    makeNestedParticleTree(
      `node-${uid}-${bp.key}-${baseIdx + idx}`,
      bp.label,
      bp.kind,
      bp.subtitle,
      quadrantPosition(baseIdx + idx, shellBase + (idx % 2) * 32, batchSeed + idx * 31),
      bp.radius,
      parentId,
      2,
      true
    )
  );
}

function spawnBabyBacterium(
  bacteria: PixelBacteriumEntity[],
  targetNode: UniverseNode3D | null,
  thought: string,
  nextHint: string
): PixelBacteriumEntity[] {
  if (bacteria.length >= MAX_BACTERIA) {
    return bacteria;
  }
  const parent = bacteria[bacteria.length - 1];
  const idx = bacteria.length;
  const anchorPos = parent?.position ?? { x: -45, y: 20, z: 35 };
  const spawnPos: Vec3 = {
    x: anchorPos.x + (idx % 2 === 0 ? 22 : -22),
    y: anchorPos.y + (idx % 3 === 0 ? 18 : -16),
    z: anchorPos.z + (idx % 2 === 0 ? -18 : 20),
  };
  const baby: PixelBacteriumEntity = {
    id: `bac-mitosis-${idx + 1}-${hashText(thought + String(idx)).toString(36).slice(0, 4)}`,
    name: `分裂幼菌 · #${idx + 1}`,
    position: spawnPos,
    velocity: {
      x: (idx % 2 === 0 ? 1 : -1) * 1.15,
      y: 0.45,
      z: (idx % 2 === 0 ? -1 : 1) * 0.95,
    },
    targetNodeId: targetNode?.id ?? parent?.targetNodeId ?? null,
    mood: "splitting",
    hue: BACTERIUM_HUES[idx % BACTERIUM_HUES.length],
    isBaby: true,
    trail: [anchorPos, spawnPos],
    thought,
    nextHint,
  };
  return [...bacteria, baby];
}

function retargetBacteria(
  bacteria: PixelBacteriumEntity[],
  targetNode: UniverseNode3D | null,
  mood: BacteriumMood,
  thought: string,
  nextHint: string
): PixelBacteriumEntity[] {
  return bacteria.map((bac, idx) => {
    if (idx === 0) {
      const nextPos = targetNode
        ? {
            x: Math.round((bac.position.x * 0.35 + targetNode.position.x * 0.65) * 10) / 10,
            y: Math.round((bac.position.y * 0.35 + (targetNode.position.y + 24) * 0.65) * 10) / 10,
            z: Math.round((bac.position.z * 0.35 + targetNode.position.z * 0.65) * 10) / 10,
          }
        : bac.position;
      return {
        ...bac,
        position: nextPos,
        targetNodeId: targetNode?.id ?? bac.targetNodeId,
        mood,
        trail: [...bac.trail.slice(-5), nextPos],
        thought,
        nextHint,
      };
    }
    return {
      ...bac,
      mood: idx === bacteria.length - 1 && bac.isBaby ? "happy" : bac.mood,
    };
  });
}

function collectNodesList(nodes: UniverseNode3D[]): UniverseNode3D[] {
  const acc: UniverseNode3D[] = [];
  const walk = (items: UniverseNode3D[]) => {
    for (const item of items) {
      acc.push(item);
      if (item.children && item.children.length > 0) {
        walk(item.children);
      }
    }
  };
  walk(nodes);
  return acc;
}

function findFirstUndiscovered(nodes: UniverseNode3D[]): UniverseNode3D | null {
  for (const node of nodes) {
    if (!node.discovered) {
      return node;
    }
  }
  return null;
}

function mutateNodeInTree(
  nodes: UniverseNode3D[],
  depthPath: string[],
  depthIdx: number,
  updater: (target: UniverseNode3D) => UniverseNode3D
): { updated: UniverseNode3D[]; matched: UniverseNode3D | null } {
  if (depthIdx >= depthPath.length) {
    return { updated: nodes, matched: null };
  }
  const targetId = depthPath[depthIdx];
  let matched: UniverseNode3D | null = null;
  const updated = nodes.map((node) => {
    if (node.id !== targetId) {
      return node;
    }
    if (depthIdx === depthPath.length - 1) {
      const nextNode = updater(node);
      matched = nextNode;
      return nextNode;
    }
    const children = node.children ?? [];
    const sub = mutateNodeInTree(children, depthPath, depthIdx + 1, updater);
    if (sub.matched) {
      matched = sub.matched;
      return {
        ...node,
        children: sub.updated,
      };
    }
    return node;
  });
  return { updated, matched };
}

export function createVoidGenesisState(): UniverseWorldState {
  const originChildren: UniverseNode3D[] = [
    makeNestedParticleTree(
      "void-membrane-seed",
      "膜边界 · 最小感知阈值",
      "data",
      "定义输入熵清洗与无信任上下文隔离边界",
      sphericalPosition(0, 3, 145, 0.2),
      20,
      "origin-singularity",
      2,
      false
    ),
    makeNestedParticleTree(
      "void-plasmid-seed",
      "原核质粒 · 自主微工具胚胎",
      "skill",
      "等待目标注入以折叠出第一枚确定性功能酶",
      sphericalPosition(1, 3, 145, 0.2),
      21,
      "origin-singularity",
      2,
      false
    ),
    makeNestedParticleTree(
      "void-memory-seed",
      "环状基因 · 因果记忆环",
      "memory",
      "记录每一次探索跃迁与不可逆状态指纹",
      sphericalPosition(2, 3, 145, 0.2),
      19,
      "origin-singularity",
      2,
      false
    ),
  ];

  const singularity: UniverseNode3D = {
    id: "origin-singularity",
    label: "奇点",
    subtitle: "输入任意目标即可由此裂变出三维认知星系，或双击跃迁进奇点内腔",
    kind: "origin",
    position: { x: 0, y: 0, z: 0 },
    radius: 34,
    discovered: true,
    pulseIntensity: 0.95,
    orbitSpeed: 0.14,
    parentId: null,
    children: originChildren,
    childEdges: buildGalaxyEdges(originChildren, [], "synapse", "origin-inner"),
    meta: {
      phase: "GENESIS",
      seedKind: "void",
    },
  };

  return {
    seed: "void",
    title: "虚无奇点",
    depthPath: [],
    rootNodes: [singularity],
    rootEdges: [],
    bacteria: [
      {
        id: "bac-genesis-alpha",
        name: "初号菌 α",
        position: { x: -92, y: 26, z: 48 },
        velocity: { x: 0.85, y: -0.22, z: -0.35 },
        targetNodeId: "origin-singularity",
        mood: "curious",
        hue: BACTERIUM_HUES[0],
        isBaby: false,
        trail: [
          { x: -120, y: 36, z: 62 },
          { x: -106, y: 31, z: 55 },
          { x: -92, y: 26, z: 48 },
        ],
        thought: "刚从纯黑虚无中苏醒……正在环绕探测第一枚坐标奇点。",
        nextHint: "在下方输入任意探索指令，或点击「自主探索一跳」让小菌分裂织网。",
      },
    ],
    discoveriesCount: 1,
    lastNarrative: "奇点已苏醒，初号菌正在环绕中心。",
    nextNarrative: "输入任何目标或构想，从虚无生长三维星系。",
  };
}

export function resolveUniverseLevel(
  world: UniverseWorldState,
  depthPath: string[]
): {
  activeNodes: UniverseNode3D[];
  activeEdges: UniverseEdge3D[];
  breadcrumbs: Array<{ id: string; label: string }>;
  parentNode: UniverseNode3D | null;
} {
  if (!depthPath || depthPath.length === 0) {
    const activeEdges =
      world.rootEdges.length > 0 || world.rootNodes.length <= 1
        ? world.rootEdges
        : buildGalaxyEdges(world.rootNodes, [], "synapse", "root-auto");
    return {
      activeNodes: world.rootNodes,
      activeEdges,
      breadcrumbs: [],
      parentNode: null,
    };
  }

  let currentNodes = world.rootNodes;
  let parentNode: UniverseNode3D | null = null;
  const breadcrumbs: Array<{ id: string; label: string }> = [];

  for (const segId of depthPath) {
    const found = currentNodes.find((n) => n.id === segId);
    if (!found) {
      break;
    }
    breadcrumbs.push({ id: found.id, label: found.label });
    parentNode = found;
    currentNodes = found.children ?? [];
  }

  if (!parentNode) {
    return {
      activeNodes: world.rootNodes,
      activeEdges: world.rootEdges,
      breadcrumbs: [],
      parentNode: null,
    };
  }

  const activeNodes = parentNode.children ?? [];
  const activeEdges = buildGalaxyEdges(
    activeNodes,
    parentNode.childEdges ?? [],
    "lineage",
    `lvl-${parentNode.id}`
  );

  return {
    activeNodes,
    activeEdges,
    breadcrumbs,
    parentNode,
  };
}

export function appendChildNodesAtPath(
  world: UniverseWorldState,
  depthPath: string[],
  prompt: string
): UniverseWorldState {
  const { shortTopic, cleanPrompt } = summarizePromptTopic(prompt);
  const seedNum = world.discoveriesCount * 131 + hashText(cleanPrompt);

  if (!depthPath || depthPath.length === 0) {
    const newNodes = buildPromptDiscoveryNodes(
      cleanPrompt,
      world.rootNodes,
      null,
      seedNum
    );
    const anchor = world.rootNodes[world.rootNodes.length - 1] ?? null;
    const nextRootNodes = [...world.rootNodes, ...newNodes];
    const extraEdges: UniverseEdge3D[] = [];
    for (let i = 0; i < newNodes.length; i += 1) {
      const curr = newNodes[i];
      if (anchor) {
        extraEdges.push({
          id: `edge-spawn-${anchor.id}-${curr.id}`,
          from: anchor.id,
          to: curr.id,
          kind: curr.kind === "skill" ? "dependency" : "synapse",
          active: true,
        });
      }
      if (i > 0) {
        extraEdges.push({
          id: `edge-sib-${newNodes[i - 1].id}-${curr.id}`,
          from: newNodes[i - 1].id,
          to: curr.id,
          kind: "lineage",
          active: true,
        });
      }
    }

    const nextRootEdges = buildGalaxyEdges(
      nextRootNodes,
      [...world.rootEdges, ...extraEdges],
      "synapse",
      "root-spawn"
    );

    const leadTarget = newNodes[0] ?? null;
    const thought = `围绕「${shortTopic}」成功孵育 ${newNodes.length} 颗三维新星球。`;
    const nextHint = `可点击「${leadTarget?.label ?? shortTopic}」深入内部，或继续追问扩散。`;
    let nextBacteria = retargetBacteria(
      world.bacteria,
      leadTarget,
      "working",
      thought,
      nextHint
    );
    if (nextBacteria.length < MAX_BACTERIA) {
      nextBacteria = spawnBabyBacterium(
        nextBacteria,
        newNodes[1] ?? leadTarget,
        `为协同探索「${shortTopic}」完成一次有丝分裂！`,
        `正在前往「${(newNodes[1] ?? leadTarget)?.label ?? shortTopic}」采集信号。`
      );
    }

    return {
      ...world,
      rootNodes: nextRootNodes,
      rootEdges: nextRootEdges,
      bacteria: nextBacteria,
      discoveriesCount: world.discoveriesCount + newNodes.length,
      lastNarrative: thought,
      nextNarrative: nextHint,
    };
  }

  let newlyCreated: UniverseNode3D[] = [];
  let targetParentLabel = shortTopic;

  const { updated, matched } = mutateNodeInTree(
    world.rootNodes,
    depthPath,
    0,
    (target) => {
      targetParentLabel = target.label;
      const existing = target.children ?? [];
      const spawned = buildPromptDiscoveryNodes(
        cleanPrompt,
        existing,
        target.id,
        seedNum
      );
      newlyCreated = spawned;
      const nextChildren = [...existing, ...spawned];
      const anchorChild = existing[0] ?? null;
      const newEdges: UniverseEdge3D[] = [];
      for (let i = 0; i < spawned.length; i += 1) {
        const curr = spawned[i];
        if (anchorChild) {
          newEdges.push({
            id: `edge-in-${anchorChild.id}-${curr.id}`,
            from: anchorChild.id,
            to: curr.id,
            kind: "synapse",
            active: true,
          });
        }
        if (i > 0) {
          newEdges.push({
            id: `edge-in-sib-${spawned[i - 1].id}-${curr.id}`,
            from: spawned[i - 1].id,
            to: curr.id,
            kind: "lineage",
            active: true,
          });
        }
      }
      const nextChildEdges = buildGalaxyEdges(
        nextChildren,
        [...(target.childEdges ?? []), ...newEdges],
        "lineage",
        `in-${target.id}`
      );
      return {
        ...target,
        discovered: true,
        pulseIntensity: Math.max(target.pulseIntensity, 0.9),
        children: nextChildren,
        childEdges: nextChildEdges,
      };
    }
  );

  if (!matched) {
    return appendChildNodesAtPath(world, depthPath.slice(0, -1), cleanPrompt);
  }

  const leadTarget = newlyCreated[0] ?? null;
  const thought = `已在「${targetParentLabel}」内腔长出 ${newlyCreated.length} 枚「${shortTopic}」子微粒。`;
  const nextHint = `继续双击任意新微粒可无限向下钻取，或回到上一层串联全局。`;
  let nextBacteria = retargetBacteria(
    world.bacteria,
    leadTarget,
    "working",
    thought,
    nextHint
  );
  if (nextBacteria.length < MAX_BACTERIA) {
    nextBacteria = spawnBabyBacterium(
      nextBacteria,
      newlyCreated[1] ?? leadTarget,
      `深层探测分裂！协同标注「${targetParentLabel}」内部节点。`,
      nextHint
    );
  }

  return {
    ...world,
    rootNodes: updated,
    bacteria: nextBacteria,
    discoveriesCount: world.discoveriesCount + newlyCreated.length,
    lastNarrative: thought,
    nextNarrative: nextHint,
  };
}

export function spawnDiscoveryFromPrompt(
  world: UniverseWorldState,
  prompt: string
): UniverseWorldState {
  return appendChildNodesAtPath(world, world.depthPath, prompt);
}

export function triggerMitosisExploreStep(
  world: UniverseWorldState
): UniverseWorldState {
  const current = resolveUniverseLevel(world, world.depthPath);
  const undiscovered = findFirstUndiscovered(current.activeNodes);

  if (undiscovered) {
    const litId = undiscovered.id;
    let nextRootNodes = world.rootNodes;
    let nextRootEdges = world.rootEdges;

    if (world.depthPath.length === 0) {
      nextRootNodes = world.rootNodes.map((n) =>
        n.id === litId ? { ...n, discovered: true, pulseIntensity: 0.96 } : n
      );
      nextRootEdges = world.rootEdges.map((e) =>
        e.from === litId || e.to === litId ? { ...e, active: true } : e
      );
    } else {
      const { updated } = mutateNodeInTree(
        world.rootNodes,
        world.depthPath,
        0,
        (parent) => ({
          ...parent,
          children: (parent.children ?? []).map((c) =>
            c.id === litId ? { ...c, discovered: true, pulseIntensity: 0.96 } : c
          ),
          childEdges: (parent.childEdges ?? []).map((e) =>
            e.from === litId || e.to === litId ? { ...e, active: true } : e
          ),
        })
      );
      nextRootNodes = updated;
    }

    const thought = `趋化跃迁命中未点亮天体「${undiscovered.label}」，已激活局部突触连线。`;
    const nextHint = `可选中「${undiscovered.label}」查看详情或双击钻入其内部微粒。`;
    let nextBacteria = retargetBacteria(
      world.bacteria,
      { ...undiscovered, discovered: true },
      "happy",
      thought,
      nextHint
    );
    if (nextBacteria.length < MAX_BACTERIA) {
      nextBacteria = spawnBabyBacterium(
        nextBacteria,
        undiscovered,
        `探索菌完成有丝分裂，分头向周围未知象限扩散！`,
        nextHint
      );
    }

    return {
      ...world,
      rootNodes: nextRootNodes,
      rootEdges: nextRootEdges,
      bacteria: nextBacteria,
      discoveriesCount: world.discoveriesCount + 1,
      lastNarrative: thought,
      nextNarrative: nextHint,
    };
  }

  const exploreStep = world.discoveriesCount + 1;
  const probeThemes: Array<{ label: string; kind: PlanetKind; sub: string }> = [
    {
      label: `记忆微粒 #${exploreStep}`,
      kind: "memory",
      sub: "细菌自主趋化窜探发现的新兴经验坐标",
    },
    {
      label: `质粒雏形 #${exploreStep}`,
      kind: "skill",
      sub: "在空白方位凝结的自适应计算质粒雏形",
    },
    {
      label: `虫洞通道 #${exploreStep}`,
      kind: "wormhole",
      sub: "连接未知知识孤岛的高通量通道",
    },
    {
      label: `事实矿脉 #${exploreStep}`,
      kind: "data",
      sub: "从长尾上下文里嗅探出的潜在关键事实切片",
    },
  ];
  const chosen = probeThemes[exploreStep % probeThemes.length];
  const parentId = current.parentNode?.id ?? null;
  const newNode = makeNestedParticleTree(
    `auto-scout-${exploreStep}-${hashText(chosen.label).toString(36).slice(0, 4)}`,
    chosen.label,
    chosen.kind,
    chosen.sub,
    quadrantPosition(
      current.activeNodes.length + exploreStep,
      parentId ? 150 : 185,
      exploreStep * 73
    ),
    20,
    parentId,
    2,
    true
  );

  let nextRootNodes = world.rootNodes;
  let nextRootEdges = world.rootEdges;

  if (world.depthPath.length === 0) {
    const anchor = world.rootNodes[world.rootNodes.length - 1] ?? null;
    nextRootNodes = [...world.rootNodes, newNode];
    const link: UniverseEdge3D[] = anchor
      ? [
          {
            id: `edge-auto-${anchor.id}-${newNode.id}`,
            from: anchor.id,
            to: newNode.id,
            kind: chosen.kind === "wormhole" ? "wormhole" : "synapse",
            active: true,
          },
        ]
      : [];
    nextRootEdges = buildGalaxyEdges(
      nextRootNodes,
      [...world.rootEdges, ...link],
      "synapse",
      "root-explore"
    );
  } else {
    const { updated } = mutateNodeInTree(
      world.rootNodes,
      world.depthPath,
      0,
      (parent) => {
        const existing = parent.children ?? [];
        const anchor = existing[existing.length - 1] ?? null;
        const nextChildren = [...existing, newNode];
        const link: UniverseEdge3D[] = anchor
          ? [
              {
                id: `edge-auto-in-${anchor.id}-${newNode.id}`,
                from: anchor.id,
                to: newNode.id,
                kind: "lineage",
                active: true,
              },
            ]
          : [];
        return {
          ...parent,
          children: nextChildren,
          childEdges: buildGalaxyEdges(
            nextChildren,
            [...(parent.childEdges ?? []), ...link],
            "lineage",
            `auto-${parent.id}`
          ),
        };
      }
    );
    nextRootNodes = updated;
  }

  const thought = `自主窜探在未知象限点亮了「${newNode.label}」。`;
  const nextHint = `点击「${newNode.label}」查看或输入指令在其内部继续裂变。`;
  let nextBacteria = retargetBacteria(
    world.bacteria,
    newNode,
    "curious",
    thought,
    nextHint
  );
  if (nextBacteria.length < MAX_BACTERIA) {
    nextBacteria = spawnBabyBacterium(
      nextBacteria,
      newNode,
      `发现新坐标！原核菌分裂出新生幼菌共同织网。`,
      nextHint
    );
  }

  return {
    ...world,
    rootNodes: nextRootNodes,
    rootEdges: nextRootEdges,
    bacteria: nextBacteria,
    discoveriesCount: world.discoveriesCount + 1,
    lastNarrative: thought,
    nextNarrative: nextHint,
  };
}

function buildBallDeepChildren(
  ball: CapabilityBall,
  parentId: string,
  allowRedline: boolean
): UniverseNode3D[] {
  const safeKind: PlanetKind =
    ball.ball_type === "SKILL"
      ? "skill"
      : ball.ball_type === "AUTHORITY"
        ? "authority"
        : ball.ball_type === "REDLINE" && allowRedline
          ? "redline"
          : "data";

  const domainTags = Array.isArray(ball.domain_tags) && ball.domain_tags.length > 0
    ? ball.domain_tags
    : ["通用域"];

  const l2Nodes: UniverseNode3D[] = [
    {
      id: `${parentId}__content`,
      label: "规则正文与约束摘要",
      subtitle: String(ball.content || ball.title || ball.ball_id || "能力详情").slice(0, 72),
      kind: safeKind === "redline" ? "redline" : "data",
      position: sphericalPosition(0, 3, 132, 0.3),
      radius: 17,
      discovered: true,
      pulseIntensity: 0.75,
      parentId,
      meta: {
        version: ball.version ?? 1,
        status: ball.status ?? "ACTIVE",
        sensitivity: ball.sensitivity_level ?? 1,
      },
      children: [
        {
          id: `${parentId}__content__hash`,
          label: "WORM 溯源指纹",
          subtitle: ball.source_hash
            ? `指纹 ${ball.source_hash.slice(0, 16)}`
            : "原生注册能力快照指纹",
          kind: "memory",
          position: sphericalPosition(0, 2, 118, 0.5),
          radius: 14,
          discovered: true,
          pulseIntensity: 0.7,
          parentId: `${parentId}__content`,
        },
        {
          id: `${parentId}__content__scope`,
          label: `敏感等级 L${ball.sensitivity_level ?? 1}`,
          subtitle: `业务分类：${ball.business_category || ball.type_label || ball.ball_type}`,
          kind: "authority",
          position: sphericalPosition(1, 2, 118, 0.5),
          radius: 14,
          discovered: true,
          pulseIntensity: 0.7,
          parentId: `${parentId}__content`,
        },
      ],
    },
    {
      id: `${parentId}__tags`,
      label: `领域标签 (${domainTags.length})`,
      subtitle: domainTags.join(" / "),
      kind: "memory",
      position: sphericalPosition(1, 3, 132, 0.3),
      radius: 16,
      discovered: true,
      pulseIntensity: 0.68,
      parentId,
      children: domainTags.slice(0, 4).map((tag, idx) => ({
        id: `${parentId}__tag_${idx}`,
        label: `标签 · ${tag}`,
        subtitle: `用于菌群趋化路由匹配的领域标识`,
        kind: "data" as PlanetKind,
        position: sphericalPosition(idx, Math.min(4, domainTags.length), 115, 0.2),
        radius: 13,
        discovered: true,
        pulseIntensity: 0.65,
        parentId: `${parentId}__tags`,
      })),
    },
    {
      id: `${parentId}__telemetry`,
      label: `调用频次 · ${ball.usage_count ?? 0} 次`,
      subtitle: ball.quick_use_prompt || `版本 v${ball.version ?? 1} · 状态 ${ball.status ?? "ACTIVE"}`,
      kind: safeKind === "skill" ? "skill" : "wormhole",
      position: sphericalPosition(2, 3, 132, 0.3),
      radius: 15,
      discovered: true,
      pulseIntensity: 0.72,
      parentId,
      children: [
        {
          id: `${parentId}__telemetry__lifecycle`,
          label: ball.is_bloated ? "待拆分瘦身信号" : "健康态稳定运行",
          subtitle: "受 CRISPRGuard 与生命周期健康探针持续监控",
          kind: "memory",
          position: { x: 0, y: 24, z: 68 },
          radius: 13,
          discovered: true,
          pulseIntensity: 0.7,
          parentId: `${parentId}__telemetry`,
        },
      ],
    },
  ];

  for (const child of l2Nodes) {
    if (child.children && child.children.length > 1) {
      child.childEdges = buildGalaxyEdges(child.children, [], "lineage", `${child.id}-e`);
    }
  }
  return l2Nodes;
}

function buildPlasmidNode(
  plasmid: UniversePlasmidItem,
  pos: Vec3,
  parentId: string | null
): UniverseNode3D {
  const ver = plasmid.verification;
  const passedText = ver
    ? `黄金样本 ${ver.golden_passed}/${ver.golden_total} · 对抗 ${ver.adversarial_passed}/${ver.adversarial_total}`
    : `版本 v${plasmid.version} · 可洁净室独立试跑`;

  const nodeId = `plasmid-${plasmid.plasmid_id}`;
  const reqKeys = plasmid.data_requirements
    ? Object.keys(plasmid.data_requirements)
    : [];

  const l1Contract: UniverseNode3D = {
    id: `${nodeId}__contract`,
    label: "洁净室 I/O 契约",
    subtitle: `SKILL.md 行数 ${plasmid.skill_md_lines ?? "<150"}（无信任隔离）`,
    kind: "data",
    position: sphericalPosition(0, 3, 132, 0.4),
    radius: 17,
    discovered: true,
    pulseIntensity: 0.8,
    parentId: nodeId,
    children: [
      {
        id: `${nodeId}__contract__sandbox`,
        label: "AST 零副作用守卫",
        subtitle: "禁止网络、文件系统与越权反射调用",
        kind: "authority",
        position: sphericalPosition(0, 2, 114, 0.2),
        radius: 14,
        discovered: true,
        pulseIntensity: 0.78,
        parentId: `${nodeId}__contract`,
        children: [
          {
            id: `${nodeId}__contract__sandbox__ast`,
            label: "静态导入白名单检查",
            subtitle: "仅允许纯算术、Decimal、JSON 等白名单模块",
            kind: "memory",
            position: { x: 0, y: 16, z: 72 },
            radius: 12,
            discovered: true,
            pulseIntensity: 0.72,
            parentId: `${nodeId}__contract__sandbox`,
          },
        ],
      },
      {
        id: `${nodeId}__contract__req`,
        label: reqKeys.length > 0 ? `上下文依赖 (${reqKeys.length})` : "纯函数零上下文依赖",
        subtitle: reqKeys.length > 0 ? reqKeys.join(", ") : "仅依赖输入 payload 与只读视图",
        kind: "data",
        position: sphericalPosition(1, 2, 114, 0.2),
        radius: 13,
        discovered: true,
        pulseIntensity: 0.7,
        parentId: `${nodeId}__contract`,
        children: [
          {
            id: `${nodeId}__contract__req__view`,
            label: "只读视图隔离锚点",
            subtitle: "禁止写入业务主库与越权读取敏感字段",
            kind: "data",
            position: { x: 0, y: -16, z: 72 },
            radius: 12,
            discovered: true,
            pulseIntensity: 0.7,
            parentId: `${nodeId}__contract__req`,
          },
        ],
      },
    ],
  };

  const l1Golden: UniverseNode3D = {
    id: `${nodeId}__golden`,
    label: ver ? `验证矩阵 (${ver.passed ? "全过" : "待查"})` : "黄金与对抗测试包",
    subtitle: passedText,
    kind: "memory",
    position: sphericalPosition(1, 3, 132, 0.4),
    radius: 17,
    discovered: true,
    pulseIntensity: 0.82,
    parentId: nodeId,
    children: [
      {
        id: `${nodeId}__golden__g`,
        label: `正向黄金用例 ${ver?.golden_passed ?? 1}/${ver?.golden_total ?? 1}`,
        subtitle: "验证核心数学核算与契约产出完全匹配",
        kind: "skill",
        position: sphericalPosition(0, 2, 114, 0.6),
        radius: 14,
        discovered: true,
        pulseIntensity: 0.8,
        parentId: `${nodeId}__golden`,
        children: [
          {
            id: `${nodeId}__golden__g__vec`,
            label: "golden.json 基准向量",
            subtitle: "用于零退化回归基线对比",
            kind: "data",
            position: { x: 0, y: 16, z: 72 },
            radius: 12,
            discovered: true,
            pulseIntensity: 0.74,
            parentId: `${nodeId}__golden__g`,
          },
        ],
      },
      {
        id: `${nodeId}__golden__adv`,
        label: `对抗穿刺用例 ${ver?.adversarial_passed ?? 1}/${ver?.adversarial_total ?? 1}`,
        subtitle: "验证极性反转、边界越权与空值拦截",
        kind: "authority",
        position: sphericalPosition(1, 2, 114, 0.6),
        radius: 14,
        discovered: true,
        pulseIntensity: 0.8,
        parentId: `${nodeId}__golden`,
        children: [
          {
            id: `${nodeId}__golden__adv__vec`,
            label: "adversarial.json 穿刺向量",
            subtitle: "防止规则极性误判与畸形参数穿透",
            kind: "memory",
            position: { x: 0, y: -16, z: 72 },
            radius: 12,
            discovered: true,
            pulseIntensity: 0.74,
            parentId: `${nodeId}__golden__adv`,
          },
        ],
      },
    ],
  };

  const l1Enzyme: UniverseNode3D = {
    id: `${nodeId}__enzyme`,
    label: "cleanroom-enzyme-mcp 入口",
    subtitle: `质粒 ID：${plasmid.plasmid_id}`,
    kind: "wormhole",
    position: sphericalPosition(2, 3, 132, 0.4),
    radius: 16,
    discovered: true,
    pulseIntensity: 0.78,
    parentId: nodeId,
    children: [
      {
        id: `${nodeId}__enzyme__exec`,
        label: "run_enzyme 隔离进程",
        subtitle: "单次执行超时熔断与结果签名封装",
        kind: "skill",
        position: { x: 0, y: 20, z: 80 },
        radius: 14,
        discovered: true,
        pulseIntensity: 0.8,
        parentId: `${nodeId}__enzyme`,
        children: [
          {
            id: `${nodeId}__enzyme__exec__seal`,
            label: "结果确定性摘要",
            subtitle: "每次试跑均附带结构化回执便于审计",
            kind: "memory",
            position: { x: 0, y: 12, z: 68 },
            radius: 12,
            discovered: true,
            pulseIntensity: 0.74,
            parentId: `${nodeId}__enzyme__exec`,
          },
        ],
      },
    ],
  };

  for (const c of [l1Contract, l1Golden, l1Enzyme]) {
    if (c.children && c.children.length > 1) {
      c.childEdges = buildGalaxyEdges(c.children, [], "dependency", `${c.id}-e`);
    }
  }

  return {
    id: nodeId,
    label: plasmid.title || plasmid.plasmid_id,
    subtitle: `${plasmid.scope === "enterprise" ? "企业质粒" : "内核质粒"} · ${passedText}`,
    kind: "skill",
    position: pos,
    radius: 22,
    discovered: true,
    pulseIntensity: ver?.passed === false ? 0.65 : 0.88,
    orbitSpeed: 0.28,
    parentId,
    plasmidId: plasmid.plasmid_id,
    meta: {
      plasmidId: plasmid.plasmid_id,
      version: plasmid.version || "1.0.0",
      scope: plasmid.scope || "builtin",
      verified: Boolean(ver?.passed ?? true),
    },
    children: [l1Contract, l1Golden, l1Enzyme],
    childEdges: buildGalaxyEdges([l1Contract, l1Golden, l1Enzyme], [], "dependency", `${nodeId}-e`),
  };
}

function buildMcpWormholeNode(
  serverName: string,
  tools: string[],
  pos: Vec3,
  discovered: boolean
): UniverseNode3D {
  const nodeId = `mcp-${serverName}`;
  const toolChildren: UniverseNode3D[] = tools.map((toolName, idx) => {
    const toolId = `${nodeId}__${toolName}`;
    const l2Gate: UniverseNode3D = {
      id: `${toolId}__identity`,
      label: "CallerIdentity 不可伪造门禁",
      subtitle: "网关剥离 spoofable identity keys 并强制注入鉴权身份",
      kind: "authority",
      position: sphericalPosition(0, 2, 116, 0.25),
      radius: 14,
      discovered,
      pulseIntensity: 0.78,
      parentId: toolId,
      children: [
        {
          id: `${toolId}__identity__cap`,
          label: "64KB 上下文与 HMAC 校验",
          subtitle: "阻断跨 MCP 隐式编排与超限载荷注入",
          kind: "memory",
          position: { x: 0, y: 18, z: 75 },
          radius: 12,
          discovered,
          pulseIntensity: 0.72,
          parentId: `${toolId}__identity`,
        },
      ],
    };
    const l2Schema: UniverseNode3D = {
      id: `${toolId}__audit`,
      label: "WORM 审计与盲区剥离",
      subtitle: "敏感字段剥离后写入不可篡改因果链",
      kind: "data",
      position: sphericalPosition(1, 2, 116, 0.25),
      radius: 14,
      discovered,
      pulseIntensity: 0.74,
      parentId: toolId,
      children: [
        {
          id: `${toolId}__audit__hash`,
          label: "调用指纹存证",
          subtitle: `${serverName}.${toolName} 原子执行轨迹`,
          kind: "memory",
          position: { x: 0, y: -18, z: 75 },
          radius: 12,
          discovered,
          pulseIntensity: 0.7,
          parentId: `${toolId}__audit`,
        },
      ],
    };

    return {
      id: toolId,
      label: toolName,
      subtitle: `MCP 工具端口 · ${serverName}`,
      kind: "skill" as PlanetKind,
      position: sphericalPosition(idx, tools.length, 140, 0.35),
      radius: 17,
      discovered,
      pulseIntensity: 0.8,
      parentId: nodeId,
      children: [l2Gate, l2Schema],
      childEdges: buildGalaxyEdges([l2Gate, l2Schema], [], "wormhole", `${toolId}-e`),
    };
  });

  return {
    id: nodeId,
    label: serverName,
    subtitle: `MCP 虫洞网关 · ${tools.length} 个受控菌毛端口`,
    kind: "wormhole",
    position: pos,
    radius: 23,
    discovered,
    pulseIntensity: discovered ? 0.85 : 0.5,
    orbitSpeed: 0.19,
    parentId: null,
    meta: {
      mcpServer: serverName,
      toolsCount: tools.length,
    },
    children: toolChildren,
    childEdges: buildGalaxyEdges(toolChildren, [], "wormhole", `${nodeId}-e`),
  };
}

export function buildEnterpriseGalaxyFromLive(params: {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  overview: UnifiedOverviewPayload | any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  prokaryoteStatus: ProkaryoteStatusPayload | any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  plasmids: Array<UniversePlasmidItem | any>;
  mcpServers: Record<string, string[]>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  custody: CustodyOverviewPayload | any;
  isBoss: boolean;
}): UniverseWorldState {
  const overview = params.overview ?? null;
  const pk = params.prokaryoteStatus ?? null;
  const custody = params.custody ?? null;
  const allowRedline = params.isBoss === true;

  const vaultIntact = overview?.vault_health?.intact ?? true;
  const vaultRecords = overview?.vault_health?.total_records ?? 0;
  const atpFree = pk?.ledger?.free ?? "100";
  const atpLimit = pk?.ledger?.limit ?? "100";
  const atpFrozen = Boolean(pk?.ledger?.frozen);
  const tupleEntries = Object.entries(pk?.tuples ?? {});

  // 1. Central enterprise core with 3 nested layers (root -> L1 -> L2 -> L3)
  const coreChildren: UniverseNode3D[] = [
    makeNestedParticleTree(
      "enterprise-core__atp",
      `ATP 能量账本 (${atpFree}/${atpLimit})`,
      atpFrozen ? "authority" : "memory",
      atpFrozen ? "警告：E13 账本已锁定等待人工裁决" : "三阶段预留/清算能量守恒账本",
      sphericalPosition(0, 3, 145, 0.15),
      21,
      "enterprise-core",
      2,
      true
    ),
    makeNestedParticleTree(
      "enterprise-core__worm",
      `WORM 审计主链 (${vaultRecords} 条)`,
      "data",
      vaultIntact ? "链式哈希校验完好无篡改" : "检测到链式指纹异常，请立即核查",
      sphericalPosition(1, 3, 145, 0.15),
      21,
      "enterprise-core",
      2,
      true
    ),
    makeNestedParticleTree(
      "enterprise-core__tuples",
      `信息素元组池 (${tupleEntries.length})`,
      "galaxy",
      `唤醒队列 ${pk?.wakeup_queue_len ?? 0} · 外部入库文档 ${pk?.ingested_docs_count ?? 0}`,
      sphericalPosition(2, 3, 145, 0.15),
      20,
      "enterprise-core",
      2,
      true
    ),
  ];

  const coreNode: UniverseNode3D = {
    id: "enterprise-core",
    label: "企业神经核心 · 原核母星",
    subtitle: `${overview?.current_user?.name ?? "当前节点"} (${overview?.current_user?.title ?? overview?.role_view ?? "实时生态"}) · ATP ${atpFree}/${atpLimit}`,
    kind: "origin",
    position: { x: 0, y: 0, z: 0 },
    radius: 34,
    discovered: true,
    pulseIntensity: atpFrozen ? 1.0 : 0.9,
    orbitSpeed: 0.12,
    parentId: null,
    meta: {
      vaultIntact,
      vaultRecords,
      atpFree,
      atpFrozen,
      roleView: overview?.role_view ?? "employee",
    },
    children: coreChildren,
    childEdges: buildGalaxyEdges(coreChildren, [], "synapse", "core-e"),
  };

  // 2. Collect real balls (STRICTLY stripping REDLINE when isBoss !== true)
  const rawBalls: CapabilityBall[] = [];
  const seenBallIds = new Set<string>();
  const pushBalls = (list?: CapabilityBall[]) => {
    if (!Array.isArray(list)) return;
    for (const ball of list) {
      if (!ball || !ball.ball_id || seenBallIds.has(ball.ball_id)) continue;
      if (!allowRedline && String(ball.ball_type).toUpperCase() === "REDLINE") {
        continue;
      }
      seenBallIds.add(ball.ball_id);
      rawBalls.push(ball);
    }
  };
  pushBalls(overview?.all_balls);
  pushBalls(overview?.accessible_balls);
  pushBalls(custody?.mounted_balls);
  pushBalls(custody?.requestable_balls);
  pushBalls(custody?.managed_balls);

  const ballById = new Map<string, CapabilityBall>(rawBalls.map((b) => [b.ball_id, b]));

  // 3. Real Slots (filtering out SLOT_STANDBY_*)
  const slotCandidates: UnitSlot[] = [];
  const seenSlotIds = new Set<string>();
  const addSlot = (s?: UnitSlot) => {
    if (!s || !s.slot_id || s.slot_id.startsWith("SLOT_STANDBY_")) return;
    if (seenSlotIds.has(s.slot_id)) return;
    seenSlotIds.add(s.slot_id);
    slotCandidates.push(s);
  };
  if (Array.isArray(overview?.all_slots)) {
    for (const s of overview.all_slots) addSlot(s);
  }
  addSlot(overview?.my_slot);

  const allTickets = [
    ...(overview?.tickets ?? []),
    ...(overview?.team_tickets ?? []),
    ...(overview?.my_tickets ?? []),
  ];

  const slotNodes: UniverseNode3D[] = slotCandidates.map((slot, idx) => {
    const slotNodeId = `slot-${slot.slot_id}`;
    const mountedIds = Array.isArray(slot.ball_ids) ? slot.ball_ids : [];
    const mountedBalls = mountedIds
      .map((bid) => ballById.get(bid))
      .filter((b): b is CapabilityBall => Boolean(b))
      .filter((b) => allowRedline || String(b.ball_type).toUpperCase() !== "REDLINE");

    const slotTickets = allTickets.filter((t) => t.slot_id === slot.slot_id);
    const slotChildren: UniverseNode3D[] = [];

    mountedBalls.slice(0, 8).forEach((ball, bIdx) => {
      const childId = `${slotNodeId}__ball_${ball.ball_id}`;
      const childKind: PlanetKind =
        ball.ball_type === "SKILL"
          ? "skill"
          : ball.ball_type === "AUTHORITY"
            ? "authority"
            : ball.ball_type === "REDLINE" && allowRedline
              ? "redline"
              : "data";

      slotChildren.push({
        id: childId,
        label: ball.title || ball.ball_id,
        subtitle: `${ball.type_label || ball.ball_type} · ${String(ball.content || ball.title || ball.ball_id).slice(0, 56)}`,
        kind: childKind,
        position: sphericalPosition(bIdx, Math.max(3, Math.min(8, mountedBalls.length) + slotTickets.length), 140, 0.25),
        radius: 18,
        discovered: true,
        pulseIntensity: 0.78,
        parentId: slotNodeId,
        slotId: slot.slot_id,
        meta: {
          ballId: ball.ball_id,
          ballType: ball.ball_type,
        },
        children: buildBallDeepChildren(ball, childId, allowRedline),
      });
    });

    slotTickets.slice(0, 3).forEach((ticket, tIdx) => {
      const tId = `${slotNodeId}__ticket_${ticket.ticket_id || tIdx}`;
      slotChildren.push(
        makeNestedParticleTree(
          tId,
          `工单 · ${String(ticket.summary || ticket.ticket_id || "工单").slice(0, 18)}`,
          "memory",
          `状态 ${ticket.status || "OPEN"} · 发起人 ${ticket.initiator_id || "系统"}`,
          sphericalPosition(
            mountedBalls.length + tIdx,
            Math.max(3, mountedBalls.length + slotTickets.length),
            140,
            0.25
          ),
          16,
          slotNodeId,
          2,
          true
        )
      );
    });

    if (slotChildren.length === 0) {
      slotChildren.push(
        makeNestedParticleTree(
          `${slotNodeId}__ready`,
          `${slot.slot_name || slot.slot_id} · 细胞就绪态`,
          "memory",
          `所属部门 ${slot.department || "核心业务单元"} · 占用类型 ${slot.occupant_type || "AGENT"}`,
          { x: 95, y: 24, z: 65 },
          17,
          slotNodeId,
          2,
          true
        )
      );
    }

    for (const c of slotChildren) {
      if (c.children && c.children.length > 1 && !c.childEdges) {
        c.childEdges = buildGalaxyEdges(c.children, [], "lineage", `${c.id}-e`);
      }
    }

    return {
      id: slotNodeId,
      label: slot.slot_name || slot.slot_id,
      subtitle: `${slot.department || "未分组部门"} · ${slot.occupant_type || "AGENT"} · ${mountedBalls.length} 能力球`,
      kind: "slot",
      position: sphericalPosition(idx, Math.max(1, slotCandidates.length), 132, 0.4, 0.55),
      radius: 25,
      discovered: true,
      pulseIntensity: 0.85,
      orbitSpeed: 0.22,
      parentId: "enterprise-core",
      slotId: slot.slot_id,
      meta: {
        slotId: slot.slot_id,
        department: slot.department || "",
        occupantType: slot.occupant_type || "AGENT",
        mountedCount: mountedBalls.length,
      },
      children: slotChildren,
      childEdges: buildGalaxyEdges(slotChildren, [], "synapse", `${slotNodeId}-e`),
    };
  });

  // 4. Data asset planets (`kind: "data"`)
  const dataBalls = rawBalls.filter((b) => String(b.ball_type).toUpperCase() === "DATA");
  const featuredData = dataBalls.slice(0, 4);
  const dataNodes: UniverseNode3D[] = featuredData.map((ball, idx) => {
    const id = `data-${ball.ball_id}`;
    const children = buildBallDeepChildren(ball, id, allowRedline);
    return {
      id,
      label: ball.title || ball.ball_id,
      subtitle: `资料星 · ${ball.business_category || ball.domain_tags?.join("/") || "企业事实切片"}`,
      kind: "data",
      position: sphericalPosition(idx, Math.max(4, featuredData.length), 196, 1.15, 0.65),
      radius: 21,
      discovered: true,
      pulseIntensity: 0.78,
      orbitSpeed: 0.24,
      parentId: "enterprise-core",
      meta: {
        ballId: ball.ball_id,
        ballType: "DATA",
      },
      children,
      childEdges: buildGalaxyEdges(children, [], "lineage", `${id}-e`),
    };
  });

  if (dataBalls.length > 4) {
    const vaultId = "data-archive-galaxy";
    const extraChildren = dataBalls.slice(4).map((ball, idx) => {
      const cId = `${vaultId}__${ball.ball_id}`;
      const deep = buildBallDeepChildren(ball, cId, allowRedline);
      return {
        id: cId,
        label: ball.title || ball.ball_id,
        subtitle: String(ball.content || ball.title || ball.ball_id).slice(0, 60),
        kind: "data" as PlanetKind,
        position: sphericalPosition(idx, dataBalls.length - 4, 155, 0.2),
        radius: 18,
        discovered: true,
        pulseIntensity: 0.72,
        parentId: vaultId,
        children: deep,
        childEdges: buildGalaxyEdges(deep, [], "lineage", `${cId}-e`),
      };
    });
    dataNodes.push({
      id: vaultId,
      label: `资料资产星云 (+${dataBalls.length - 4})`,
      subtitle: "聚合归档其余结构化台账、SOP 与证据切片",
      kind: "galaxy",
      position: sphericalPosition(4, 5, 204, 1.15, 0.65),
      radius: 24,
      discovered: true,
      pulseIntensity: 0.76,
      parentId: "enterprise-core",
      children: extraChildren,
      childEdges: buildGalaxyEdges(extraChildren, [], "lineage", `${vaultId}-e`),
    });
  } else if (dataNodes.length === 0) {
    dataNodes.push(
      makeNestedParticleTree(
        "data-vault-core",
        "企业知识资产星云",
        "data",
        `已接入文档数 ${pk?.ingested_docs_count ?? 0} · 可继续导入台账与合同`,
        sphericalPosition(0, 2, 195, 1.15, 0.65),
        21,
        "enterprise-core",
        3,
        true
      )
    );
  }

  // 5. Real Plasmid Planets (`kind: "skill"` with `plasmidId`)
  const plasmidList = Array.isArray(params.plasmids) ? params.plasmids : [];
  const skillNodes: UniverseNode3D[] =
    plasmidList.length > 0
      ? plasmidList.map((plasmid, idx) =>
          buildPlasmidNode(
            plasmid,
            sphericalPosition(idx, plasmidList.length, 232, 0.72, 0.72),
            "enterprise-core"
          )
        )
      : rawBalls
          .filter((b) => String(b.ball_type).toUpperCase() === "SKILL")
          .slice(0, 10)
          .map((ball, idx, arr) => {
            const id = `skill-ball-${ball.ball_id}`;
            const children = buildBallDeepChildren(ball, id, allowRedline);
            return {
              id,
              label: ball.title || ball.ball_id,
              subtitle: `技能球 · ${String(ball.content || ball.title || ball.ball_id).slice(0, 52)}`,
              kind: "skill",
              position: sphericalPosition(idx, Math.max(1, arr.length), 232, 0.72, 0.72),
              radius: 21,
              discovered: true,
              pulseIntensity: 0.84,
              orbitSpeed: 0.26,
              parentId: "enterprise-core",
              plasmidId: ball.ball_id,
              meta: {
                ballId: ball.ball_id,
                ballType: "SKILL",
              },
              children,
              childEdges: buildGalaxyEdges(children, [], "dependency", `${id}-e`),
            };
          });

  // 6. Pending Blackbox Approval Lighthouse Planets (`kind: "authority"` with `cardId`)
  const rawCards = [
    ...(overview?.pending_approval_cards ?? []),
    ...(overview?.pending_cards ?? []),
  ];
  const seenCardIds = new Set<string>();
  const authorityNodes: UniverseNode3D[] = [];

  for (const card of rawCards) {
    if (!card || !card.card_id || seenCardIds.has(card.card_id)) continue;
    if (card.status && card.status !== "PENDING") continue;
    seenCardIds.add(card.card_id);
    const nodeId = `auth-card-${card.card_id}`;
    const cardLabel =
      card.card_kind === "FINANCE_INVOICE"
        ? "财务核票黑盒卡"
        : card.card_kind === "LEGAL_REVIEW"
          ? "法务合规复核卡"
          : "主管审批黑盒灯塔";
    const children: UniverseNode3D[] = [
      makeNestedParticleTree(
        `${nodeId}__payload`,
        "最小化脱敏黑盒载荷",
        "data",
        `合约 ${card.contract_id || "BLACKBOX"} · 目标岗位 ${card.target_slot_id || "待定"}`,
        sphericalPosition(0, 2, 132, 0.2),
        17,
        nodeId,
        2,
        true
      ),
      makeNestedParticleTree(
        `${nodeId}__action`,
        "人工裁决回传通道",
        "authority",
        `工单 ${card.ticket_id || card.card_id} · 等待人工拍板唤醒下游`,
        sphericalPosition(1, 2, 132, 0.2),
        17,
        nodeId,
        2,
        true
      ),
    ];
    authorityNodes.push({
      id: nodeId,
      label: `${cardLabel} · ${String(card.card_id).slice(-6)}`,
      subtitle: `待审批黑盒任务卡 · 岗位 ${card.target_slot_id || "待指派"}`,
      kind: "authority",
      position: sphericalPosition(authorityNodes.length, Math.max(2, rawCards.length), 158, 2.2, 0.6),
      radius: 22,
      discovered: true,
      pulseIntensity: 0.98,
      orbitSpeed: 0.31,
      parentId: "enterprise-core",
      cardId: String(card.card_id),
      slotId: card.target_slot_id ? String(card.target_slot_id) : undefined,
      meta: {
        cardId: String(card.card_id),
        ticketId: String(card.ticket_id || ""),
        cardKind: String(card.card_kind || "LEADER_APPROVAL"),
      },
      children,
      childEdges: buildGalaxyEdges(children, [], "synapse", `${nodeId}-e`),
    });
  }

  for (const req of custody?.pending_subordinate_requests ?? []) {
    if (!req || req.status !== "PENDING") continue;
    const nodeId = `auth-req-${req.request_id}`;
    authorityNodes.push(
      makeNestedParticleTree(
        nodeId,
        `借用申请 · ${req.ball_title}`,
        "authority",
        `${req.requester_name} 申请 ${req.grant_mode === "PERMANENT" ? "永久授权" : `临时租约 ${req.ttl_minutes}m`}`,
        sphericalPosition(authorityNodes.length, 4, 158, 2.2, 0.6),
        20,
        "enterprise-core",
        2,
        true
      )
    );
  }

  if (authorityNodes.length === 0) {
    const authBalls = rawBalls.filter((b) => String(b.ball_type).toUpperCase() === "AUTHORITY");
    if (authBalls.length > 0) {
      const firstAuth = authBalls[0];
      const nodeId = `auth-ball-${firstAuth.ball_id}`;
      authorityNodes.push({
        id: nodeId,
        label: firstAuth.title || "人工决策门",
        subtitle: "所有黑盒审批卡已清零 · 权限闸门处于待命警戒",
        kind: "authority",
        position: sphericalPosition(0, 2, 158, 2.2, 0.6),
        radius: 20,
        discovered: true,
        pulseIntensity: 0.72,
        parentId: "enterprise-core",
        children: buildBallDeepChildren(firstAuth, nodeId, allowRedline),
      });
      authorityNodes[0].childEdges = buildGalaxyEdges(
        authorityNodes[0].children ?? [],
        [],
        "synapse",
        `${nodeId}-e`
      );
    }
  }

  // 7. 7 MCP Wormholes (`kind: "wormhole"`)
  const mcpEntries = Object.entries(params.mcpServers ?? {});
  const hasLiveMcp = mcpEntries.length > 0;
  const effectiveMcpEntries = hasLiveMcp
    ? mcpEntries
    : Object.entries(CANONICAL_MCP_CATALOG);

  const wormholeNodes: UniverseNode3D[] = effectiveMcpEntries.map(([srv, tools], idx) =>
    buildMcpWormholeNode(
      srv,
      Array.isArray(tools) ? tools : [],
      sphericalPosition(idx, effectiveMcpEntries.length, 294, 1.85, 0.68),
      hasLiveMcp
    )
  );

  // 8. Boss-ONLY REDLINE planets (STRICTLY omitted when isBoss !== true)
  const redlineNodes: UniverseNode3D[] = [];
  if (allowRedline) {
    const redlineBalls = rawBalls.filter(
      (b) => String(b.ball_type).toUpperCase() === "REDLINE"
    );
    if (redlineBalls.length > 0) {
      redlineBalls.slice(0, 4).forEach((ball, idx) => {
        const id = `redline-${ball.ball_id}`;
        const children = buildBallDeepChildren(ball, id, true);
        redlineNodes.push({
          id,
          label: ball.title || "高压红线哨兵",
          subtitle: `仅最高权限可见 · ${String(ball.content || ball.title || ball.ball_id).slice(0, 56)}`,
          kind: "redline",
          position: sphericalPosition(idx, Math.max(2, redlineBalls.length), 148, 2.75, 0.55),
          radius: 23,
          discovered: true,
          pulseIntensity: 0.94,
          orbitSpeed: 0.16,
          parentId: "enterprise-core",
          meta: {
            ballId: ball.ball_id,
            bossOnly: true,
          },
          children,
          childEdges: buildGalaxyEdges(children, [], "synapse", `${id}-e`),
        });
      });
    } else {
      redlineNodes.push(
        makeNestedParticleTree(
          "redline-boss-sentinel",
          "红线高压边界 · 最高审计主星",
          "redline",
          "仅 Boss 权限可见的合规红线阈值与一票否决护城河",
          sphericalPosition(0, 1, 148, 2.75, 0.55),
          23,
          "enterprise-core",
          3,
          true
        )
      );
    }
  }

  const rootNodes: UniverseNode3D[] = [
    coreNode,
    ...slotNodes,
    ...dataNodes,
    ...skillNodes,
    ...authorityNodes,
    ...wormholeNodes,
    ...redlineNodes,
  ];

  // Connect edges meaningfully between core, slots, plasmids, wormholes, and authority lighthouses
  const customEdges: UniverseEdge3D[] = [];
  for (const s of slotNodes) {
    customEdges.push({
      id: `edge-core-${s.id}`,
      from: coreNode.id,
      to: s.id,
      kind: "synapse",
      active: true,
    });
  }
  for (const d of dataNodes) {
    customEdges.push({
      id: `edge-core-${d.id}`,
      from: coreNode.id,
      to: d.id,
      kind: "lineage",
      active: true,
    });
  }
  for (let i = 0; i < skillNodes.length; i += 1) {
    const sk = skillNodes[i];
    const slotTarget = slotNodes[i % Math.max(1, slotNodes.length)] ?? coreNode;
    customEdges.push({
      id: `edge-skill-${sk.id}-${slotTarget.id}`,
      from: slotTarget.id,
      to: sk.id,
      kind: "dependency",
      active: true,
    });
  }
  for (const auth of authorityNodes) {
    const slotTarget =
      slotNodes.find((s) => auth.slotId && s.slotId === auth.slotId) ?? coreNode;
    customEdges.push({
      id: `edge-auth-${auth.id}-${slotTarget.id}`,
      from: slotTarget.id,
      to: auth.id,
      kind: "synapse",
      active: true,
    });
  }
  for (const wh of wormholeNodes) {
    customEdges.push({
      id: `edge-mcp-${coreNode.id}-${wh.id}`,
      from: coreNode.id,
      to: wh.id,
      kind: "wormhole",
      active: wh.discovered,
    });
  }
  for (const rl of redlineNodes) {
    customEdges.push({
      id: `edge-redline-${coreNode.id}-${rl.id}`,
      from: coreNode.id,
      to: rl.id,
      kind: "synapse",
      active: true,
    });
  }

  const rootEdges = buildGalaxyEdges(rootNodes, customEdges, "synapse", "ent-root");

  // Build live bacteria reflecting prokaryote status
  const firstPendingAuth = authorityNodes[0] ?? null;
  const firstSkill = skillNodes[0] ?? null;
  const firstSlot = slotNodes[0] ?? coreNode;
  const firstWormhole = wormholeNodes[0] ?? coreNode;

  const bacteria: PixelBacteriumEntity[] = [
    {
      id: "bac-ent-sentinel",
      name: "原核代谢主菌",
      position: { x: -58, y: 24, z: 42 },
      velocity: { x: 0.8, y: 0.25, z: -0.45 },
      targetNodeId: atpFrozen
        ? coreNode.id
        : firstPendingAuth?.id ?? firstSlot.id,
      mood: atpFrozen
        ? "alert"
        : firstPendingAuth
          ? "working"
          : (pk?.wakeup_queue_len ?? 0) > 0
            ? "splitting"
            : "happy",
      hue: BACTERIUM_HUES[0],
      isBaby: false,
      trail: [
        { x: -78, y: 32, z: 54 },
        { x: -68, y: 28, z: 48 },
        { x: -58, y: 24, z: 42 },
      ],
      thought: atpFrozen
        ? "E13 账本处于冻结保护态，等待人工解除争议。"
        : firstPendingAuth
          ? `检测到待审批灯塔「${firstPendingAuth.label}」，已挂起等待人工拍板。`
          : `核心运转平稳，ATP 剩余 ${atpFree}，正在巡检各岗位行星。`,
      nextHint: firstPendingAuth
        ? "点击琥珀金灯塔星可快速预览或转入人工审批。"
        : "点击任意翠绿质粒星可在洁净室沙盒直接试跑！",
    },
    {
      id: "bac-ent-enzyme",
      name: "质粒催化菌 · β",
      position: { x: 96, y: -32, z: 75 },
      velocity: { x: -0.7, y: 0.35, z: 0.55 },
      targetNodeId: firstSkill?.id ?? firstSlot.id,
      mood: "working",
      hue: BACTERIUM_HUES[1],
      isBaby: false,
      trail: [
        { x: 112, y: -38, z: 86 },
        { x: 104, y: -35, z: 80 },
        { x: 96, y: -32, z: 75 },
      ],
      thought: `正在维护 ${skillNodes.length} 枚可验证功能质粒，准备随时进洁净室试跑。`,
      nextHint: "点击任意技能质粒星，查看黄金用例与运行结果。",
    },
    {
      id: "bac-ent-pili",
      name: "菌毛虫洞信使",
      position: { x: -88, y: -44, z: -92 },
      velocity: { x: 0.65, y: 0.4, z: 0.72 },
      targetNodeId: firstWormhole.id,
      mood: "curious",
      hue: BACTERIUM_HUES[3],
      isBaby: true,
      trail: [
        { x: -102, y: -52, z: -106 },
        { x: -95, y: -48, z: -99 },
        { x: -88, y: -44, z: -92 },
      ],
      thought: `已连接 ${wormholeNodes.length} 根受控 MCP 虫洞菌毛，隔离校验中。`,
      nextHint: "双击任意星球或虫洞即可跃迁进入四层内部结构。",
    },
  ];

  if (allowRedline && redlineNodes[0]) {
    bacteria.push({
      id: "bac-ent-redline",
      name: "合规巡界菌 · Boss",
      position: { x: 42, y: 66, z: -55 },
      velocity: { x: -0.5, y: -0.4, z: 0.6 },
      targetNodeId: redlineNodes[0].id,
      mood: "alert",
      hue: "#f43f5e",
      isBaby: false,
      trail: [
        { x: 54, y: 74, z: -64 },
        { x: 48, y: 70, z: -59 },
        { x: 42, y: 66, z: -55 },
      ],
      thought: "仅面向最高权限视野呈现暗红高压合规警戒环。",
      nextHint: "点击红线星球查看 WORM 审计防线与高压阈值。",
    });
  }

  const allNodesCount = collectNodesList(rootNodes).length;

  return {
    seed: "enterprise",
    title: "企业实况生态 · 4 层菌群星系",
    depthPath: [],
    rootNodes,
    rootEdges,
    bacteria,
    discoveriesCount: allNodesCount,
    lastNarrative: `已同步企业实况：${slotNodes.length} 岗位星 · ${skillNodes.length} 质粒星 · ${wormholeNodes.length} MCP 虫洞${allowRedline ? " · Boss 红线防线已开启" : ""}。`,
    nextNarrative: firstPendingAuth
      ? `优先关注待审批灯塔「${firstPendingAuth.label}」，或点击翠绿质粒在洁净室试跑。`
      : "双击任意星球向内跃迁 4 层拓扑，或在底部输入新指令继续裂变生长。",
  };
}

export function buildGeneralTemplateGalaxy(
  seed: "research" | "coding"
): UniverseWorldState {
  if (seed === "research") {
    const specs: Array<{
      id: string;
      label: string;
      kind: PlanetKind;
      subtitle: string;
      l1: Array<{ id: string; label: string; kind: PlanetKind; sub: string }>;
    }> = [
      {
        id: "res-origin-hypothesis",
        label: "靶点假设奇点 · 总控",
        kind: "origin",
        subtitle: "跨组学证据汇聚与因果假说演进中心",
        l1: [
          {
            id: "res-hyp-matrix",
            label: "候选靶点置信度矩阵",
            kind: "data",
            sub: "结合 GWAS、转录组与蛋白互作网络评分",
          },
          {
            id: "res-hyp-blind",
            label: "双盲对照组隔离环",
            kind: "authority",
            sub: "阻断实验室先验偏见渗入验证集",
          },
          {
            id: "res-hyp-lineage",
            label: "文献血缘去重图谱",
            kind: "memory",
            sub: "区分独立重复队列与同源衍生综述",
          },
        ],
      },
      {
        id: "res-data-scrna",
        label: "单细胞转录组数据集",
        kind: "data",
        subtitle: "10x Genomics 百万细胞表达矩阵与细胞亚群注释",
        l1: [
          {
            id: "res-scrna-qc",
            label: "线粒体质控过滤",
            kind: "skill",
            sub: "剔除低基因数与双细胞噪声液滴",
          },
          {
            id: "res-scrna-deg",
            label: "肿瘤微环境差异表达簇",
            kind: "data",
            sub: "定位病变组织特异性高表达膜蛋白",
          },
        ],
      },
      {
        id: "res-skill-docking",
        label: "分子对接打分质粒",
        kind: "skill",
        subtitle: "结合口袋静电势采样与亲和力 ΔG 计算酶",
        l1: [
          {
            id: "res-dock-pose",
            label: "配体构象空间采样",
            kind: "skill",
            sub: "蒙特卡洛柔性侧链搜索最优结合态",
          },
          {
            id: "res-dock-admet",
            label: "ADMET 毒理与透膜滤网",
            kind: "authority",
            sub: "提前拦截肝毒性与 hERG 通道抑制高风险骨架",
          },
        ],
      },
      {
        id: "res-skill-crispr",
        label: "CRISPR 脱靶预测质粒",
        kind: "skill",
        subtitle: "sgRNA PAM 序列全基因组错配扫描酶",
        l1: [
          {
            id: "res-crispr-pam",
            label: "NGG / NGA 邻近扫描",
            kind: "data",
            sub: "比对人类参考基因组潜在近邻剪切位点",
          },
          {
            id: "res-crispr-score",
            label: "CFD 脱靶惩罚打分",
            kind: "skill",
            sub: "依据错配位置计算碱基特异性切割概率",
          },
        ],
      },
      {
        id: "res-memory-failures",
        label: "负样本失败记忆囊泡",
        kind: "memory",
        subtitle: "沉淀既往结晶失败、溶血超标与脱靶教训",
        l1: [
          {
            id: "res-mem-falsepos",
            label: "PAINS 泛干扰化合物清单",
            kind: "memory",
            sub: "自动识别荧光淬灭与聚集假阳性骨架",
          },
          {
            id: "res-mem-tox",
            label: "动物模型急性毒理阈值",
            kind: "data",
            sub: "记录既往动物实验半数致死量与代谢路径",
          },
        ],
      },
      {
        id: "res-auth-wetlab",
        label: "湿实验合成放行门",
        kind: "authority",
        subtitle: "耗资合成前须由资深药化专家复核分子结构",
        l1: [
          {
            id: "res-auth-ethics",
            label: "生物安全与伦理审查卡",
            kind: "authority",
            sub: "基因编辑实验前双人独立合规签署",
          },
          {
            id: "res-auth-budget",
            label: "多步合成试剂能量预算",
            kind: "memory",
            sub: "核算试剂纯化收率与实验耗材上限",
          },
        ],
      },
      {
        id: "res-wormhole-pdb",
        label: "PDB / UniProt / ChEMBL 虫洞",
        kind: "wormhole",
        subtitle: "外部权威生物大分子结构与活性数据库受控桥接",
        l1: [
          {
            id: "res-wh-pdb",
            label: "PDB 晶体结构拉取端口",
            kind: "wormhole",
            sub: "按分辨率 < 2.2Å 筛选受体靶标晶体构象",
          },
          {
            id: "res-wh-chembl",
            label: "ChEMBL IC50 对标检索",
            kind: "data",
            sub: "拉取已知同靶点小分子活性基线对照",
          },
        ],
      },
    ];

    const rootNodes: UniverseNode3D[] = specs.map((spec, idx) => {
      const pos =
        spec.kind === "origin"
          ? { x: 0, y: 0, z: 0 }
          : sphericalPosition(idx - 1, specs.length - 1, 198, 0.45, 0.7);
      const l1Nodes: UniverseNode3D[] = spec.l1.map((child, cIdx) =>
        makeNestedParticleTree(
          child.id,
          child.label,
          child.kind,
          child.sub,
          sphericalPosition(cIdx, spec.l1.length, 138, 0.3),
          19,
          spec.id,
          2,
          true
        )
      );
      return {
        id: spec.id,
        label: spec.label,
        subtitle: spec.subtitle,
        kind: spec.kind,
        position: pos,
        radius: spec.kind === "origin" ? 33 : 23,
        discovered: true,
        pulseIntensity: spec.kind === "authority" ? 0.94 : 0.84,
        orbitSpeed: 0.22,
        parentId: spec.kind === "origin" ? null : "res-origin-hypothesis",
        meta: { template: "research" },
        children: l1Nodes,
        childEdges: buildGalaxyEdges(l1Nodes, [], "lineage", `${spec.id}-e`),
      };
    });

    const rootEdges = buildGalaxyEdges(rootNodes, [], "synapse", "res-root");
    return {
      seed: "research",
      title: "基因与药物科研星系 · 通用探索模版",
      depthPath: [],
      rootNodes,
      rootEdges,
      bacteria: [
        {
          id: "bac-res-seq",
          name: "序列嗅探菌",
          position: { x: -74, y: 34, z: 58 },
          velocity: { x: 0.82, y: -0.25, z: 0.48 },
          targetNodeId: "res-data-scrna",
          mood: "curious",
          hue: BACTERIUM_HUES[0],
          isBaby: false,
          trail: [
            { x: -96, y: 42, z: 72 },
            { x: -85, y: 38, z: 65 },
            { x: -74, y: 34, z: 58 },
          ],
          thought: "正在比对病变单细胞亚群差异表达与靶点成药性。",
          nextHint: "点击「分子对接打分质粒」或输入新靶点继续推演。",
        },
        {
          id: "bac-res-dock",
          name: "对接采样菌",
          position: { x: 88, y: -26, z: 64 },
          velocity: { x: -0.75, y: 0.3, z: -0.52 },
          targetNodeId: "res-skill-docking",
          mood: "working",
          hue: BACTERIUM_HUES[1],
          isBaby: false,
          trail: [
            { x: 106, y: -34, z: 78 },
            { x: 97, y: -30, z: 71 },
            { x: 88, y: -26, z: 64 },
          ],
          thought: "配体结合口袋构象评估中，已筛除 3 个 PAINS 假阳性结构。",
          nextHint: "双击任意科研星体可下钻至第 4 层实验证明微粒。",
        },
        {
          id: "bac-res-blind",
          name: "盲审校验幼菌",
          position: { x: 24, y: 82, z: -76 },
          velocity: { x: 0.55, y: -0.45, z: 0.62 },
          targetNodeId: "res-auth-wetlab",
          mood: "happy",
          hue: BACTERIUM_HUES[2],
          isBaby: true,
          trail: [
            { x: 12, y: 92, z: -88 },
            { x: 18, y: 87, z: -82 },
            { x: 24, y: 82, z: -76 },
          ],
          thought: "已完成双盲对照独立性校验，等待湿实验前人工复核。",
          nextHint: "输入如「筛选血脑屏障通透性高的抑制剂」扩展新枝干。",
        },
      ],
      discoveriesCount: collectNodesList(rootNodes).length,
      lastNarrative: "已加载通用生物医药科研星系（与任何特定公司模板零耦合）。",
      nextNarrative: "点击星球跃迁深层拓扑，或输入科研目标让菌群分裂生长。",
    };
  }

  // seed === "coding"
  const codingSpecs: Array<{
    id: string;
    label: string;
    kind: PlanetKind;
    subtitle: string;
    l1: Array<{ id: string; label: string; kind: PlanetKind; sub: string }>;
  }> = [
    {
      id: "code-origin-arch",
      label: "微核架构奇点 · 主干",
      kind: "origin",
      subtitle: "分布式系统不变量、领域边界与零故障演化中枢",
      l1: [
        {
          id: "code-arch-ddd",
          label: "限界上下文隔离边界",
          kind: "data",
          sub: "严格禁止跨模块共享可变内存状态",
        },
        {
          id: "code-arch-cas",
          label: "CAS 乐观并发租约协议",
          kind: "skill",
          sub: "带期望版本号的幂等状态机迁移守卫",
        },
        {
          id: "code-arch-obs",
          label: "结构化可观测性基线",
          kind: "memory",
          sub: "追踪延迟 P99、背压深度与死信队列水位",
        },
      ],
    },
    {
      id: "code-data-ast",
      label: "源码 AST 与调用图谱",
      kind: "data",
      subtitle: "跨语言类型签名索引、循环依赖检测与热点剖析",
      l1: [
        {
          id: "code-ast-dag",
          label: "模块依赖 DAG 拓扑",
          kind: "data",
          sub: "实时识别隐式耦合环路与过重入口包",
        },
        {
          id: "code-ast-hot",
          label: "渲染与 I/O 热点采样",
          kind: "memory",
          sub: "定位主线程卡顿与无效重复重渲染路径",
        },
      ],
    },
    {
      id: "code-skill-fuzzer",
      label: "并发竞态模糊测试质粒",
      kind: "skill",
      subtitle: "确定性线程交错重放与 TOCTOU 写穿攻击检测器",
      l1: [
        {
          id: "code-fuzz-toctou",
          label: "陈旧租约写穿探针",
          kind: "skill",
          sub: "在读取与提交窗口期注入撤租事件校验回滚",
        },
        {
          id: "code-fuzz-deadlock",
          label: "分布式锁环路探测",
          kind: "authority",
          sub: "验证多副本能量与事务预留的死锁免疫性",
        },
      ],
    },
    {
      id: "code-skill-bundler",
      label: "零依赖构建与性能剖析器",
      kind: "skill",
      subtitle: "Tree-shaking 体积审计与 60fps 帧预算守护酶",
      l1: [
        {
          id: "code-bundle-split",
          label: "异步分块阈值守卫",
          kind: "skill",
          sub: "严控首屏入口主包体积低于性能红线",
        },
        {
          id: "code-bundle-mem",
          label: "内存与 RAF 句柄泄漏审计",
          kind: "data",
          sub: "确保组件卸载后零游离定时器与帧回调",
        },
      ],
    },
    {
      id: "code-memory-postmortem",
      label: "故障根因记忆囊泡",
      kind: "memory",
      subtitle: "沉淀历史生产事故的免疫抗体与回归测试集",
      l1: [
        {
          id: "code-pm-retry",
          label: "级联重试风暴复盘",
          kind: "memory",
          sub: "熔断器半开态与指数退避抖动参数档案",
        },
        {
          id: "code-pm-replay",
          label: "幂等重放污染隔离",
          kind: "data",
          sub: "防止重复投递导致状态账本重复记账",
        },
      ],
    },
    {
      id: "code-auth-release",
      label: "生产灰度放行闸门",
      kind: "authority",
      subtitle: "金丝雀指标达标与回滚快照签名后方可全量放行",
      l1: [
        {
          id: "code-rel-canary",
          label: "5% 金丝雀健康检查卡",
          kind: "authority",
          sub: "要求错误率 < 0.01% 且 P99 无显著抬升",
        },
        {
          id: "code-rel-snap",
          label: "一键原子回滚镜像凭证",
          kind: "memory",
          sub: "不可变产物哈希与配置版本双锁定",
        },
      ],
    },
    {
      id: "code-wormhole-ci",
      label: "Git / CI / 容器沙箱虫洞",
      kind: "wormhole",
      subtitle: "版本控制、自动化回归矩阵与无头验证容器通道",
      l1: [
        {
          id: "code-wh-ci",
          label: "分布式沙箱测试跑道",
          kind: "wormhole",
          sub: "隔离执行全量单测、类型检查与端到端冒烟",
        },
        {
          id: "code-wh-git",
          label: "原子补丁签名推送端口",
          kind: "skill",
          sub: "仅在全部门禁变绿后签发合并凭证",
        },
      ],
    },
  ];

  const rootNodes: UniverseNode3D[] = codingSpecs.map((spec, idx) => {
    const pos =
      spec.kind === "origin"
        ? { x: 0, y: 0, z: 0 }
        : sphericalPosition(idx - 1, codingSpecs.length - 1, 198, 0.85, 0.7);
    const l1Nodes: UniverseNode3D[] = spec.l1.map((child, cIdx) =>
      makeNestedParticleTree(
        child.id,
        child.label,
        child.kind,
        child.sub,
        sphericalPosition(cIdx, spec.l1.length, 138, 0.4),
        19,
        spec.id,
        2,
        true
      )
    );
    return {
      id: spec.id,
      label: spec.label,
      subtitle: spec.subtitle,
      kind: spec.kind,
      position: pos,
      radius: spec.kind === "origin" ? 33 : 23,
      discovered: true,
      pulseIntensity: spec.kind === "authority" ? 0.94 : 0.85,
      orbitSpeed: 0.24,
      parentId: spec.kind === "origin" ? null : "code-origin-arch",
      meta: { template: "coding" },
      children: l1Nodes,
      childEdges: buildGalaxyEdges(l1Nodes, [], "dependency", `${spec.id}-e`),
    };
  });

  const rootEdges = buildGalaxyEdges(rootNodes, [], "synapse", "code-root");
  return {
    seed: "coding",
    title: "分布式软件工程星系 · 通用架构模版",
    depthPath: [],
    rootNodes,
    rootEdges,
    bacteria: [
      {
        id: "bac-code-ast",
        name: "AST 巡检菌",
        position: { x: -82, y: 30, z: 52 },
        velocity: { x: 0.85, y: -0.2, z: 0.45 },
        targetNodeId: "code-data-ast",
        mood: "curious",
        hue: BACTERIUM_HUES[0],
        isBaby: false,
        trail: [
          { x: -102, y: 38, z: 66 },
          { x: -92, y: 34, z: 59 },
          { x: -82, y: 30, z: 52 },
        ],
        thought: "扫描类型依赖图完成，正在定位零外部依赖边界。",
        nextHint: "点击「并发竞态模糊测试质粒」查看对抗探针子树。",
      },
      {
        id: "bac-code-fuzz",
        name: "压测裂变菌",
        position: { x: 92, y: -28, z: 70 },
        velocity: { x: -0.7, y: 0.35, z: -0.45 },
        targetNodeId: "code-skill-fuzzer",
        mood: "working",
        hue: BACTERIUM_HUES[1],
        isBaby: false,
        trail: [
          { x: 108, y: -36, z: 82 },
          { x: 100, y: -32, z: 76 },
          { x: 92, y: -28, z: 70 },
        ],
        thought: "已连续重放 128 组并发调度序列，未发现 CAS 状态撕裂。",
        nextHint: "输入工程目标如「设计多活限流熔断网关」长出新模块。",
      },
      {
        id: "bac-code-gate",
        name: "契约守门幼菌",
        position: { x: 20, y: 80, z: -84 },
        velocity: { x: 0.5, y: -0.4, z: 0.6 },
        targetNodeId: "code-auth-release",
        mood: "happy",
        hue: BACTERIUM_HUES[3],
        isBaby: true,
        trail: [
          { x: 8, y: 90, z: -96 },
          { x: 14, y: 85, z: -90 },
          { x: 20, y: 80, z: -84 },
        ],
        thought: "金丝雀发布门禁指标全部绿灯，等待人工最终放行。",
        nextHint: "双击任意星球即可 4 层深潜查看底层契约与向量。",
      },
    ],
    discoveriesCount: collectNodesList(rootNodes).length,
    lastNarrative: "已加载通用分布式软件工程星系（无任何企业行业硬编码）。",
    nextNarrative: "可在任意层级输入研发指令裂变新节点，或切换不同宇宙种子。",
  };
}
