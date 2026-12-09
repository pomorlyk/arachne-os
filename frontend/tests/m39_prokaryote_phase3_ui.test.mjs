import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const entry = path.join(root, ".tmp_m39_entry.ts");
const bundle = path.join(root, ".tmp_m39_bundle.mjs");

fs.writeFileSync(
  entry,
  'export * as api from "./src/api"; export { ConnectorsPanel } from "./src/components/ConnectorsPanel"; export { renderToStaticMarkup } from "react-dom/server"; export { createElement } from "react";'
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

test("M39: ConnectorsPanel renders enterprise protocol options and DLQ safe replay panel", () => {
  const src = fs.readFileSync(path.join(root, "src/components/ConnectorsPanel.tsx"), "utf-8");
  for (const expected of [
    "WECOM_AES_CALLBACK",
    "TAX_INVOICE",
    "ERP_SYNC",
    "死信重放台（DLQ）",
    "安全重放",
  ]) {
    assert.ok(src.includes(expected), `ConnectorsPanel missing expected M39 token: ${expected}`);
  }

  const html = mod.renderToStaticMarkup(
    mod.createElement(mod.ConnectorsPanel, {
      slots: [{ slot_id: "SLOT_FIN_01", slot_name: "财税开票中心", department: "财务部" }],
      departments: ["财务部"],
    })
  );
  assert.ok(html.includes("企微 AES 加密回调"));
  assert.ok(html.includes("诺诺 / 百望数电专票"));
  assert.ok(html.includes("金蝶 / 旺店通 ERP 锁库"));
  assert.ok(html.includes("死信重放台（DLQ）与厂商协议插件"));
});

test("M39: api.ts exports replayDeadLetterDispatch targeting /api/v1/connectors/dispatches/.../replay", async () => {
  assert.equal(typeof mod.api.replayDeadLetterDispatch, "function");
  const originalFetch = globalThis.fetch;
  let capturedUrl = "";
  let capturedMethod = "";

  mod.api.setStoredAuthToken("m39-test-token");
  globalThis.fetch = async (url, init = {}) => {
    capturedUrl = String(url);
    capturedMethod = String(init.method || "GET");
    return new Response(
      JSON.stringify({
        replayed: true,
        dispatch_id: "CARD_DLQ_UI_1",
        card_id: "CARD_DLQ_UI_1",
        dlq_status: "REPLAYED",
        replayed_count: 1,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  try {
    const res = await mod.api.replayDeadLetterDispatch("CARD_DLQ_UI_1");
    assert.equal(capturedUrl, "https://enterprise.example/api/v1/connectors/dispatches/CARD_DLQ_UI_1/replay");
    assert.equal(capturedMethod, "POST");
    assert.equal(res.replayed, true);
    assert.equal(res.dlq_status, "REPLAYED");
  } finally {
    globalThis.fetch = originalFetch;
    mod.api.setStoredAuthToken(null);
  }
});
