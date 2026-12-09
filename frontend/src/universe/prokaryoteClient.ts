import {
  API_BASE,
  ApiError,
  authFetch,
  buildAuthHeaders,
  getStoredAuthToken,
} from "../api";

export interface UniversePlasmidVerification {
  plasmid_id?: string;
  version?: string;
  passed: boolean;
  golden_passed: number;
  golden_total: number;
  adversarial_passed: number;
  adversarial_total: number;
  failures: string[];
}

export interface UniversePlasmidItem {
  plasmid_id: string;
  version: string;
  ball_type: string;
  title: string;
  untrusted_prompt?: boolean;
  skill_md_lines?: number;
  data_requirements?: Record<string, unknown>;
  verification?: UniversePlasmidVerification;
  scope?: "builtin" | "enterprise" | string;
}

export type McpServerCatalog = Record<string, string[]>;

export interface UniversePlasmidExecutionResponse {
  plasmid_id: string;
  result: Record<string, unknown>;
  [key: string]: unknown;
}

export interface PlasmidSamplePreset {
  payload: Record<string, unknown>;
  context?: Record<string, unknown>;
  description: string;
}

const DEFAULT_PLASMID_PRESETS: Record<string, PlasmidSamplePreset> = {
  "core.blind-corroboration-checker": {
    description: "双盲独立复核校验：验证 2 位独立审核人来源血缘隔离",
    payload: {
      required_sources: 1,
      required_readers: 2,
      attestations: [
        { actor_id: "aud1", lineage_id: "LIN_V3", source_id: "V3", verified: true },
        { actor_id: "aud2", lineage_id: "LIN_V3", source_id: "V3", verified: true },
      ],
    },
  },
  "core.e11-intake-auditor": {
    description: "E11 接单完备性与行级算术核验（校验 qty × unit_price）",
    payload: {
      clear: true,
      expected_rows: ["L1", "L2"],
      observed_rows: ["L1", "L2"],
      output_fields: ["row_id", "amount"],
      permitted_fields: ["row_id", "amount"],
      evidence_refs: ["S1_S2"],
      line_items: [
        { row_id: "L1", qty: 2, unit_price: 180, line_amount: 360 },
        { row_id: "L2", qty: 3, unit_price: 100, line_amount: 300 },
      ],
      source_total: 660,
    },
  },
  "core.freight-tiered-calc": {
    description: "阶梯运费核算（校验达标免邮与正反极性反转）",
    payload: {
      weight_kg: 2,
      order_amount: 600,
      base_weight: 1,
      base_fee: 8,
      extra_rate: 3,
      waiver_threshold: 500,
      waiver_negated: false,
    },
  },
  "core.inventory-waiver-context": {
    description: "库存水位联动加急费免除与阶梯返利评估",
    payload: {
      sku: "EQ-M38",
      order_amount: 6000,
      expedite_fee: 100,
    },
    context: {
      views: {
        inventory_summary: [{ sku: "EQ-M38", stock_tons: 8 }],
        ticket_stats: { total_tickets: 20, return_rate: 0.0 },
      },
    },
  },
  "core.lifecycle-health-stimulus": {
    description: "只读周期性健康探针：识别沉睡冗余质粒与裂变许可",
    payload: {
      pending_tickets: 3,
      skills: [
        { ball_id: "SK_OLD", idle_days: 45, recent_calls: 0 },
        { ball_id: "SK_HOT", idle_days: 1, recent_calls: 18 },
      ],
    },
  },
  "biz.compliance-redline-sentinel": {
    description: "四大高压线风险识别与 LEG- 法务签章格式哨兵",
    payload: {
      text: "标准产品目录 10 套常规询价下单",
      legal_seal_no: "",
    },
  },
  "biz.einvoice-finance-reconcile": {
    description: "数电专票 8/20 位票号识别与三单金额高精度核验",
    payload: {
      invoice_number: "24312000000188991234",
      approved_amount: 1130.0,
      net_amount: 1000.0,
      tax_amount: 130.0,
      billed_amount: 1130.0,
    },
  },
  "biz.erp-wms-stock-lock": {
    description: "ERP/WMS 实时库存水位核查与锁库指令组装",
    payload: {
      sku: "VALVE-A1",
      requested_qty: 12,
      safety_buffer: 3,
    },
    context: {
      views: {
        inventory_summary: [{ sku: "VALVE-A1", stock_tons: 20 }],
      },
    },
  },
  "biz.pricing-bulk-rebate": {
    description: "大宗批量阶梯返利与不予返利极性反转 Decimal 核算",
    payload: {
      qty: 20,
      unit_price: 100.0,
      tier_qty: 10,
      rebate_rate: 0.05,
      rebate_excluded: false,
    },
  },
  "biz.wecom-trinity-facade": {
    description: "企微消息 L1 零敏感数据脱敏与三态门面分流",
    payload: {
      text: "客户李先生 13812345678 询价标准款 10 套",
      chat_type: "SINGLE",
      sender_role: "employee",
    },
  },
};

export function getDefaultPlasmidPreset(plasmidId: string): PlasmidSamplePreset {
  return (
    DEFAULT_PLASMID_PRESETS[plasmidId] ?? {
      description: `在洁净室沙盒中试跑质粒 ${plasmidId}`,
      payload: {},
    }
  );
}

/**
 * Silent GET helper with suppressAuthInvalidation=true semantics:
 * checks stored token without calling invalidateAuthentication() on missing token or 401.
 */
async function silentAuthedGetJson(url: string): Promise<unknown | null> {
  const token = getStoredAuthToken();
  if (!token) {
    return null;
  }
  try {
    const res = await fetch(url, {
      method: "GET",
      headers: buildAuthHeaders(),
    });
    if (!res.ok) {
      return null;
    }
    return await res.json().catch(() => null);
  } catch {
    return null;
  }
}

export async function fetchAllPlasmidsForUniverse(): Promise<UniversePlasmidItem[]> {
  const data = await silentAuthedGetJson(
    `${API_BASE}/api/v1/prokaryote/plasmids?scope=all`
  );
  if (!data || typeof data !== "object") {
    return [];
  }

  const record = data as Record<string, unknown>;
  const rawPlasmids = Array.isArray(data)
    ? (data as unknown[])
    : Array.isArray(record.plasmids)
      ? record.plasmids
      : [];

  const enterpriseIds = new Set<string>();
  if (Array.isArray(record.enterprise_plasmids)) {
    for (const item of record.enterprise_plasmids) {
      if (item && typeof item === "object" && typeof (item as Record<string, unknown>).plasmid_id === "string") {
        enterpriseIds.add(String((item as Record<string, unknown>).plasmid_id));
      }
    }
  }

  const items: UniversePlasmidItem[] = [];
  for (const raw of rawPlasmids) {
    if (!raw || typeof raw !== "object") continue;
    const obj = raw as Record<string, unknown>;
    const plasmidId = typeof obj.plasmid_id === "string" ? obj.plasmid_id : "";
    if (!plasmidId) continue;

    const rawVerification =
      obj.verification && typeof obj.verification === "object"
        ? (obj.verification as Record<string, unknown>)
        : null;

    const verification: UniversePlasmidVerification | undefined = rawVerification
      ? {
          plasmid_id: typeof rawVerification.plasmid_id === "string" ? rawVerification.plasmid_id : plasmidId,
          version: typeof rawVerification.version === "string" ? rawVerification.version : undefined,
          passed: Boolean(rawVerification.passed),
          golden_passed: Number(rawVerification.golden_passed ?? 0),
          golden_total: Number(rawVerification.golden_total ?? 0),
          adversarial_passed: Number(rawVerification.adversarial_passed ?? 0),
          adversarial_total: Number(rawVerification.adversarial_total ?? 0),
          failures: Array.isArray(rawVerification.failures)
            ? rawVerification.failures.map((f) => String(f))
            : [],
        }
      : undefined;

    items.push({
      plasmid_id: plasmidId,
      version: typeof obj.version === "string" ? obj.version : "1.0.0",
      ball_type: typeof obj.ball_type === "string" ? obj.ball_type : "SKILL",
      title: typeof obj.title === "string" && obj.title.trim() ? obj.title.trim() : plasmidId,
      untrusted_prompt: typeof obj.untrusted_prompt === "boolean" ? obj.untrusted_prompt : undefined,
      skill_md_lines: typeof obj.skill_md_lines === "number" ? obj.skill_md_lines : undefined,
      data_requirements:
        obj.data_requirements && typeof obj.data_requirements === "object"
          ? (obj.data_requirements as Record<string, unknown>)
          : undefined,
      verification,
      scope:
        enterpriseIds.has(plasmidId) || plasmidId.startsWith("biz.")
          ? "enterprise"
          : "builtin",
    });
  }

  return items;
}

export async function fetchMcpCatalogForUniverse(): Promise<McpServerCatalog> {
  const data = await silentAuthedGetJson(`${API_BASE}/api/v1/prokaryote/mcp/catalog`);
  if (!data || typeof data !== "object") {
    return {};
  }

  const record = data as Record<string, unknown>;
  const rawServers =
    record.servers && typeof record.servers === "object" && !Array.isArray(record.servers)
      ? (record.servers as Record<string, unknown>)
      : record;

  const catalog: McpServerCatalog = {};
  for (const [serverName, tools] of Object.entries(rawServers)) {
    if (Array.isArray(tools)) {
      catalog[serverName] = tools
        .filter((tool): tool is string => typeof tool === "string" && tool.trim().length > 0);
    }
  }
  return catalog;
}

export async function executeUniversePlasmid(
  plasmidId: string,
  payload: Record<string, unknown>,
  slotId?: string,
  options?: {
    context?: Record<string, unknown>;
    blindReview?: boolean;
  }
): Promise<UniversePlasmidExecutionResponse> {
  const preset = getDefaultPlasmidPreset(plasmidId);
  const resolvedContext = options?.context ?? (
    Object.keys(payload).length === 0 ? preset.context : undefined
  );
  const resolvedPayload =
    Object.keys(payload).length > 0 ? payload : preset.payload;

  const body: Record<string, unknown> = {
    payload: resolvedPayload,
  };
  if (resolvedContext) {
    body.context = resolvedContext;
  }
  if (slotId && slotId.trim()) {
    body.slot_id = slotId.trim();
  }
  if (typeof options?.blindReview === "boolean") {
    body.blind_review = options.blindReview;
  }

  const res = await authFetch(
    `${API_BASE}/api/v1/prokaryote/plasmids/${encodeURIComponent(plasmidId)}/execute`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    true
  );

  const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok) {
    const detail =
      typeof data.detail === "string" && data.detail.trim()
        ? data.detail.trim()
        : typeof data.message === "string" && data.message.trim()
          ? data.message.trim()
          : `质粒 ${plasmidId} 洁净室试跑失败 (HTTP ${res.status})`;
    throw new ApiError(detail, res.status);
  }

  return {
    plasmid_id: typeof data.plasmid_id === "string" ? data.plasmid_id : plasmidId,
    result:
      data.result && typeof data.result === "object"
        ? (data.result as Record<string, unknown>)
        : data,
    ...data,
  };
}
