import assert from "node:assert/strict";
import { build } from "esbuild";
import test from "node:test";
import { fileURLToPath } from "node:url";

const { outputFiles: [bundle] } = await build({
  stdin: {
    contents: `export { missionInputPreset, normalizeMissionPresets, parseDagMissionInputs } from "./src/components/SwarmWarRoomModal";
               export { executeDagMission, setStoredAuthToken } from "./src/api";`,
    resolveDir: fileURLToPath(new URL("../", import.meta.url)),
  },
  bundle: true,
  platform: "browser",
  format: "esm",
  write: false,
});
const {
  missionInputPreset, normalizeMissionPresets, parseDagMissionInputs, executeDagMission, setStoredAuthToken,
} = await import(`data:text/javascript;base64,${Buffer.from(bundle.text).toString("base64")}`);

test("only an unchanged selection from the current server list supplies a preset ID", () => {
  const presets = normalizeMissionPresets({ presets: [
    { preset_id: "preset_observatory", mission_title: "Sky survey", mission_brief: "Check survey data" },
    { preset_id: "preset_archive", mission_title: "Archive", mission_brief: "Audit observation logs" },
  ] });
  const [survey, archive] = presets;
  const selectedId = (selected, title = selected.mission_title, brief = selected.mission_brief, available = presets) =>
    missionInputPreset(selected, available, title, brief);
  assert.equal(selectedId(survey), "preset_observatory");
  assert.equal(selectedId(archive), "preset_archive");
  assert.equal(selectedId(survey, "Custom title"), undefined);
  assert.equal(selectedId(survey, survey.mission_title, "Custom brief"), undefined);
  assert.equal(missionInputPreset(null, presets, survey.mission_title, survey.mission_brief), undefined);
  assert.equal(selectedId(survey, survey.mission_title, survey.mission_brief, normalizeMissionPresets(null)), undefined);
  const [fallback] = normalizeMissionPresets(null);
  assert.equal(selectedId(fallback), undefined);
  const [unidentified] = normalizeMissionPresets([{ mission_title: "Sample", mission_brief: "Example" }]);
  assert.equal(selectedId(unidentified, "Sample", "Example", [unidentified]), undefined);
});

test("custom metrics preserve explicit zero and forward requirements without inventing metrics", async (t) => {
  const inputs = parseDagMissionInputs("quantity=12\navailable_stock=0\nunit_price=1.5e2", "quantity, transfer_qty，quantity");
  assert.deepEqual({ ...inputs.metrics }, { quantity: 12, available_stock: 0, unit_price: 150 });
  assert.deepEqual(inputs.requirements, ["quantity", "transfer_qty"]);
  let request;
  t.mock.method(globalThis, "fetch", async (url, init) => {
    request = { url, body: JSON.parse(init.body) };
    return Response.json({ status: "PLAN_READY" });
  });
  setStoredAuthToken("test-token");
  t.after(() => setStoredAuthToken(null));
  await executeDagMission({ mission_title: "Staging plan", mission_brief: "Plan a transfer", ...inputs });
  assert.match(request.url, /\/api\/v1\/missions\/execute-dag$/);
  assert.deepEqual(request.body.metrics, { quantity: 12, available_stock: 0, unit_price: 150 });
  assert.deepEqual(request.body.requirements, ["quantity", "transfer_qty"]);
  assert.equal(request.body.preset_id, undefined);
});

test("invalid custom numeric fields give line-specific feedback", () => {
  for (const text of ["quantity=-1", "quantity=Infinity", "quantity=1e400", "quantity=", "quantity=0x01", "quantity=1=2"]) {
    assert.match(parseDagMissionInputs(`stock=1\n${text}`, "").error, /第 2 行/);
  }
  assert.match(parseDagMissionInputs("quantity=1\nquantity=2", "").error, /重复/);
  assert.match(parseDagMissionInputs("", "unit price").error, /必需字段/);
});
