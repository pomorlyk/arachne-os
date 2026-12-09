import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const entry = path.join(root, ".tmp_m38_entry.ts");
const bundle = path.join(root, ".tmp_m38_bundle.mjs");

fs.writeFileSync(
  entry,
  'export { ExecutiveThreeCardSummary } from "./src/components/deck/ExecutiveThreeCardSummary"; export { ExecutiveControlDeck } from "./src/components/ExecutiveControlDeck"; export { renderToStaticMarkup } from "react-dom/server"; export { createElement } from "react";'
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

test.after(() => {
  fs.unlinkSync(entry);
  fs.unlinkSync(bundle);
});

test("M38: ExecutiveThreeCardSummary renders the 3 executive KPI cards and view mode toggle", () => {
  const html = mod.renderToStaticMarkup(
    mod.createElement(mod.ExecutiveThreeCardSummary, {
      viewMode: "simple",
      onChangeViewMode: () => {},
      onSelectTab: () => {},
      overview: {
        role_view: "boss",
        current_user: {
          user_id: "boss_wu",
          name: "吴总",
          title: "CEO",
          role_view: "boss",
          slot_id: "SLOT_BOSS",
          employee_view: { skill_tags: [], saved_hours: 12.5, evolution_contributions: [], innovation_bonus: 10 },
        },
        vault_health: { intact: true, total_records: 8, head_hash: "h", broken_at_seq: null, error_reason: "" },
        chat_history: [],
        pending_cards: [{ card_id: "C1" }],
        pending_approval_cards: [{ card_id: "C2" }],
        board_resolutions: [{ resolution_id: "R1", status: "PENDING_BOSS", agenda: "A", weighted_score: 80, recommended_action: "APPROVE" }],
        all_profiles: [
          {
            user_id: "emp1",
            name: "张一",
            title: "专员",
            role_view: "employee",
            slot_id: "SLOT_1",
            employee_view: { skill_tags: [], saved_hours: 18.0, evolution_contributions: [], innovation_bonus: 5 },
            management_view: { boundary_probes: 3 },
          },
        ],
        all_balls: [{ ball_id: "SK1", ball_type: "SKILL", status: "ACTIVE" }],
      },
      custody: { pending_subordinate_requests: [{ request_id: "REQ1" }] },
    })
  );

  for (const label of [
    "1. 今日待您拍板",
    "4 项待裁决",
    "2. AI 提效账本",
    "18.0h 累计省时",
    "3. 风险拦截至账",
    "3 次拦截 · WORM 完整",
    "简洁视图",
    "专家模式",
  ]) {
    assert.ok(html.includes(label), `Missing expected UI text: ${label}`);
  }
});

test("M38: vite.config.ts splits heavy vendor chunks and App/ClusterOperationsBar use React.lazy", () => {
  const viteCfg = fs.readFileSync(path.join(root, "vite.config.ts"), "utf-8");
  assert.ok(viteCfg.includes("/tmp/arachne-vite-cache"), "vite cacheDir must stay in /tmp/arachne-vite-cache");
  assert.ok(viteCfg.includes("manualChunks"), "vite.config.ts must define manualChunks");
  assert.ok(viteCfg.includes("vendor-xyflow"), "must isolate @xyflow into vendor-xyflow chunk");

  const appSrc = fs.readFileSync(path.join(root, "src/App.tsx"), "utf-8");
  assert.ok(appSrc.includes("React.lazy"), "App.tsx must use React.lazy for heavy panels");

  const barSrc = fs.readFileSync(path.join(root, "src/components/ClusterOperationsBar.tsx"), "utf-8");
  assert.ok(barSrc.includes("React.lazy"), "ClusterOperationsBar.tsx must lazy-load studio modals");
});

test("M38: built frontend entry bundle dist/assets/index-*.js stays strictly < 280 kB", () => {
  const assetsDir = path.join(root, "dist", "assets");
  assert.ok(fs.existsSync(assetsDir), "dist/assets must exist (run npm run build first)");
  const files = fs.readdirSync(assetsDir);
  const entryJs = files.find((f) => /^index-[^.]+\.js$/.test(f));
  assert.ok(entryJs, `Entry bundle index-*.js not found in ${assetsDir}`);
  const sizeBytes = fs.statSync(path.join(assetsDir, entryJs)).size;
  assert.ok(sizeBytes < 280 * 1024, `Entry bundle ${entryJs} is ${(sizeBytes / 1024).toFixed(2)} KiB (>= 280 kB limit)`);
});
