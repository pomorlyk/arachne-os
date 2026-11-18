/**
 * Round 3 回归单测：前端五大弹窗与能力中心 UI / 契约修复验证
 * 覆盖：R3-ISSUE-02 / R3-ISSUE-03 / R3-ISSUE-04 / R3-ISSUE-12 / R3-ISSUE-13
 */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const entry = path.join(root, ".tmp_r3_modals_entry.ts");
const bundle = path.join(root, ".tmp_r3_modals_bundle.mjs");

fs.writeFileSync(
  entry,
  `export * from "./src/components/AutonomousCommandStudioModal";
export * from "./src/components/CapabilityCenterView";
export * from "./src/components/SwarmWarRoomModal";
export * from "./src/components/RedBlueCrucibleModal";
export * from "./src/components/EnterpriseIngestSnapshotModal";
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
    `--banner:js=import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);`,
    `--outfile=${bundle}`,
    '--define:import.meta.env={"VITE_API_BASE_URL":"https://enterprise.example"}',
  ],
  { stdio: "pipe" }
);

const mod = await import(pathToFileURL(bundle).href);

test.after(() => {
  try { fs.unlinkSync(entry); } catch {}
  try { fs.unlinkSync(bundle); } catch {}
});

function readComp(name) {
  return fs.readFileSync(path.join(root, "src/components", name), "utf-8");
}

const mockAccount = {
  user_id: "usr_admin_01",
  name: "张总",
  role_view: "boss",
  slot_id: "SLOT_REAL_01",
};

const mockOverviewWithStandby = {
  all_slots: [
    {
      slot_id: "SLOT_REAL_01",
      slot_name: "华东销售总监岗",
      department: "销售运营部",
      occupant_id: "usr_admin_01",
      occupant_type: "HUMAN",
      ball_ids: [],
      borrowed_balls: [],
    },
    {
      slot_id: "SLOT_STANDBY_99",
      slot_name: "待命冗余占位岗",
      department: "待命池",
      occupant_id: "usr_standby_99",
      occupant_type: "AI",
      ball_ids: [],
      borrowed_balls: [],
    },
  ],
  all_profiles: [
    { user_id: "usr_admin_01", name: "张总", slot_id: "SLOT_REAL_01" },
    { user_id: "usr_standby_99", name: "待命账号", slot_id: "SLOT_STANDBY_99" },
  ],
  all_balls: [],
  accessible_balls: [],
  my_slot: {
    slot_id: "SLOT_STANDBY_MY",
    slot_name: "待命个人占位岗",
    department: "待命池",
    occupant_id: "usr_standby_my",
    occupant_type: "AI",
    ball_ids: [],
    borrowed_balls: [],
  },
};

// ============================================================================
// R3-ISSUE-02 & R3-ISSUE-03: AutonomousCommandStudioModal
// ============================================================================
test("R3-ISSUE-02: AutonomousCommandStudioModal 移除在岗同事填充逻辑并更新标签文案", () => {
  const src = readComp("AutonomousCommandStudioModal.tsx");
  assert.ok(
    !src.includes("可从现有员工填充"),
    "不得保留误导性文案 可从现有员工填充"
  );
  assert.ok(
    src.includes("接任员工新账号 ID（留空自动生成干净工号）"),
    "应显示新文案 接任员工新账号 ID（留空自动生成干净工号）"
  );
  assert.ok(
    src.includes("emp_handover_"),
    "未填接任账号 ID 时应自动生成干净工号 emp_handover_*"
  );
  // 禁止在正式交接分支匹配 overview?.all_profiles 填入 resolvedNewUserId
  const handoverBlockMatch = src.match(/if\s*\(handoverMode\s*!==\s*"PREVIEW_ONLY"\)\s*\{[\s\S]*?await\s+handoverSlotOccupant/);
  assert.ok(handoverBlockMatch, "应存在正式交接分支");
  assert.ok(
    !handoverBlockMatch[0].includes("all_profiles"),
    "正式交接分支禁止匹配 overview.all_profiles"
  );
});

test("R3-ISSUE-03: AutonomousCommandStudioModal 隐去可见 custom_dynamic_chain 但保留状态值，且支持混编与预填载荷", () => {
  const src = readComp("AutonomousCommandStudioModal.tsx");
  assert.ok(
    src.includes('"custom_dynamic_chain"'),
    "必须保留代码内部状态值 custom_dynamic_chain"
  );
  assert.ok(
    !src.includes(">custom_dynamic_chain<"),
    "禁止在 JSX 可见文本节点直接渲染 custom_dynamic_chain"
  );
  assert.ok(
    src.includes("支持 2–5 项自由编排"),
    "自由串联按钮旁应显示 支持 2–5 项自由编排"
  );
  assert.ok(
    src.includes('"DATA"') && src.includes('"AUTHORITY"'),
    "SKILL 球不足 2 项时应允许混编 ACTIVE 的 DATA / AUTHORITY 模块"
  );

  // SSR 渲染 pipelines tab 验证可见文本与预填按钮
  const html = mod.renderToStaticMarkup(
    mod.createElement(mod.AutonomousCommandStudioModal, {
      open: true,
      onClose: () => {},
      account: mockAccount,
      overview: mockOverviewWithStandby,
      custody: null,
      onClusterMutated: async () => {},
      onToast: () => {},
      initialTab: "pipelines",
    })
  );
  assert.ok(html.includes("支持 2–5 项自由编排"), "SSR 应渲染 支持 2–5 项自由编排");
  assert.ok(!html.includes("custom_dynamic_chain"), "SSR 可见 HTML 中不得暴露 custom_dynamic_chain");
});

test("R3-ISSUE-12: AutonomousCommandStudioModal customShockJson 默认包含 4 个合法定量冲击参数", () => {
  const src = readComp("AutonomousCommandStudioModal.tsx");
  const match = src.match(/useState\(\s*'(\{[^']+\})'\s*\)/);
  assert.ok(match, "customShockJson 应初始化为合法 4 参数 JSON 字符串");
  const parsed = JSON.parse(match[1]);
  assert.equal(typeof parsed.locked_order_revenue_cny, "number");
  assert.equal(typeof parsed.baseline_gross_margin_pct, "number");
  assert.equal(typeof parsed.unhedged_margin_drop_pct, "number");
  assert.equal(typeof parsed.base_stockout_prob, "number");
});

// ============================================================================
// R3-ISSUE-04: CapabilityCenterView
// ============================================================================
test("R3-ISSUE-04: CapabilityCenterView 发送 { input_payload, expected_output } 契约与 代码校验指纹：", () => {
  const src = readComp("CapabilityCenterView.tsx");
  assert.ok(src.includes("input_payload"), "必须构造 input_payload 字段");
  assert.ok(src.includes("expected_output"), "必须构造 expected_output 字段");
  assert.ok(
    src.includes("independent_approval: true"),
    "CANDIDATE / DEPRECATED 恢复应传 independent_approval: true"
  );
  assert.ok(
    src.includes("独立复核：请核对至少 3 组不同输入参数的验证样本"),
    "复核面板标题应为 独立复核：请核对至少 3 组不同输入参数的验证样本"
  );
  assert.ok(
    src.includes("代码校验指纹："),
    "应将 source_hash: 标签改为 代码校验指纹："
  );
  assert.ok(
    !/^\s*source_hash:/m.test(src),
    "不应再在 UI 文案中裸露 source_hash: 标签"
  );
  assert.ok(
    src.includes("source_hash"),
    "必须保留 source_hash 属性读取"
  );
  // 验证预填 3 组互异结构化样本
  assert.ok(src.includes('"quantity": 12'), "应预填第 1 组结构化样本");
  assert.ok(src.includes('"quantity": 35'), "应预填第 2 组结构化样本");
  assert.ok(src.includes('"quantity": 80'), "应预填第 3 组结构化样本");
});

// ============================================================================
// R3-ISSUE-12: SwarmWarRoomModal & RedBlueCrucibleModal 字段对齐
// ============================================================================
test("DAG 旧版声明式成功记录与新版规则文本均按引用展示", () => {
  const calculation = { ball_id: "CALC", isolation_mode: "python -I", executed_ok: true };
  const evidence = mod.readDagEvidence({
    dag_nodes: [{ declarative_rule_references: [{ ball_title: "新规则", summary: "条款 A" }] }],
    skill_executions: [calculation, { ball_title: "旧规则", isolation_mode: "DECLARATIVE_RULE",
      executed_ok: true, sandbox_output: { summary: "条款 B" } }],
  });
  assert.deepEqual(evidence.executions, [calculation]);
  assert.deepEqual(evidence.rules, [{ title: "新规则", summary: "条款 A" }, { title: "旧规则", summary: "条款 B" }]);
});

test("DAG 计划、审批和未知状态分别渲染，终态限定为推演", () => {
  const label = (status) => mod.renderToStaticMarkup(mod.createElement(mod.DagStatusBadge, { status }));
  for (const [status, expected] of [
    ["PLAN_READY", "计划已生成"], ["PENDING_APPROVAL", "待审批"], ["FAILED", "推演失败"],
    ["NEEDS_INPUTS", "待补充核算输入"], ["TOOL_UNAVAILABLE", "当前岗位缺少可用工具"],
    ["BLOCKED", "风控拦截"], ["COMPLETED", "推演完成"], [undefined, "状态未提供"],
    ["UNRECOGNIZED_DONE", "待核实状态（UNRECOGNIZED_DONE）"],
  ]) {
    assert.ok(label(status).includes(expected));
    assert.doesNotMatch(label(status), /已生效|业务已执行|已完成/);
  }
});

test("DAG 分别展示计划输入依赖和执行回执记录的实际输入", () => {
  const render = (props) => mod.renderToStaticMarkup(mod.createElement(mod.DagInputProvenance, props));
  const source = { source_node_id: "DAG_STEP_01", source_field: "available" };
  const planned = render({ kind: "planned", fields: { stock: source } });
  assert.match(planned, /计划输入依赖/);
  assert.match(planned, /DAG_STEP_01\.available<\/code> → <code>stock/);
  assert.doesNotMatch(planned, /已使用|上游回执| = /);

  const used = render({
    kind: "used",
    fields: { stock: { ...source, source_execution_id: "SKEX_01" } },
    inputPayload: { stock: 0, manualValue: 99 },
  });
  assert.match(used, /已使用的上游输入/);
  assert.match(used, /DAG_STEP_01\.available<\/code> → <code>stock<\/code><code> = 0/);
  assert.match(used, /上游回执 <code>SKEX_01/);
  assert.doesNotMatch(used, /manualValue| = 99/);
  assert.equal(render({ kind: "planned" }), "");
  assert.equal(render({ kind: "used", fields: {}, inputPayload: { stock: 0 } }), "");
});

test("R3-ISSUE-12: SwarmWarRoomModal 渲染 slot_title 与 suggested_borrow_balls 结构化标题", () => {
  const src = readComp("SwarmWarRoomModal.tsx");
  assert.ok(src.includes("slot_title"), "dag_nodes 应优先读取 node.slot_title");
  assert.ok(
    src.includes("b.ball_title") || src.includes("obj.ball_title"),
    "suggested_borrow_balls 应优先读取 ball_title"
  );
  assert.ok(
    src.includes("lender_slot_name"),
    "suggested_borrow_balls 应附带 lender_slot_name"
  );
  assert.ok(
    !src.includes('String((b as Record<string,unknown>).ball_id ??'),
    "suggested_borrow_balls 禁止优先裸打 ball_id"
  );

  // 验证 getSlotDisplayName 函数体先查 availableSlots 再用 fallbackName
  const fnMatch = src.match(/const getSlotDisplayName = [\s\S]*?=>\s*\{([\s\S]*?return "参战岗位";\s*)\};/);
  assert.ok(fnMatch, "应存在 getSlotDisplayName");
  const idxFind = fnMatch[1].indexOf("availableSlots.find");
  const idxFallback = fnMatch[1].indexOf("fallbackName");
  assert.ok(idxFind !== -1 && idxFallback !== -1 && idxFind < idxFallback, "getSlotDisplayName 必须优先查询 availableSlots.find");
});

test("R3-ISSUE-12: RedBlueCrucibleModal 渲染 attack_title / intercepted_by_ball_title 与 total_vectors / final_error", () => {
  const src = readComp("RedBlueCrucibleModal.tsx");
  assert.ok(src.includes("attack_title"), "RedBlueCrucibleModal 应优先读取 attack_title");
  assert.ok(src.includes("intercepted_by_ball_title"), "RedBlueCrucibleModal 应读取 intercepted_by_ball_title");
  assert.ok(src.includes("intercepted_by_ball_id"), "RedBlueCrucibleModal 外层守卫应兼容 intercepted_by_ball_id");
  assert.ok(src.includes("final_error") && src.includes("initial_error"), "应兼容 vec.final_error ?? vec.initial_error");
  assert.ok(src.includes("total_vectors"), "应兼容 gen.total_vectors ?? gen.total_count");

  const fnMatch = src.match(/const getSlotDisplayName = [\s\S]*?=>\s*\{([\s\S]*?return "受测岗位";\s*)\};/);
  assert.ok(fnMatch, "应存在 getSlotDisplayName");
  const idxFind = fnMatch[1].indexOf("availableSlots.find");
  const idxFallback = fnMatch[1].indexOf("fallbackTitle");
  assert.ok(idxFind !== -1 && idxFallback !== -1 && idxFind < idxFallback, "getSlotDisplayName 必须优先查询 availableSlots.find");
});

// ============================================================================
// R3-ISSUE-13: 过滤 SLOT_STANDBY_* 与 EnterpriseIngestSnapshotModal 空 {} 不显绿钩
// ============================================================================
test("R3-ISSUE-13: 四大弹窗统一过滤 SLOT_STANDBY_* 占位岗位（源码契约 + SSR 实测验证）", () => {
  const components = [
    { name: "AutonomousCommandStudioModal", comp: mod.AutonomousCommandStudioModal, extraProps: { initialTab: "memory" }, expectSlotSelectOnInitialRender: true },
    { name: "SwarmWarRoomModal", comp: mod.SwarmWarRoomModal, extraProps: {}, expectSlotSelectOnInitialRender: false },
    { name: "RedBlueCrucibleModal", comp: mod.RedBlueCrucibleModal, extraProps: {}, expectSlotSelectOnInitialRender: false },
    { name: "EnterpriseIngestSnapshotModal", comp: mod.EnterpriseIngestSnapshotModal, extraProps: {}, expectSlotSelectOnInitialRender: true },
  ];

  for (const { name, comp, extraProps, expectSlotSelectOnInitialRender } of components) {
    const src = readComp(`${name}.tsx`);
    const slotMemoMatch = src.match(/const availableSlots = useMemo<UnitSlot\[\]>\(\(\) => \{[\s\S]*?\}, \[overview\]\);/);
    assert.ok(slotMemoMatch, `${name} 应定义 availableSlots useMemo`);
    assert.ok(
      slotMemoMatch[0].includes('all_slots') && slotMemoMatch[0].includes('startsWith("SLOT_STANDBY_")'),
      `${name} availableSlots 必须对 all_slots 和 my_slot 过滤 SLOT_STANDBY_*`
    );

    const html = mod.renderToStaticMarkup(
      mod.createElement(comp, {
        open: true,
        onClose: () => {},
        account: mockAccount,
        overview: mockOverviewWithStandby,
        custody: null,
        onClusterMutated: async () => {},
        onToast: () => {},
        ...extraProps,
      })
    );
    assert.ok(
      !html.includes("SLOT_STANDBY_99") && !html.includes("待命冗余占位岗"),
      `${name} 渲染下拉选项不得包含 SLOT_STANDBY_99`
    );
    assert.ok(
      !html.includes("SLOT_STANDBY_MY") && !html.includes("待命个人占位岗"),
      `${name} 渲染下拉选项不得包含 my_slot 的 SLOT_STANDBY_*`
    );
    if (expectSlotSelectOnInitialRender) {
      assert.ok(
        html.includes("华东销售总监岗"),
        `${name} 应保留正常业务岗位 华东销售总监岗`
      );
    }
  }
});

test("R3-ISSUE-13: EnterpriseIngestSnapshotModal 空 {} 严禁显示绿钩，保留 passed === true 检查", () => {
  const src = readComp("EnterpriseIngestSnapshotModal.tsx");
  assert.ok(
    src.includes("passed === true"),
    "必须保留 passed === true 源码表达式"
  );
  assert.ok(
    !src.includes("verified !== false && ingestResult.sandbox_verification?.executed_ok !== false"),
    "禁止使用 !== false 导致空 {} 误判通过"
  );
  assert.ok(
    src.includes("verified === true") && src.includes("executed_ok === true"),
    "仅当 passed === true || verified === true || executed_ok === true 时才可判定沙箱验证通过"
  );
  assert.ok(
    src.includes("待复核"),
    "空 {} 或未明确通过时应显示待复核警示徽章"
  );
});
