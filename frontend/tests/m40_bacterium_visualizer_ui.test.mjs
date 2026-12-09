import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const entry = path.join(root, ".tmp_m40_entry.ts");
const bundle = path.join(root, ".tmp_m40_bundle.mjs");

fs.writeFileSync(
  entry,
  'export { BacteriumJourneyTracker, BACTERIUM_STATIONS, deriveBacteriumJourney } from "./src/components/BacteriumJourneyTracker"; export { renderToStaticMarkup } from "react-dom/server"; export { createElement } from "react";'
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
  ],
  { stdio: "pipe" }
);

const mod = await import(pathToFileURL(bundle).href);

test.after(() => {
  fs.unlinkSync(entry);
  fs.unlinkSync(bundle);
});

const baseOverview = {
  role_view: "boss",
  current_user: {
    user_id: "u1",
    name: "张总",
    title: "CEO",
    role_view: "boss",
    slot_id: "SLOT_BOSS",
    employee_view: { skill_tags: [], saved_hours: 4, evolution_contributions: [], innovation_bonus: 2 },
  },
  vault_health: { intact: true, total_records: 4, head_hash: "h", broken_at_seq: null, error_reason: "" },
  chat_history: [],
  tickets: [],
  pending_cards: [],
  pending_approval_cards: [],
  board_resolutions: [],
};

test("M40: deriveBacteriumJourney maps idle, sensing, human suspension, mitosis, alert & demo stages", () => {
  const idle = mod.deriveBacteriumJourney({ overview: baseOverview, prokaryoteStatus: null, custody: null });
  assert.equal(idle.currentStation.id, "DORMANT");
  assert.equal(idle.nextStation.id, "SENSING");

  const chatBusy = mod.deriveBacteriumJourney({ overview: baseOverview, prokaryoteStatus: null, custody: null, busyAction: "chat" });
  assert.equal(chatBusy.currentStation.id, "SENSING");
  assert.equal(chatBusy.nextStation.id, "METABOLIZING");

  const mitosis = mod.deriveBacteriumJourney({
    overview: baseOverview,
    prokaryoteStatus: {
      tuples: { "T_1": { state: "OPEN", case_epoch: 1, frozen: false } },
      wakeup_queue_len: 1,
      pending_wakeups: [{ wakeup_id: "W1" }],
      processed_wakeups_count: 0,
      ingested_docs_count: 1,
      ledger: { limit: "100", used: "1", free: "99", frozen: false },
      audit_counters: {},
    },
    custody: null,
  });
  assert.equal(mitosis.currentStation.id, "MITOSIS_WAIT");
  assert.equal(mitosis.nextStation.id, "SUSPENDED");

  const suspended = mod.deriveBacteriumJourney({
    overview: { ...baseOverview, pending_approval_cards: [{ card_id: "C1" }] },
    prokaryoteStatus: null,
    custody: null,
  });
  assert.equal(suspended.currentStation.id, "SUSPENDED");
  assert.equal(suspended.nextStation.id, "COMPLETED");

  const frozen = mod.deriveBacteriumJourney({
    overview: baseOverview,
    prokaryoteStatus: {
      tuples: {},
      wakeup_queue_len: 0,
      pending_wakeups: [],
      processed_wakeups_count: 0,
      ingested_docs_count: 0,
      ledger: { limit: "100", used: "1", free: "99", frozen: true },
      audit_counters: { emp_test: 1 },
    },
    custody: null,
  });
  assert.equal(frozen.alertMode, true);
  assert.match(frozen.whereNowText, /E13 账本已锁定/);

  const demo = mod.deriveBacteriumJourney({ overview: baseOverview, prokaryoteStatus: null, custody: null, demoStep: 5 });
  assert.equal(demo.isDemoMode, true);
  assert.equal(demo.currentStation.id, "COMPLETED");
  assert.equal(demo.nextStation.id, "DORMANT");
});

test("M40: BacteriumJourneyTracker renders accessible bacterium SVG, controls, and reduced-motion CSS", () => {
  const html = mod.renderToStaticMarkup(
    mod.createElement(mod.BacteriumJourneyTracker, {
      overview: { ...baseOverview, pending_approval_cards: [{ card_id: "C1" }] },
      prokaryoteStatus: {
        tuples: {},
        wakeup_queue_len: 0,
        pending_wakeups: [],
        processed_wakeups_count: 0,
        ingested_docs_count: 2,
        ledger: { limit: "100", used: "2", free: "98", frozen: false },
        audit_counters: {},
        plasmid_counts: { builtin: 5, enterprise: 5, total: 10 },
      },
      custody: null,
      busyAction: null,
      stageView: "stream",
    })
  );

  assert.ok(html.includes('role="img"'), "Bacterium SVG must expose role='img'");
  assert.ok(html.includes("<title>原核小细菌实时状态图示</title>"), "SVG must contain accessible <title>");
  assert.ok(html.includes("小细菌现在在：人工黑盒工作台"), "Must show human-friendly current location");
  assert.ok(html.includes("下一步往哪走："), "Must explain where AI goes next");
  assert.ok(html.includes("带小菌跑一圈"), "Must include interactive demo button");
  assert.ok(html.includes("暂停动画"), "Must include pause animation button");
  assert.equal(html.includes("aria-pressed"), false, "Pause/Play toggle must not set aria-pressed alongside changing label");
  assert.ok(html.includes("10 枚质粒 · 7 MCP · 能量 98"));

  const css = fs.readFileSync(path.join(root, "src/index.css"), "utf-8");
  assert.ok(css.includes("@media (prefers-reduced-motion: no-preference)"), "Animations must respect prefers-reduced-motion");
  assert.ok(css.includes(".bacterium-glide"), "index.css must define .bacterium-glide compositor transition");
});
