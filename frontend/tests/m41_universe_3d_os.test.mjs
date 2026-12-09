/**
 * M41 验收单测：Arachne 3D 细菌宇宙 Agent OS 契约、分形钻取、主题调色板、App 双向切换与红线隔离
 */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const entry = path.join(root, ".tmp_m41_entry.ts");
const bundle = path.join(root, ".tmp_m41_bundle.mjs");

fs.writeFileSync(
  entry,
  `export * from "./src/universe/types";
export * from "./src/universe/universeBuilder";
export * from "./src/universe/prokaryoteClient";
export * from "./src/universe/pixelSprites";
export { UniverseCanvas3D } from "./src/universe/UniverseCanvas3D";
export { UniverseOSStage } from "./src/universe/UniverseOSStage";
export { setStoredAuthToken, getStoredAuthToken, onAuthenticationRequired } from "./src/api";
export { default as AppDefault, App } from "./src/App";
export { renderToStaticMarkup } from "react-dom/server";
export { createElement } from "react";`
);

execFileSync(
  path.join(root, "node_modules/.bin/esbuild"),
  [
    entry,
    "--bundle",
    "--platform=node",
    "--format=esm",
    "--external:react",
    "--external:react-dom",
    "--loader:.css=empty",
    "--banner:js=import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);",
    `--outfile=${bundle}`,
    '--define:import.meta.env={"VITE_API_BASE_URL":"https://enterprise.example"}',
  ],
  { stdio: "pipe" }
);

const mod = await import(pathToFileURL(bundle).href);
const originalFetch = globalThis.fetch;

test.after(() => {
  globalThis.fetch = originalFetch;
  if (mod.setStoredAuthToken) mod.setStoredAuthToken(null);
  try { fs.unlinkSync(entry); } catch {}
  try { fs.unlinkSync(bundle); } catch {}
});

test.afterEach(() => {
  globalThis.fetch = originalFetch;
  if (mod.setStoredAuthToken) mod.setStoredAuthToken(null);
});

function collectAllNodes(nodes) {
  const out = [];
  const stack = [...(nodes || [])];
  while (stack.length > 0) {
    const node = stack.shift();
    out.push(node);
    if (Array.isArray(node.children)) {
      stack.push(...node.children);
    }
  }
  return out;
}

function getMaxTreeDepth(nodes) {
  if (!Array.isArray(nodes) || nodes.length === 0) return 0;
  let max = 1;
  for (const node of nodes) {
    if (Array.isArray(node.children) && node.children.length > 0) {
      max = Math.max(max, 1 + getMaxTreeDepth(node.children));
    }
  }
  return max;
}

test("M41: createVoidGenesisState starts from 1 origin singularity + 1 curious bacterium", () => {
  const world = mod.createVoidGenesisState();
  assert.equal(world.seed, "void");
  assert.deepEqual(world.depthPath, []);
  assert.equal(world.rootNodes.length, 1);
  assert.equal(world.rootNodes[0].kind, "origin");
  assert.equal(world.rootNodes[0].discovered, true);
  assert.equal(world.bacteria.length, 1);
  assert.equal(world.bacteria[0].mood, "curious");
  assert.ok(world.discoveriesCount >= 1);
  assert.ok(getMaxTreeDepth(world.rootNodes) >= 3, "Origin singularity should embed nested micro-particles");
});

test("M41: spawnDiscoveryFromPrompt grows multi-layer planets, edges, bacteria and discoveriesCount", () => {
  const initial = mod.createVoidGenesisState();
  const next = mod.spawnDiscoveryFromPrompt(initial, "分析供应链异常库存周转与自动补货规则");

  assert.ok(next.rootNodes.length >= initial.rootNodes.length + 2, "Should spawn >= 2 new planets");
  assert.ok(next.rootNodes.length <= initial.rootNodes.length + 4, "Should spawn <= 4 new planets");
  assert.ok(next.discoveriesCount > initial.discoveriesCount, "discoveriesCount must increase");
  assert.ok(next.rootEdges.length > initial.rootEdges.length, "Should connect new synapse/lineage edges");
  assert.ok(next.bacteria.length >= 2 && next.bacteria.length <= 8, "Should split baby bacterium cleanly");
  assert.ok(next.lastNarrative.length > 0 && next.nextNarrative.length > 0);

  const spawned = next.rootNodes.slice(initial.rootNodes.length);
  for (const planet of spawned) {
    assert.ok(Array.isArray(planet.children) && planet.children.length >= 1, `Planet ${planet.id} must have L2 children`);
    const hasGrandchildren = planet.children.some(
      (child) => Array.isArray(child.children) && child.children.length >= 1
    );
    assert.ok(hasGrandchildren, `Planet ${planet.id} must have >= 2 nested children layers`);
  }
});

test("M41: triggerMitosisExploreStep advances exploration and splits baby bacteria up to cap", () => {
  let world = mod.createVoidGenesisState();
  const count0 = world.discoveriesCount;
  const bac0 = world.bacteria.length;

  world = mod.triggerMitosisExploreStep(world);
  assert.ok(world.discoveriesCount > count0, "Mitosis step must advance discoveriesCount");
  assert.ok(world.bacteria.length > bac0, "Mitosis step should split out a child bacterium when < 8");
  assert.ok(world.bacteria.some((b) => b.isBaby === true), "Split should produce a baby bacterium");

  for (let i = 0; i < 12; i++) {
    world = mod.triggerMitosisExploreStep(world);
  }
  assert.ok(world.bacteria.length <= 8, "Bacterium population must stay capped at <= 8");
});

test("M41: resolveUniverseLevel supports root -> L2 -> L3 fractal drill-down, breadcrumbs and auto edges", () => {
  const world = mod.spawnDiscoveryFromPrompt(mod.createVoidGenesisState(), "构建自动化质检与溯源工作流");

  const lvl1 = mod.resolveUniverseLevel(world, []);
  assert.equal(lvl1.parentNode, null);
  assert.deepEqual(lvl1.breadcrumbs, []);
  assert.equal(lvl1.activeNodes.length, world.rootNodes.length);

  const branchNode = world.rootNodes.find((n) => Array.isArray(n.children) && n.children.length > 0);
  assert.ok(branchNode, "Must find a planet with L2 children");

  const lvl2 = mod.resolveUniverseLevel(world, [branchNode.id]);
  assert.equal(lvl2.parentNode?.id, branchNode.id);
  assert.deepEqual(lvl2.breadcrumbs, [{ id: branchNode.id, label: branchNode.label }]);
  assert.equal(lvl2.activeNodes.length, branchNode.children.length);
  if (lvl2.activeNodes.length > 1) {
    assert.ok(lvl2.activeEdges.length > 0, "Level 2 must have internal edges");
  }

  const deepParent = lvl2.activeNodes.find((n) => Array.isArray(n.children) && n.children.length > 0);
  assert.ok(deepParent, "Must find a L2 child with L3 grandchildren");

  const lvl3 = mod.resolveUniverseLevel(world, [branchNode.id, deepParent.id]);
  assert.equal(lvl3.parentNode?.id, deepParent.id);
  assert.deepEqual(lvl3.breadcrumbs, [
    { id: branchNode.id, label: branchNode.label },
    { id: deepParent.id, label: deepParent.label },
  ]);
  assert.equal(lvl3.activeNodes.length, deepParent.children.length);

  // Verify auto-generated edges when a custom deep node omits childEdges
  const syntheticWorld = {
    ...world,
    rootNodes: [
      {
        id: "no-edges-parent",
        label: "无预设连线父星",
        subtitle: "test",
        kind: "galaxy",
        position: { x: 0, y: 0, z: 0 },
        radius: 24,
        discovered: true,
        pulseIntensity: 0.8,
        children: [
          {
            id: "c1",
            label: "子星一",
            subtitle: "c1",
            kind: "data",
            position: { x: -40, y: 0, z: 0 },
            radius: 15,
            discovered: true,
            pulseIntensity: 0.7,
          },
          {
            id: "c2",
            label: "子星二",
            subtitle: "c2",
            kind: "skill",
            position: { x: 40, y: 0, z: 0 },
            radius: 15,
            discovered: true,
            pulseIntensity: 0.7,
          },
        ],
      },
    ],
  };
  const autoLevel = mod.resolveUniverseLevel(syntheticWorld, ["no-edges-parent"]);
  assert.ok(autoLevel.activeEdges.length >= 1, "resolveUniverseLevel must synthesize edges when childEdges omitted");

  // Verify appendChildNodesAtPath grows particles inside a nested planet
  const appended = mod.appendChildNodesAtPath(world, [branchNode.id], "追加视觉质检子微粒");
  const lvl2After = mod.resolveUniverseLevel(appended, [branchNode.id]);
  assert.ok(lvl2After.activeNodes.length > lvl2.activeNodes.length, "appendChildNodesAtPath must append child nodes");
});

test("M41: buildEnterpriseGalaxyFromLive enforces isBoss redline isolation and mounts real plasmidId", () => {
  const sampleParams = {
    overview: {
      role_view: "boss",
      vault_health: { intact: true, total_records: 12, head_hash: "h1", broken_at_seq: null, error_reason: "" },
      all_slots: [
        { slot_id: "SLOT_FIN_01", slot_name: "财税核算中心", department: "财务部", ball_ids: ["B_DATA_1"], borrowed_balls: [], occupant_type: "AGENT", occupant_id: "fin_wang" },
      ],
      all_balls: [
        { ball_id: "B_DATA_1", ball_type: "DATA", title: "税务规则手册", domain_tags: ["tax"], sensitivity_level: 1, content: "税率合规基准", version: 1, status: "ACTIVE" },
        { ball_id: "B_RED_1", ball_type: "REDLINE", title: "资金划拨熔断红线", domain_tags: ["risk"], sensitivity_level: 5, content: "单笔超限强制人工复核", version: 1, status: "ACTIVE" },
      ],
      pending_approval_cards: [
        { card_id: "CARD_AUTH_01", ticket_id: "TK_01", contract_id: "CTR_01", target_slot_id: "SLOT_FIN_01", card_kind: "FINANCE_INVOICE", minimized_payload: {}, status: "PENDING", validation_errors: [], created_at: "2026-11-21T00:00:00Z" },
      ],
      pending_cards: [],
    },
    prokaryoteStatus: {
      tuples: { T_1: { state: "OPEN", case_epoch: 1, frozen: false } },
      wakeup_queue_len: 1,
      pending_wakeups: [{ wakeup_id: "W_1" }],
      processed_wakeups_count: 2,
      ingested_docs_count: 3,
      ledger: { limit: "100", used: "12", free: "88", frozen: false },
      audit_counters: {},
    },
    plasmids: [
      { plasmid_id: "core.atp.budget", version: "1.0.0", ball_type: "SKILL", title: "ATP 预算守卫质粒", scope: "builtin" },
      { plasmid_id: "biz.invoice.check", version: "1.0.0", ball_type: "SKILL", title: "数电专票核验质粒", scope: "enterprise" },
    ],
    mcpServers: {
      "mcp-vault": ["read_worm_tail", "verify_hash"],
      "mcp-erp": ["query_stock"],
    },
    custody: { pending_subordinate_requests: [] },
  };

  const nonBossGalaxy = mod.buildEnterpriseGalaxyFromLive({ ...sampleParams, isBoss: false });
  const nonBossAll = collectAllNodes(nonBossGalaxy.rootNodes);
  assert.equal(
    nonBossAll.some((n) => n.kind === "redline"),
    false,
    "isBoss=false must strictly hide all redline planets at every depth"
  );

  const bossGalaxy = mod.buildEnterpriseGalaxyFromLive({ ...sampleParams, isBoss: true });
  const bossAll = collectAllNodes(bossGalaxy.rootNodes);
  assert.ok(
    bossAll.some((n) => n.kind === "redline"),
    "isBoss=true must expose redline planet(s)"
  );

  const skillNodes = bossGalaxy.rootNodes.filter((n) => n.kind === "skill");
  assert.ok(skillNodes.some((n) => n.plasmidId === "core.atp.budget"), "Must mount real plasmidId on skill node");
  assert.ok(skillNodes.some((n) => n.plasmidId === "biz.invoice.check"), "Must mount enterprise plasmidId");
  assert.ok(
    bossGalaxy.rootNodes.some((n) => n.kind === "authority" && n.cardId === "CARD_AUTH_01"),
    "Must map pending approval cardId"
  );
  assert.ok(
    bossGalaxy.rootNodes.some((n) => n.kind === "wormhole"),
    "Must map MCP servers into wormhole nodes"
  );
  assert.ok(getMaxTreeDepth(bossGalaxy.rootNodes) >= 3, "Enterprise galaxy must support >= 3 depth levels");
});

test("M41: buildGeneralTemplateGalaxy('research') and ('coding') yield distinct 3-layer domain universes", () => {
  const research = mod.buildGeneralTemplateGalaxy("research");
  const coding = mod.buildGeneralTemplateGalaxy("coding");

  assert.equal(research.seed, "research");
  assert.equal(coding.seed, "coding");
  assert.ok(getMaxTreeDepth(research.rootNodes) >= 3, "Research template must have >= 3 layers");
  assert.ok(getMaxTreeDepth(coding.rootNodes) >= 3, "Coding template must have >= 3 layers");

  const researchLabels = collectAllNodes(research.rootNodes).map((n) => n.label).join(" ");
  const codingLabels = collectAllNodes(coding.rootNodes).map((n) => n.label).join(" ");

  assert.notEqual(researchLabels, codingLabels);
  assert.match(researchLabels, /靶点|单细胞|分子对接|CRISPR/);
  assert.match(codingLabels, /微核|AST|模糊测试|金丝雀/);
  assert.doesNotMatch(researchLabels + codingLabels, /企业|家具|美雅/);
});

test("M41: pixelSprites supports void-black and lab-white palettes and crisp 16x16 pixel rendering", () => {
  const dark = mod.getUniversePalette("void-black");
  const light = mod.getUniversePalette("lab-white");

  assert.equal(dark.theme, "void-black");
  assert.equal(light.theme, "lab-white");
  assert.equal(dark.background, "#07080d");
  assert.equal(light.background, "#f7f8fa");
  assert.notEqual(dark.textPrimary, light.textPrimary);

  for (const kind of ["origin", "galaxy", "data", "skill", "authority", "redline", "wormhole", "memory", "slot"]) {
    assert.ok(dark.planets[kind]?.core && dark.planets[kind]?.ring, `Dark palette missing ${kind}`);
    assert.ok(light.planets[kind]?.core && light.planets[kind]?.ring, `Light palette missing ${kind}`);
  }

  for (const mood of ["sleeping", "curious", "working", "splitting", "alert", "happy"]) {
    for (const theme of ["void-black", "lab-white"]) {
      let rectCount = 0;
      const fakeCtx = {
        imageSmoothingEnabled: true,
        fillStyle: "",
        strokeStyle: "",
        lineWidth: 1,
        font: "",
        textAlign: "left",
        textBaseline: "alphabetic",
        fillRect() { rectCount += 1; },
        strokeRect() {},
        beginPath() {},
        ellipse() {},
        roundRect() {},
        fill() {},
        stroke() {},
        save() {},
        restore() {},
        measureText(t) { return { width: String(t).length * 6 }; },
        fillText() {},
      };
      mod.drawPixelBacterium(fakeCtx, 120, 120, 1.4, 2, mood, mood === "alert", theme, "#38bdf8", mood === "splitting");
      assert.equal(fakeCtx.imageSmoothingEnabled, false, "drawPixelBacterium must force imageSmoothingEnabled=false");
      assert.ok(rectCount > 40, `Expected crisp pixel blocks for mood=${mood}, theme=${theme}, got ${rectCount}`);
    }
  }
});

test("M41: prokaryoteClient handles 401 silently on universe fetch and sends Bearer on execute", async () => {
  let invalidations = 0;
  const off = mod.onAuthenticationRequired(() => { invalidations += 1; });
  const calls = [];

  try {
    mod.setStoredAuthToken("m41-universe-tok");
    globalThis.fetch = async (url, init = {}) => {
      calls.push({ url: String(url), init });
      if (String(url).includes("/plasmids?scope=all")) {
        return new Response(JSON.stringify({ detail: "expired" }), { status: 401 });
      }
      if (String(url).includes("/mcp/catalog")) {
        return new Response(JSON.stringify({ detail: "down" }), { status: 503 });
      }
      return new Response(JSON.stringify({ plasmid_id: "core.atp.budget", result: { ok: true, free: "88" } }), { status: 200 });
    };

    const plasmids = await mod.fetchAllPlasmidsForUniverse();
    assert.deepEqual(plasmids, []);
    assert.equal(mod.getStoredAuthToken(), "m41-universe-tok", "401 on universe plasmids fetch must not wipe token");
    assert.equal(invalidations, 0, "suppressAuthInvalidation must stay silent");

    const catalog = await mod.fetchMcpCatalogForUniverse();
    assert.deepEqual(catalog, {});

    const execRes = await mod.executeUniversePlasmid("core.atp.budget", {}, "SLOT_FIN_01");
    assert.equal(execRes.plasmid_id, "core.atp.budget");
    assert.equal(execRes.result.ok, true);
    assert.equal(calls.at(-1).init.headers.Authorization, "Bearer m41-universe-tok");
    assert.match(calls.at(-1).url, /\/api\/v1\/prokaryote\/plasmids\/core\.atp\.budget\/execute$/);
  } finally {
    off();
  }
});

test("M41: UniverseCanvas3D and UniverseOSStage SSR gracefully and expose decoupled controls", () => {
  const world = mod.createVoidGenesisState();
  const canvasHtml = mod.renderToStaticMarkup(
    mod.createElement(mod.UniverseCanvas3D, {
      theme: "void-black",
      nodes: world.rootNodes,
      edges: world.rootEdges,
      bacteria: world.bacteria,
      selectedNodeId: null,
      paused: false,
      diveNonce: 0,
      onSelectNode: () => {},
      onDiveIntoNode: () => {},
    })
  );
  assert.ok(canvasHtml.includes("<canvas"), "UniverseCanvas3D must render <canvas> in SSR");

  const stageHtml = mod.renderToStaticMarkup(
    mod.createElement(mod.UniverseOSStage, {
      account: {
        user_id: "boss_lin",
        username: "boss_lin",
        name: "林总",
        title: "CEO",
        department: "总办董事会",
        role_view: "boss",
        slot_id: "SLOT_BOSS",
        employee_view: { skill_tags: [], saved_hours: 10, evolution_contributions: [], innovation_bonus: 5 },
      },
      overview: null,
      custody: null,
      prokaryoteStatus: null,
      theme: "lab-white",
      onSwitchToEnterprise: () => {},
    })
  );

  for (const token of [
    "宇宙星海",
    'aria-label="切换黑夜虚空 / 纯白培养皿"',
    'aria-label="展开宇宙控制菜单"',
    'aria-label="奇点指令输入框"',
    'aria-label="发送奇点指令"',
  ]) {
    assert.ok(stageHtml.includes(token), `UniverseOSStage SSR missing minimal shell token: ${token}`);
  }
  assert.equal(stageHtml.includes("aria-pressed"), false, "Pause toggle must not set aria-pressed alongside changing text");
});

test("M41: App default export renders LoginGateView synchronously and preserves all existing & bidirectional switch contracts", () => {
  mod.setStoredAuthToken(null);
  const unauthHtml = mod.renderToStaticMarkup(mod.createElement(mod.AppDefault));
  assert.match(unauthHtml, /账号登录/, "Default App export must synchronously render LoginGateView when logged out");
  assert.doesNotMatch(unauthHtml, /经营后台/, "Logged-out App render must never leak 经营后台");

  const appSrc = fs.readFileSync(path.join(root, "src/App.tsx"), "utf-8");
  for (const required of [
    "LoginGateView",
    "React.lazy",
    "UniverseOSStage",
    "shouldShowSimTimeline",
    "AI 引擎 · 开箱即用",
    "进入 3D 细菌宇宙",
    'useState<OsSurface>("universe")',
  ]) {
    assert.ok(appSrc.includes(required), `App.tsx missing required contract token: ${required}`);
  }

  const stageSrc = fs.readFileSync(path.join(root, "src/universe/UniverseOSStage.tsx"), "utf-8");
  for (const requiredStageToken of [
    "企业经典工作台 ↗",
    "从虚无开始",
    "自主探索一跳",
    "暂停动画",
    "继续动画",
    "黑夜虚空",
    "纯白培养皿",
  ]) {
    assert.ok(stageSrc.includes(requiredStageToken), `UniverseOSStage.tsx missing capability token: ${requiredStageToken}`);
  }
});

test("M41: frontend/src has zero forbidden furniture terms and zero TODO/FIXME/NotImplementedError", () => {
  const srcDir = path.join(root, "src");
  const forbiddenPatterns = [
    /ROLE_PRESETS/,
    /全部 \(12\)/,
    /5 个部门/,
    /SLOT_FOLLOWUP_01/,
    /emp_chen/,
    /人体工学椅/,
    /美雅办公家具/,
    /BALL_REDLINE_FACTORY_FLOOR_PRICE/,
    /\bTODO\b/,
    /\bFIXME\b/,
    /NotImplementedError/,
  ];

  function walk(dir) {
    const out = [];
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, ent.name);
      if (ent.isDirectory()) {
        out.push(...walk(full));
      } else if (ent.name.endsWith(".ts") || ent.name.endsWith(".tsx")) {
        out.push(full);
      }
    }
    return out;
  }

  const files = walk(srcDir);
  assert.ok(files.length >= 10, "Must scan all frontend/src files");
  for (const filePath of files) {
    const content = fs.readFileSync(filePath, "utf8");
    for (const pat of forbiddenPatterns) {
      assert.equal(
        pat.test(content),
        false,
        `Forbidden pattern ${pat} found in ${path.relative(root, filePath)}`
      );
    }
  }
});
