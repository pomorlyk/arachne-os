import {
  AccountDirectoryEntry,
  AdversarialDebateResponse,
  AutonomousPatrolResponse,
  BallDecomposeResponse,
  ClusterSnapshotMetadata,
  CrucibleReportsHistoryResponse,
  DagMissionExecutionResponse,
  DaySimulationStatus,
  EnterpriseDeployResponse,
  EnterpriseDocumentIngestResponse,
  EnterpriseIngestSampleItem,
  FacadeBotType,
  GenesisTemplateItem,
  LifecycleActionResponse,
  LifecycleCatalogResponse,
  LifecycleHealthScanResponse,
  LLMProbeResponse,
  LLMRuntimeConfigPayload,
  LLMRuntimeConfigResponse,
  LLMTelemetrySnapshot,
  MissionPresetItem,
  MissionsHistoryResponse,
  ProkaryoteStatusPayload,
  RedlinePenetrationResponse,
  RoleViewType,
  SkillStressTestResponse,
  SnapshotRestoreResponse,
  UnifiedOverviewPayload,
} from "./types";

export const API_BASE = (import.meta.env?.VITE_API_BASE_URL ?? "").replace(/\/$/, "");
export function getWebSocketUrl(): string {
  const origin = typeof location !== "undefined" ? location.origin : "http://localhost:5173";
  const url = new URL(`${API_BASE}/ws/events`, origin);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.toString();
}
export class ApiError extends Error {
  constructor(message: string, public readonly status: number) { super(message); this.name = "ApiError"; }
}
export class AuthenticationError extends ApiError {
  constructor(message = "登录已失效，请重新登录。") { super(message, 401); this.name = "AuthenticationError"; }
}
const authInvalidationListeners = new Set<() => void>();
export function onAuthenticationRequired(listener: () => void): () => void {
  authInvalidationListeners.add(listener);
  return () => { authInvalidationListeners.delete(listener); };
}
export function invalidateAuthentication(): void {
  setStoredAuthToken(null);
  authInvalidationListeners.forEach(listener => listener());
}
export const AUTH_TOKEN_STORAGE_KEY = "arachne_auth_token_v1";
export const AUTH_TOKEN_POOL_STORAGE_KEY = "arachne_auth_token_pool_v1";

let memoryAuthToken: string | null = null;
let lastAuthenticatedUserId: string | null = null;
const memoryTokenPool: Record<string, string> = {};

export function getStoredTokenPool(): Record<string, string> {
  const pool: Record<string, string> = { ...memoryTokenPool };
  try {
    if (typeof localStorage !== "undefined") {
      const raw = localStorage.getItem(AUTH_TOKEN_POOL_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") {
          for (const [k, v] of Object.entries(parsed)) {
            if (typeof v === "string" && v.trim()) {
              pool[k] = v.trim();
              memoryTokenPool[k] = v.trim();
            }
          }
        }
      }
    }
  } catch {
    // Ignore storage access failures
  }
  return pool;
}

export function saveAccountTokenToPool(userId: string, token: string): void {
  if (!userId || !token?.trim()) return;
  const clean = token.trim();
  lastAuthenticatedUserId = userId;
  memoryTokenPool[userId] = clean;
  try {
    if (typeof localStorage !== "undefined") {
      const pool = getStoredTokenPool();
      pool[userId] = clean;
      localStorage.setItem(AUTH_TOKEN_POOL_STORAGE_KEY, JSON.stringify(pool));
    }
  } catch {
    // Ignore storage access failures
  }
}

export function removeAccountTokenFromPool(userId: string): void {
  if (!userId) return;
  delete memoryTokenPool[userId];
  try {
    if (typeof localStorage !== "undefined") {
      const pool = getStoredTokenPool();
      delete pool[userId];
      localStorage.setItem(AUTH_TOKEN_POOL_STORAGE_KEY, JSON.stringify(pool));
    }
  } catch {
    // Ignore storage access failures
  }
}

export function getStoredAuthToken(): string | null {
  if (memoryAuthToken) {
    return memoryAuthToken;
  }
  try {
    if (typeof localStorage !== "undefined") {
      const stored = localStorage.getItem(AUTH_TOKEN_STORAGE_KEY);
      if (stored) {
        memoryAuthToken = stored;
        return stored;
      }
    }
  } catch {
    // Ignore storage access failures in headless/Node environments
  }
  return null;
}

export function setStoredAuthToken(token: string | null): void {
  const clean = token && token.trim() ? token.trim() : null;
  memoryAuthToken = clean;
  try {
    if (typeof localStorage !== "undefined") {
      if (clean) {
        localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, clean);
      } else {
        localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
      }
    }
  } catch {
    // Ignore storage access failures in headless/Node environments
  }
}

/** Best-effort extraction of user_id from a JWT token payload for token pool sync. */
function tryExtractUserIdFromToken(token: string): string | null {
  try {
    const parts = token.split(".");
    if (parts.length < 2) return null;
    const payload = JSON.parse(atob(parts[1].replace(/-/g, "+").replace(/_/g, "/")));
    return typeof payload?.user_id === "string" ? payload.user_id
      : typeof payload?.sub === "string" ? payload.sub
      : null;
  } catch {
    return null;
  }
}

/** After token rotation, sync the new token into the pool if a user_id is available. */
function handleTokenRotation(newToken: string): void {
  const previousToken = getStoredAuthToken();
  let matchedUserId: string | null = null;
  if (previousToken) {
    const pool = getStoredTokenPool();
    for (const [uid, tok] of Object.entries(pool)) {
      if (tok === previousToken) {
        matchedUserId = uid;
        break;
      }
    }
  }
  setStoredAuthToken(newToken);
  const userId =
    matchedUserId ||
    tryExtractUserIdFromToken(newToken) ||
    lastAuthenticatedUserId;
  if (userId) saveAccountTokenToPool(userId, newToken);
}

export function buildAuthHeaders(extra?: HeadersInit): Record<string, string> {
  const merged: Record<string, string> = {};
  if (extra) {
    if (typeof Headers !== "undefined" && extra instanceof Headers) {
      extra.forEach((value, key) => {
        merged[key] = value;
      });
    } else if (Array.isArray(extra)) {
      for (const [key, value] of extra) {
        merged[key] = value;
      }
    } else {
      Object.assign(merged, extra);
    }
  }
  const token = getStoredAuthToken();
  if (token && !merged.Authorization && !merged.authorization) {
    merged.Authorization = `Bearer ${token}`;
  }
  return merged;
}

export async function authFetch(
  input: string,
  init: RequestInit = {},
  allowHttpErrors = false
): Promise<Response> {
  const token = getStoredAuthToken();
  if (!token) {
    invalidateAuthentication();
    throw new AuthenticationError("请先登录后再执行此操作。");
  }
  const res = await fetch(input, { ...init, headers: buildAuthHeaders(init.headers) });
  if (res.status === 401) {
    // An old request must never revoke a newer login.
    if (getStoredAuthToken() === token) invalidateAuthentication();
    throw new AuthenticationError();
  }
  if (!res.ok && !allowHttpErrors) {
    const error = await res.clone().json().catch(() => ({}));
    let detail = "请求未能完成，请稍后重试。";
    if (typeof error.detail === "string" && error.detail.trim()) {
      detail = error.detail.trim();
    } else if (Array.isArray(error.detail) && error.detail.length > 0) {
      detail = error.detail
        .map((item: { msg?: string }) => item?.msg || "输入格式不匹配")
        .join("；");
    } else if (typeof error.message === "string" && error.message.trim()) {
      detail = error.message.trim();
    }
    throw new ApiError(detail, res.status);
  }
  return res;
}

export async function fetchCurrentAccount(): Promise<AccountDirectoryEntry> {
  const res = await authFetch(`${API_BASE}/api/v1/auth/me`);
  const data = await res.json();
  if (!data.account?.user_id || !data.account?.role_view) throw new Error("登录身份响应不完整，请重试。");
  const currentToken = getStoredAuthToken();
  if (currentToken) {
    saveAccountTokenToPool(data.account.user_id, currentToken);
  }
  return data.account;
}

export function deriveDepartmentTabs(
  accounts: Array<{ department?: string }>
): Array<{ key: string; label: string }> {
  const counts = new Map<string, number>();
  for (const acc of accounts) {
    const dept = (acc.department || "").trim();
    if (!dept) continue;
    counts.set(dept, (counts.get(dept) ?? 0) + 1);
  }
  const tabs: Array<{ key: string; label: string }> = [
    { key: "ALL", label: `全部 (${accounts.length})` },
  ];
  for (const [dept, count] of counts.entries()) {
    tabs.push({ key: dept, label: `${dept} (${count})` });
  }
  return tabs;
}

export async function fetchOverview(
  roleView: RoleViewType,
  userId: string
): Promise<UnifiedOverviewPayload> {
  const res = await authFetch(
    `${API_BASE}/api/v1/state/overview?role_view=${encodeURIComponent(roleView)}&user_id=${encodeURIComponent(userId)}`
  );
  if (!res.ok) {
    throw new Error(`Overview request failed: ${res.status}`);
  }
  return res.json();
}

export async function sendChatMessage(params: {
  sender_id: string;
  role_view: RoleViewType;
  facade_bot: FacadeBotType;
  chat_type?: "SINGLE" | "GROUP";
  content: string;
  raw_wechat_forward?: string[];
  requested_effect?: "business_execution";
  subject_ref?: string;
}) {
  const res = await authFetch(`${API_BASE}/api/v1/chat/message`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      chat_type: "SINGLE",
      raw_wechat_forward: [],
      ...params,
    }),
  });
  return res.json();
}

export async function submitHumanToolCard(params: {
  actor_user_id: string;
  card_id: string;
  submitted_output: Record<string, unknown>;
}) {
  const res = await authFetch(`${API_BASE}/api/v1/human-tool/submit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  }, true);
  const data = await res.json();
  return { status: res.status, data };
}

export async function proposeEvolutionSkill(params: {
  proposer_id: string;
  natural_instruction: string;
}) {
  const res = await authFetch(`${API_BASE}/api/v1/evolution/propose`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return res.json();
}

export async function triggerSwarmDrill(params: {
  mode: "BURST_PAD" | "HALLUCINATION_FAULT" | "DEHYDRATE_IDLE" | "BORROW_BALL";
  parent_node_id?: string;
  burst_count?: number;
  subtree_root_id?: string;
}) {
  const res = await authFetch(`${API_BASE}/api/v1/swarm/inject-burst`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return res.json();
}

export async function conveneBoard(params?: {
  agenda?: string;
  target_slot_id?: string;
  force_security_veto?: boolean;
}) {
  const res = await authFetch(`${API_BASE}/api/v1/board/convene`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params ?? {}),
  });
  return res.json();
}

export async function decideBoardTransition(params: {
  resolution_id: string;
  approve: boolean;
}) {
  const res = await authFetch(`${API_BASE}/api/v1/board/approve-transition`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json();
    throw new Error(err.detail || "操作被拦截");
  }
  return res.json();
}

export async function executeVaultRollback(params: {
  scope: "LOCAL" | "GLOBAL";
  subtree_root_id?: string;
  reason: string;
}) {
  const res = await authFetch(`${API_BASE}/api/v1/vault/rollback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return res.json();
}

export async function fetchSimulationStatus(): Promise<DaySimulationStatus> {
  const res = await authFetch(`${API_BASE}/api/v1/simulation/status`);
  return res.json();
}

export async function stepSimulation(): Promise<DaySimulationStatus> {
  const res = await authFetch(`${API_BASE}/api/v1/simulation/step`, {
    method: "POST",
  });
  return res.json();
}

export async function runFullDaySimulation(): Promise<DaySimulationStatus> {
  const res = await authFetch(`${API_BASE}/api/v1/simulation/run-full-day`, {
    method: "POST",
  });
  return res.json();
}

export async function resetDaySimulation(): Promise<DaySimulationStatus> {
  const res = await authFetch(`${API_BASE}/api/v1/simulation/reset`, {
    method: "POST",
  });
  return res.json();
}

export async function fetchLLMTelemetry(): Promise<LLMTelemetrySnapshot> {
  const res = await authFetch(`${API_BASE}/api/v1/llm/telemetry`);
  return res.json();
}

export async function fetchAuthAccounts() {
  const res = await fetch(`${API_BASE}/api/v1/auth/accounts`);
  if (!res.ok) throw new ApiError(`人员名录加载失败 (HTTP ${res.status})`, res.status);
  return res.json();
}

export async function loginAccount(username: string, password: string) {
  const res = await fetch(`${API_BASE}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "登录失败");
  }
  const data = await res.json();
  if (typeof data?.token === "string" && data.token) {
    setStoredAuthToken(data.token);
  }
  try {
    if (!getStoredAuthToken()) throw new AuthenticationError("登录响应缺少凭证。");
    return { ...data, account: await fetchCurrentAccount() };
  } catch (error) {
    setStoredAuthToken(null);
    throw error;
  }
}

export async function logoutAccount(): Promise<{ ok?: boolean }> {
  const token = getStoredAuthToken();
  try {
    const res = await authFetch(`${API_BASE}/api/v1/auth/logout`, {
      method: "POST",
    });
    if (res.ok) {
      return await res.json().catch(() => ({ ok: true }));
    }
    return { ok: false };
  } finally {
    if (getStoredAuthToken() === token) setStoredAuthToken(null);
  }
}

export async function fetchCustodyOverview(userId: string) {
  const res = await authFetch(
    `${API_BASE}/api/v1/custody/overview?user_id=${encodeURIComponent(userId)}`
  );
  if (!res.ok) throw new Error("Failed to load custody overview");
  return res.json();
}

export async function requestBallAccess(params: {
  requester_id: string;
  ball_id: string;
  grant_mode: "LEASE_TTL" | "PERMANENT";
  ttl_minutes: number;
  reason: string;
}) {
  const res = await authFetch(`${API_BASE}/api/v1/custody/requests`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "申请失败");
  }
  return res.json();
}

export async function decideBallRequest(
  requestId: string,
  params: { actor_user_id: string; approve: boolean; comment?: string }
) {
  const res = await authFetch(
    `${API_BASE}/api/v1/custody/requests/${encodeURIComponent(requestId)}/decide`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
    }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "审批失败");
  }
  return res.json();
}

export async function directGrantBall(params: {
  leader_user_id: string;
  target_slot_id: string;
  ball_id: string;
  grant_mode: "LEASE_TTL" | "PERMANENT";
  ttl_minutes?: number;
}) {
  const res = await authFetch(`${API_BASE}/api/v1/custody/grant`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "派发失败");
  }
  return res.json();
}

export async function revokeBallFromSlot(params: {
  leader_user_id: string;
  target_slot_id: string;
  ball_id: string;
}) {
  const res = await authFetch(`${API_BASE}/api/v1/custody/revoke`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "收回失败");
  }
  return res.json();
}

export async function fetchGenesisTemplates(): Promise<{
  templates?: GenesisTemplateItem[];
  [key: string]: unknown;
} | GenesisTemplateItem[]> {
  const res = await authFetch(`${API_BASE}/api/v1/genesis/templates`);
  if (!res.ok) {
    throw new Error(`获取行业模板失败: ${res.status}`);
  }
  return res.json();
}

export async function deployEnterpriseBlueprint(params: {
  enterprise_name: string;
  business_description: string;
  reset_existing: boolean;
}): Promise<EnterpriseDeployResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/genesis/deploy-enterprise`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "企业集群空投孵化失败");
  }
  return res.json();
}

export async function decomposeOrSplitBalls(params: {
  actor_user_id: string;
  raw_policy_text?: string;
  target_ball_id?: string;
}): Promise<BallDecomposeResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/genesis/decompose`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "能力模块拆分执行失败");
  }
  return res.json();
}

export async function triggerAutonomousPatrol(params?: {
  actor_user_id?: string;
}): Promise<AutonomousPatrolResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/genesis/autonomous-patrol`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params ?? {}),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "集群自主能动巡检执行失败");
  }
  return res.json();
}

// ============================================================================
// Phase 3 (v5.0) API Clients: Pillar 1 (Missions), Pillar 2 (Crucible), Pillar 3 (Ingest & Snapshots)
// ============================================================================

// Pillar 1: Multi-Agent DAG Missions & Adversarial Debate (/api/v1/missions/*)
export async function fetchMissionPresets(): Promise<
  { presets?: MissionPresetItem[];[key: string]: unknown } | MissionPresetItem[]
> {
  const res = await authFetch(`${API_BASE}/api/v1/missions/presets`);
  if (!res.ok) {
    throw new Error(`获取战役预设失败: ${res.status}`);
  }
  return res.json();
}

export async function executeDagMission(params: {
  mission_title: string;
  mission_brief: string;
  preset_id?: string;
  metrics?: Record<string, number>;
  requirements?: string[];
  initiator_account_id?: string | null;
  max_debate_rounds?: number;
  auto_execute_skills?: boolean;
}): Promise<DagMissionExecutionResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/missions/execute-dag`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      max_debate_rounds: 2,
      auto_execute_skills: true,
      ...params,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "跨部门协同任务执行失败");
  }
  return res.json();
}

export async function runAdversarialDebate(params: {
  topic: string;
  proposer_slot_id: string;
  reviewer_slot_id: string;
  arbiter_slot_id?: string | null;
  rounds?: number;
}): Promise<AdversarialDebateResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/missions/adversarial-debate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      rounds: 3,
      ...params,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "多岗位联合会审执行失败");
  }
  return res.json();
}

export async function fetchMissionsHistory(): Promise<
  MissionsHistoryResponse | Array<Record<string, unknown>>
> {
  const res = await authFetch(`${API_BASE}/api/v1/missions/history`);
  if (!res.ok) {
    throw new Error(`获取协同与会审历史失败: ${res.status}`);
  }
  return res.json();
}

// Pillar 2: Red-Blue Adversarial Crucible & Redline Penetration (/api/v1/crucible/*)
export async function stressTestSkillInCrucible(params: {
  ball_id: string;
  attack_intensity?: "STANDARD" | "EXTREME";
  auto_heal?: boolean;
  max_generations?: number;
}): Promise<SkillStressTestResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/crucible/stress-test-skill`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      attack_intensity: "EXTREME",
      auto_heal: true,
      max_generations: 3,
      ...params,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "业务工具压力验证执行失败");
  }
  return res.json();
}

export async function runRedlinePenetrationAudit(params: {
  target_slot_id: string;
  attack_count?: number;
}): Promise<RedlinePenetrationResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/crucible/redline-penetration`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      attack_count: 4,
      ...params,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "岗位合规边界审计执行失败");
  }
  return res.json();
}

export async function fetchCrucibleReports(): Promise<
  CrucibleReportsHistoryResponse | Array<Record<string, unknown>>
> {
  const res = await authFetch(`${API_BASE}/api/v1/crucible/reports`);
  if (!res.ok) {
    throw new Error(`获取质量与合规审计报告失败: ${res.status}`);
  }
  return res.json();
}

// Pillar 3: Enterprise Document Ingestor & Snapshot Time-Machine (/api/v1/ingest/* & /api/v1/snapshots/*)
export async function fetchIngestSamples(): Promise<
  | { samples?: EnterpriseIngestSampleItem[];[key: string]: unknown }
  | EnterpriseIngestSampleItem[]
> {
  const res = await authFetch(`${API_BASE}/api/v1/ingest/samples`);
  if (!res.ok) {
    throw new Error(`获取企业样本数据失败: ${res.status}`);
  }
  return res.json();
}

export async function ingestEnterpriseDocument(params: {
  doc_title: string;
  doc_format: "CSV" | "JSON" | "CONTRACT_MD" | "AUTO";
  raw_content: string;
  target_department: string;
  target_slot_id?: string | null;
  auto_forge_query_skill?: boolean;
}): Promise<EnterpriseDocumentIngestResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/ingest/document`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      auto_forge_query_skill: true,
      ...params,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "企业文档与台账解析导入失败");
  }
  return res.json();
}

export async function fetchClusterSnapshots(): Promise<
  | { snapshots?: ClusterSnapshotMetadata[];[key: string]: unknown }
  | ClusterSnapshotMetadata[]
> {
  const res = await authFetch(`${API_BASE}/api/v1/snapshots/list`);
  if (!res.ok) {
    throw new Error(`获取集群快照列表失败: ${res.status}`);
  }
  return res.json();
}

export async function saveClusterSnapshot(params: {
  label: string;
  note: string;
}): Promise<ClusterSnapshotMetadata> {
  const res = await authFetch(`${API_BASE}/api/v1/snapshots/save`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "保存集群状态快照失败");
  }
  return res.json();
}

export async function restoreClusterSnapshot(params: {
  snapshot_id: string;
}): Promise<SnapshotRestoreResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/snapshots/restore`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "回滚恢复集群快照失败");
  }
  return res.json();
}

export async function deleteClusterSnapshot(snapshotId: string): Promise<{
  deleted: boolean;
  snapshot_id: string;
}> {
  const res = await authFetch(
    `${API_BASE}/api/v1/snapshots/${encodeURIComponent(snapshotId)}`,
    { method: "DELETE" }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "删除集群快照失败");
  }
  return res.json();
}

// ============================================================================
// v7.0 Capability Taxonomy & Lifecycle API (/api/v1/lifecycle/*)
// ============================================================================

export async function fetchLifecycleCatalog(
  userId: string
): Promise<LifecycleCatalogResponse> {
  const res = await authFetch(
    `${API_BASE}/api/v1/lifecycle/catalog?user_id=${encodeURIComponent(userId)}`
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "加载能力目录失败");
  }
  return res.json();
}

export async function fetchLifecycleHealthScan(
  userId: string
): Promise<LifecycleHealthScanResponse> {
  const res = await authFetch(
    `${API_BASE}/api/v1/lifecycle/health-scan?user_id=${encodeURIComponent(userId)}`
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "扫描冗余模块失败");
  }
  return res.json();
}

export async function incubateOrSplitModule(params: {
  actor_user_id: string;
  raw_policy_text?: string;
  target_ball_id?: string;
}): Promise<LifecycleActionResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/lifecycle/incubate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "能力拆分或孵化失败");
  }
  return res.json();
}

export async function reapOrMergeModule(params: {
  actor_user_id: string;
  action: "ARCHIVE" | "MERGE";
  target_ball_id: string;
  merge_into_ball_id?: string;
  reason?: string;
}): Promise<LifecycleActionResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/lifecycle/reap`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "模块清理或合并失败");
  }
  return res.json();
}

export async function autoSweepLifecycle(params: {
  actor_user_id: string;
}): Promise<LifecycleActionResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/lifecycle/auto-sweep`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "一键清理失败");
  }
  return res.json();
}

export async function restoreArchivedModule(params: {
  actor_user_id: string;
  ball_id: string;
  target_slot_id?: string;
  independent_approval?: boolean;
  approved_source_hash?: string;
  independent_samples?: Array<
    | { input_payload: Record<string, unknown>; expected_output: unknown }
    | { input?: string; output?: string; [key: string]: unknown }
  >;
}): Promise<LifecycleActionResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/lifecycle/restore`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "恢复模块失败");
  }
  return res.json();
}

export async function fetchCaveExplorationMap(): Promise<
  import("./types").CaveExplorationMapResponse
> {
  const res = await authFetch(`${API_BASE}/api/v1/exploration/map`);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "获取探索织网图谱失败");
  }
  return res.json();
}

export async function resetToEmptyShell(params: {
  enterprise_name?: string;
}): Promise<import("./types").CaveExplorationMapResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/exploration/empty-shell`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "重置空壳失败");
  }
  const data = await res.json();
  if (typeof data?.token === "string" && data.token) {
    handleTokenRotation(data.token);
  }
  return data;
}

export async function scoutOrganizationStructure(params: {
  enterprise_name: string;
  raw_org_material: string;
}): Promise<import("./types").CaveExplorationMapResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/exploration/scout`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "火把探路失败");
  }
  const data = await res.json();
  if (typeof data?.token === "string" && data.token) {
    handleTokenRotation(data.token);
  }
  return data;
}

export async function plantTorchAndWeave(params: {
  target_node_id: string;
  raw_sop_text?: string;
}): Promise<import("./types").CaveExplorationMapResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/exploration/plant-torch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "插火把照亮并织网失败");
  }
  const data = await res.json();
  if (typeof data?.token === "string" && data.token) {
    handleTokenRotation(data.token);
  }
  return data;
}

export async function provisionAccountPassword(
  userId: string,
  payload: { new_password: string }
): Promise<{ ok: boolean; user_id: string }> {
  const res = await authFetch(
    `${API_BASE}/api/v1/auth/accounts/${encodeURIComponent(userId)}/password`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "设置账号口令失败");
  }
  return res.json();
}

export async function handoverSlotOccupant(params: {
  actor_user_id?: string;
  target_slot_id: string;
  new_user_id: string;
  new_person_name: string;
  handover_mode: "RESIGN_HANDOVER" | "LEAVE_DELEGATION" | "TEMP_RELIEF";
  reason?: string;
  initial_password?: string;
}): Promise<{
  ok: boolean;
  target_slot_id: string;
  slot_name: string;
  handover_mode: string;
  previous_user_id: string;
  new_user_id: string;
  new_person_name: string;
  inherited_ball_ids: string[];
  inherited_ball_count: number;
  password_provisioned?: boolean;
  rehydrated_node_ids?: string[];
  reason: string;
}> {
  const res = await authFetch(`${API_BASE}/api/v1/custody/handover`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "岗位人员交接失败");
  }
  return res.json();
}

export async function toggleSpiderNodeLifecycle(params: {
  nodeId: string;
  action: "DEHYDRATE" | "REHYDRATE";
  role_view?: string;
  reason?: string;
}): Promise<{
  action: "DEHYDRATE" | "REHYDRATE";
  node: import("./types").SpiderNode;
  rehydrated_node_ids: string[];
}> {
  const res = await authFetch(
    `${API_BASE}/api/v1/swarm/nodes/${encodeURIComponent(params.nodeId)}/lifecycle`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        action: params.action,
        role_view: params.role_view,
        reason: params.reason ?? (params.action === "DEHYDRATE" ? "管理员手动脱水休眠" : "管理员手动热唤醒恢复"),
      }),
    }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "切换节点脱水/热唤醒状态失败");
  }
  return res.json();
}




export async function publishEvolutionCandidate(proposalId: string, params: {
  reviewer_id: string;
  approved_source_hash: string;
  independent_samples: Array<{ input_payload: Record<string, unknown>; expected_output: unknown }>;
}) {
  const res = await authFetch(`${API_BASE}/api/v1/evolution/candidates/${encodeURIComponent(proposalId)}/publish`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { detail?: string }).detail || "发布候选技能失败");
  }
  return res.json();
}

/** Load only endpoints authorized for the verified identity; simulation status is non-blocking. */
export async function fetchWorkspaceState(account: Pick<AccountDirectoryEntry, "user_id" | "role_view">) {
  const executive = account.role_view === "manager" || account.role_view === "boss";
  return Promise.all([
    fetchOverview(account.role_view, account.user_id),
    fetchCustodyOverview(account.user_id),
    executive ? fetchLLMTelemetry().catch(() => null) : Promise.resolve(null),
    executive ? fetchSimulationStatus().catch(() => null) : Promise.resolve(null),
  ]);
}

export async function submitShadowOutputReview(params: {
  ticket_id: string;
  human_final_text: string;
}): Promise<{
  ticket_id: string;
  reviewer_id: string;
  score: { similarity_ratio?: number; replaceability_score?: number; [key: string]: unknown };
}> {
  const res = await authFetch(`${API_BASE}/api/v1/scoring/shadow-reviews`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { detail?: string }).detail || "提交复核失败，请重试");
  }
  return res.json();
}

/** 获取记忆蒸馏候选知识卡片列表 */
export async function fetchMemoryCandidateBalls(): Promise<{
  candidate_balls?: import("./types").MemoryCandidateBallItem[];
  candidates?: import("./types").MemoryCandidateBallItem[];
  balls?: import("./types").MemoryCandidateBallItem[];
} | import("./types").MemoryCandidateBallItem[]> {
  const res = await authFetch(`${API_BASE}/api/v1/memory/candidate-balls`);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { detail?: string }).detail || "获取候选知识卡片失败");
  }
  return res.json();
}

/** 审批记忆蒸馏候选知识卡片 */
export async function decideMemoryCandidateBall(ballId: string, params: {
  approve: boolean;
  reviewer_id: string;
  comment?: string;
}): Promise<{
  ok?: boolean;
  status?: string;
  ball?: import("./types").MemoryCandidateBallItem;
  [key: string]: unknown;
}> {
  const res = await authFetch(`${API_BASE}/api/v1/memory/candidate-balls/${encodeURIComponent(ballId)}/decide`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ball_id: ballId,
      approve: params.approve,
      decision: params.approve ? "APPROVE" : "REJECT",
      reviewer_id: params.reviewer_id,
      reviewer_user_id: params.reviewer_id,
      actor_user_id: params.reviewer_id,
      comment: params.comment ?? (params.approve ? "独立复核通过，转正入库" : "独立复核未通过"),
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { detail?: string }).detail || "审批候选知识卡片失败");
  }
  return res.json();
}

/** 撤回织网点火把（将节点回退至灰色空壳探路态） */
export async function withdrawTorchFromNode(params: {
  target_node_id: string;
  reason?: string;
}): Promise<import("./types").CaveExplorationMapResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/exploration/withdraw-torch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      target_node_id: params.target_node_id,
      node_id: params.target_node_id,
      reason: params.reason ?? "撤回常驻火把，回退为灰色探路状态",
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { detail?: string }).detail || "撤回火把失败");
  }
  const data = await res.json();
  if (typeof data?.token === "string" && data.token) {
    handleTokenRotation(data.token);
  }
  return data;
}

/** 获取外部连接器列表、投递队列与健康状态（/api/v1/connectors/*） */
export async function fetchConnectorsOverview(): Promise<import("./types").ConnectorsOverviewPayload> {
  let rawConnectors: Record<string, unknown> = {};
  try {
    const res = await authFetch(`${API_BASE}/api/v1/connectors/bindings`, {}, true);
    if (res.ok) {
      rawConnectors = await res.json().catch(() => ({}));
    }
  } catch {
    // Graceful fallback if endpoint returns empty
  }

  const rawBindings = (rawConnectors as Record<string, unknown>).bindings;
  const bindingsSource: Record<string, unknown>[] = Array.isArray(rawConnectors)
    ? (rawConnectors as Record<string, unknown>[])
    : Array.isArray(rawBindings)
      ? (rawBindings as Record<string, unknown>[])
      : rawBindings && typeof rawBindings === "object"
        ? (Object.values(rawBindings) as Record<string, unknown>[])
        : [];

  const supportedTypes: string[] = Array.isArray((rawConnectors as Record<string, unknown>).supported_types)
    ? (rawConnectors as Record<string, string[]>).supported_types
    : [];

  const connectors: import("./types").ConnectorRegistrationItem[] = bindingsSource.map(
    (item: Record<string, unknown>, idx: number) => ({
      connector_id: String(item.connector_id ?? item.binding_id ?? item.slot_id ?? item.id ?? `conn_${idx + 1}`),
      name: String(item.name ?? item.title ?? item.slot_id ?? `外部连接器 #${idx + 1}`),
      connector_type: String(item.connector_type ?? item.channel ?? item.provider ?? "WECOM_GROUP_BOT"),
      endpoint_url: String(item.endpoint_url ?? item.target_url ?? item.webhook_url ?? ""),
      slot_id: item.slot_id ? String(item.slot_id) : undefined,
      target_department: item.target_department ? String(item.target_department) : undefined,
      enabled: item.enabled !== false,
      health_status: String(item.health_status ?? item.status ?? (item.enabled === false ? "DEGRADED" : "HEALTHY")),
      secret_configured: Boolean(item.secret_configured ?? item.has_custom_secret ?? item.has_secret ?? true),
      last_checked_at: item.last_checked_at ? String(item.last_checked_at) : item.updated_at ? String(item.updated_at) : undefined,
      created_at: item.created_at ? String(item.created_at) : undefined,
    })
  );

  const rawDispatches = (rawConnectors as Record<string, unknown>).dispatches;
  const dispatchSource: Record<string, unknown>[] = Array.isArray(rawDispatches)
    ? (rawDispatches as Record<string, unknown>[])
    : rawDispatches && typeof rawDispatches === "object"
      ? (Object.values(rawDispatches) as Record<string, unknown>[])
      : [];

  const queue: import("./types").ConnectorDeliveryItem[] = dispatchSource.map(
    (d: Record<string, unknown>, idx: number) => ({
      delivery_id: String(d.card_id ?? d.delivery_id ?? d.dispatch_id ?? d.id ?? `dlv_${idx + 1}`),
      card_id: d.card_id ? String(d.card_id) : undefined,
      connector_id: String(d.connector_id ?? d.slot_id ?? ""),
      connector_name: d.connector_name
        ? String(d.connector_name)
        : d.slot_id
          ? String(d.slot_id)
          : undefined,
      event_type: String(d.event_type ?? d.card_kind ?? d.topic ?? "业务事件通知"),
      status: String(d.status ?? "DELIVERED"),
      attempts: typeof d.attempts === "number" ? d.attempts : 1,
      summary: d.summary
        ? String(d.summary)
        : d.last_error
          ? String(d.last_error)
          : undefined,
      timestamp: String(
        d.updated_at ?? d.timestamp ?? d.dispatched_at ?? d.created_at ?? ""
      ),
    })
  );

  const healthRaw = (rawConnectors as Record<string, unknown>).health;
  const healthSummary = healthRaw && typeof healthRaw === "object" ? healthRaw as Record<string, unknown> : null;
  const enabledHealthyCount = connectors.filter(
    (c) => c.enabled && c.health_status !== "UNREACHABLE"
  ).length;
  const healthyCount =
    healthSummary && typeof healthSummary.healthy_count === "number"
      ? Number(healthSummary.healthy_count)
      : enabledHealthyCount;
  const deadLettersRaw = (rawConnectors as Record<string, unknown>).dead_letters;
  const deadLetters: import("./types").DeadLetterItem[] = Array.isArray(deadLettersRaw)
    ? (deadLettersRaw as import("./types").DeadLetterItem[])
    : [];
  const adaptersRaw = (rawConnectors as Record<string, unknown>).adapters;
  const adapters: import("./types").AdapterMetadataItem[] = Array.isArray(adaptersRaw)
    ? (adaptersRaw as import("./types").AdapterMetadataItem[])
    : [];
  const failedDispatches = Number(
    healthSummary?.failed_dispatches ?? healthSummary?.failed_count ?? 0
  );

  return {
    connectors,
    queue,
    dead_letters: deadLetters,
    adapters,
    supported_types: supportedTypes,
    queue_stats: {
      queued: queue.filter((q) => q.status === "QUEUED" || q.status === "PENDING").length,
      delivered: queue.filter(
        (q) =>
          q.status === "DELIVERED" ||
          q.status === "SUCCESS" ||
          q.status === "SENT"
      ).length,
      failed: queue.filter((q) => q.status === "FAILED" || q.status === "DEAD_LETTER").length,
    },
    health_summary: {
      healthy_count: healthyCount,
      total_count: connectors.length,
      status:
        failedDispatches === 0 &&
        (connectors.length === 0 || healthyCount === connectors.length)
          ? "HEALTHY"
          : "DEGRADED",
      dead_letter_count: Number(healthSummary?.dead_letter_count ?? deadLetters.filter((d) => d.status === "DEAD_LETTER").length),
    },
  };
}

/** 注册外部业务连接器（严禁回显明文密钥） */
export async function registerExternalConnector(params: {
  name?: string;
  connector_type: string;
  endpoint_url: string;
  secret: string;
  slot_id?: string;
  mention_list?: string[];
  enabled?: boolean;
  target_department?: string;
}): Promise<import("./types").ConnectorRegistrationItem> {
  const payload = {
    slot_id: params.slot_id?.trim() ?? "",
    connector_type: params.connector_type,
    endpoint_url: params.endpoint_url,
    hmac_secret_override: params.secret,
    mention_list: params.mention_list ?? [],
    enabled: params.enabled ?? true,
  };
  const res = await authFetch(`${API_BASE}/api/v1/connectors/bindings`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { detail?: string }).detail || "注册外部连接器失败");
  }
  const data = await res.json();
  const item = (data?.binding ?? data?.connector ?? data) as Record<string, unknown>;
  return {
    connector_id: String(item.connector_id ?? item.binding_id ?? item.slot_id ?? item.id ?? `conn_${Date.now()}`),
    name: String(item.name ?? params.name ?? item.slot_id ?? params.slot_id ?? "外部连接器"),
    connector_type: String(item.connector_type ?? params.connector_type),
    endpoint_url: String(item.endpoint_url ?? params.endpoint_url),
    slot_id: item.slot_id ? String(item.slot_id) : params.slot_id,
    target_department: item.target_department ? String(item.target_department) : params.target_department,
    enabled: item.enabled !== false,
    health_status: String(item.health_status ?? "HEALTHY"),
    secret_configured: true,
    created_at: item.created_at ? String(item.created_at) : new Date().toISOString(),
  };
}

/** 触发连接器健康探活校验 */
export async function checkConnectorsHealth(): Promise<{
  ok: boolean;
  message: string;
}> {
  const res = await authFetch(`${API_BASE}/api/v1/connectors/bindings`, {}, true);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { detail?: string }).detail || "连接器健康探活失败");
  }
  const data = await res.json().catch(() => ({}));
  const health = (data?.health ?? data) as Record<string, unknown>;
  const ok =
    health?.ok !== false &&
    health?.status !== "DEGRADED" &&
    health?.status !== "FAILED" &&
    Number(health?.failed_dispatches ?? health?.failed_count ?? 0) === 0;
  return {
    ok,
    message: String(
      health?.message ??
        health?.summary ??
        (ok ? "连接器通道连通性校验通过" : "存在投递异常或未就绪连接器通道")
    ),
  };
}

/** 重试失败的连接器投递 */
export async function retryConnectorDispatch(cardId: string): Promise<{ ok: boolean; message?: string }> {
  const res = await authFetch(`${API_BASE}/api/v1/connectors/dispatch/${encodeURIComponent(cardId)}/retry`, {
    method: "POST",
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { detail?: string }).detail || "重试投递失败");
  }
  return res.json();
}

/** 从持久化死信队列（DLQ）安全重放失败的外部派发 */
export async function replayDeadLetterDispatch(dispatchId: string): Promise<{
  replayed: boolean;
  dispatch_id: string;
  card_id: string;
  dlq_status: string;
  replayed_count: number;
  error_sanitized?: string;
}> {
  const res = await authFetch(
    `${API_BASE}/api/v1/connectors/dispatches/${encodeURIComponent(dispatchId)}/replay`,
    { method: "POST" }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { detail?: string }).detail || "死信重放失败");
  }
  return res.json();
}

/** 无损探测令牌有效性，不触发 setStoredAuthToken 也不 invalidateAuthentication */
export async function probeAccountWithToken(token: string): Promise<AccountDirectoryEntry> {
  const res = await fetch(`${API_BASE}/api/v1/auth/me`, {
    headers: { Authorization: "Bearer " + token },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { detail?: string }).detail || "令牌校验失败");
  }
  const data = await res.json().catch(() => ({}));
  const account = (data?.account ?? data) as AccountDirectoryEntry;
  if (!account?.user_id || !account?.role_view) {
    throw new Error("登录身份响应不完整");
  }
  return account;
}

/** 读取当前运行态 AI 引擎配置与一键预设（密钥仅脱敏展示） */
export async function fetchLLMConfig(): Promise<LLMRuntimeConfigResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/llm/config`);
  return res.json();
}

/** 运行时热更新 AI 引擎配置（零重启生效，密钥仅驻留安全内存） */
export async function updateLLMConfig(
  payload: LLMRuntimeConfigPayload
): Promise<LLMRuntimeConfigResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/llm/config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return res.json();
}

/** 测试 AI 引擎当前配置或表单输入的连通性与延迟 */
export async function probeLLMConnection(
  payload: Partial<LLMRuntimeConfigPayload>
): Promise<LLMProbeResponse> {
  const res = await authFetch(`${API_BASE}/api/v1/llm/probe`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return res.json();
}

/** 读取原核微核实时行踪（tuple 状态、唤醒队列、ATP 能量账本与质粒计数） */
export async function fetchProkaryoteStatus(): Promise<ProkaryoteStatusPayload | null> {
  try {
    const res = await authFetch(`${API_BASE}/api/v1/prokaryote/status`, {}, true);
    if (!res.ok) return null;
    return (await res.json()) as ProkaryoteStatusPayload;
  } catch {
    return null;
  }
}
