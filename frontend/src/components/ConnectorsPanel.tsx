import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  CheckCircle2,
  Link2,
  Loader2,
  Lock,
  Plus,
  RefreshCw,
  Send,
} from "lucide-react";
import {
  checkConnectorsHealth,
  fetchConnectorsOverview,
  registerExternalConnector,
  replayDeadLetterDispatch,
  retryConnectorDispatch,
} from "../api";
import {
  AdapterMetadataItem,
  ConnectorDeliveryItem,
  ConnectorRegistrationItem,
  ConnectorsOverviewPayload,
  DeadLetterItem,
  UnitSlot,
} from "../types";

interface Props {
  slots?: UnitSlot[];
  departments?: string[];
  onToast?: (text: string, kind?: "ok" | "err") => void;
}

const CONNECTOR_TYPE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "WECOM_GROUP_BOT", label: "企业微信群机器人" },
  { value: "WECOM_AES_CALLBACK", label: "企微 AES 加密回调" },
  { value: "TAX_INVOICE", label: "诺诺 / 百望数电专票" },
  { value: "ERP_SYNC", label: "金蝶 / 旺店通 ERP 锁库" },
  { value: "HTTP_WEBHOOK", label: "外部系统回调网关" },
  { value: "LOCAL_WORKBENCH", label: "本地工作台直连" },
];

const CONNECTOR_TYPE_LABELS: Record<string, string> = {
  WECOM_GROUP_BOT: "企业微信群机器人",
  WECOM_AES_CALLBACK: "企微 AES 加密回调",
  HTTP_WEBHOOK: "外部系统回调网关",
  LOCAL_WORKBENCH: "本地工作台直连",
  WECOM_WEBHOOK: "企业微信通知通道",
  ERP_SYNC: "金蝶 / 旺店通 ERP 锁库",
  TAX_INVOICE: "诺诺 / 百望数电专票",
  OA_CALLBACK: "OA 审批回调通道",
  WEBHOOK: "通用业务回调接口",
};

const HEALTH_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  HEALTHY: {
    label: "连通正常",
    cls: "bg-[#81c995]/15 text-[#81c995] border-[#81c995]/40",
  },
  OK: {
    label: "连通正常",
    cls: "bg-[#81c995]/15 text-[#81c995] border-[#81c995]/40",
  },
  ACTIVE: {
    label: "运行正常",
    cls: "bg-[#81c995]/15 text-[#81c995] border-[#81c995]/40",
  },
  DEGRADED: {
    label: "响应延迟",
    cls: "bg-[#fdd663]/15 text-[#fdd663] border-[#fdd663]/40",
  },
  UNREACHABLE: {
    label: "连接异常",
    cls: "bg-[#f28b82]/15 text-[#f28b82] border-[#f28b82]/40",
  },
};

const DELIVERY_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  DELIVERED: {
    label: "已送达",
    cls: "bg-[#81c995]/15 text-[#81c995] border-[#81c995]/40",
  },
  SUCCESS: {
    label: "已送达",
    cls: "bg-[#81c995]/15 text-[#81c995] border-[#81c995]/40",
  },
  SENT: {
    label: "已送达",
    cls: "bg-[#81c995]/15 text-[#81c995] border-[#81c995]/40",
  },
  QUEUED: {
    label: "排队投递中",
    cls: "bg-[#a8c7fa]/15 text-[#a8c7fa] border-[#a8c7fa]/40",
  },
  PENDING: {
    label: "待投递",
    cls: "bg-[#a8c7fa]/15 text-[#a8c7fa] border-[#a8c7fa]/40",
  },
  RETRYING: {
    label: "重试投递中",
    cls: "bg-[#fdd663]/15 text-[#fdd663] border-[#fdd663]/40",
  },
  FAILED: {
    label: "投递受阻",
    cls: "bg-[#f28b82]/15 text-[#f28b82] border-[#f28b82]/40",
  },
  DEAD_LETTER: {
    label: "投递受阻",
    cls: "bg-[#f28b82]/15 text-[#f28b82] border-[#f28b82]/40",
  },
};

export const ConnectorsPanel: React.FC<Props> = ({ slots = [], departments = [], onToast }) => {
  const [data, setData] = useState<ConnectorsOverviewPayload | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [checkingHealth, setCheckingHealth] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);

  const availableSlots = useMemo(
    () => slots.filter((s) => !s.slot_id.startsWith("SLOT_STANDBY_")),
    [slots]
  );

  const slotNameMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const s of slots) {
      map.set(s.slot_id, s.slot_name);
      map.set(s.slot_id.toUpperCase(), s.slot_name);
      map.set(s.slot_id.toLowerCase(), s.slot_name);
    }
    return map;
  }, [slots]);

  // Registration form state (secret is write-only and cleared immediately after submit)
  const [name, setName] = useState<string>("");
  const [connectorType, setConnectorType] = useState<string>("WECOM_GROUP_BOT");
  const [endpointUrl, setEndpointUrl] = useState<string>("");
  const [targetDept, setTargetDept] = useState<string>(departments[0] ?? "全司通用");
  const [slotId, setSlotId] = useState<string>(availableSlots[0]?.slot_id ?? "");
  const [secretInput, setSecretInput] = useState<string>("");

  useEffect(() => {
    if (availableSlots.length === 0) {
      if (slotId !== "") setSlotId("");
      return;
    }
    if (!availableSlots.some((s) => s.slot_id === slotId)) {
      setSlotId(availableSlots[0].slot_id);
    }
  }, [availableSlots, slotId]);

  const isLocalWorkbench = connectorType === "LOCAL_WORKBENCH";
  const urlRequired = !isLocalWorkbench;
  const secretRequired = connectorType === "HTTP_WEBHOOK";

  const loadConnectors = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchConnectorsOverview();
      setData(res);
    } catch (err) {
      onToast?.(
        err instanceof Error ? err.message : "加载外部连接器状态失败",
        "err"
      );
    } finally {
      setLoading(false);
    }
  }, [onToast]);

  useEffect(() => {
    void loadConnectors();
  }, [loadConnectors]);

  const handleRegister = async (e: React.FormEvent) => {
    e.preventDefault();
    const effectiveSlotId = slotId || availableSlots[0]?.slot_id || "";
    if (
      !name.trim() ||
      !effectiveSlotId ||
      (urlRequired && !endpointUrl.trim()) ||
      (secretRequired && !secretInput.trim()) ||
      submitting
    ) {
      return;
    }
    setSubmitting(true);
    const writeOnlySecret = secretInput;
    // 立即清空本地输入框中的明文密钥，严禁驻留或回显
    setSecretInput("");
    try {
      const created = await registerExternalConnector({
        name: name.trim(),
        connector_type: connectorType,
        endpoint_url: endpointUrl.trim(),
        secret: writeOnlySecret,
        slot_id: effectiveSlotId,
        target_department: targetDept,
      });
      setName("");
      setEndpointUrl("");
      setData((prev) =>
        prev
          ? {
              ...prev,
              connectors: [created, ...prev.connectors],
              health_summary: {
                ...prev.health_summary,
                healthy_count: prev.health_summary.healthy_count + 1,
                total_count: prev.health_summary.total_count + 1,
              },
            }
          : null
      );
      onToast?.(`已注册连接器「${created.name}」，签名密钥已加密入库（不回显明文）`, "ok");
      await loadConnectors();
    } catch (err) {
      onToast?.(
        err instanceof Error ? err.message : "连接器注册失败，请检查地址格式",
        "err"
      );
    } finally {
      setSubmitting(false);
    }
  };

  const handleHealthCheck = async () => {
    setCheckingHealth(true);
    try {
      const res = await checkConnectorsHealth();
      onToast?.(res.message, res.ok ? "ok" : "err");
      await loadConnectors();
    } catch (err) {
      onToast?.(
        err instanceof Error ? err.message : "连接器健康探活未通过",
        "err"
      );
    } finally {
      setCheckingHealth(false);
    }
  };

  const handleRetryDispatch = async (cardId: string) => {
    try {
      await retryConnectorDispatch(cardId);
      onToast?.("重试投递已触发", "ok");
      await loadConnectors();
    } catch (err) {
      onToast?.(
        err instanceof Error ? err.message : "重试投递失败",
        "err"
      );
    }
  };

  const handleReplayDeadLetter = async (dispatchId: string) => {
    try {
      const res = await replayDeadLetterDispatch(dispatchId);
      onToast?.(
        res.replayed ? `死信 ${dispatchId} 已安全重放送达` : `死信重放未成功：${res.error_sanitized || res.dlq_status}`,
        res.replayed ? "ok" : "err"
      );
      await loadConnectors();
    } catch (err) {
      onToast?.(
        err instanceof Error ? err.message : "死信重放失败",
        "err"
      );
    }
  };

  const connectors: ConnectorRegistrationItem[] = data?.connectors ?? [];
  const queue: ConnectorDeliveryItem[] = data?.queue ?? [];
  const deadLetters: DeadLetterItem[] = data?.dead_letters ?? [];
  const adapters: AdapterMetadataItem[] = data?.adapters ?? [];

  return (
    <div className="space-y-3 text-xs">
      {/* Summary & Health Bar */}
      <div className="p-3 rounded-lg bg-[#1e1f20] border border-[#2d2e30] flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Link2 className="w-4 h-4 text-[#a8c7fa]" />
          <div>
            <div className="font-medium text-[#e3e3e3]">
              外部业务系统连接器与消息投递队列
            </div>
            <div className="text-[11px] text-[#9aa0a6]">
              管理企微通知、ERP 台账与开票回传通道；所有签名密钥均采用单向加密托管，严禁回显明文
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span className="px-2.5 py-1 rounded bg-[#131314] border border-[#2d2e30] text-[11px] text-[#9aa0a6]">
            通道在线{" "}
            <b className="text-[#81c995]">
              {data?.health_summary.healthy_count ?? 0}/
              {data?.health_summary.total_count ?? 0}
            </b>
          </span>
          <span className="px-2.5 py-1 rounded bg-[#131314] border border-[#2d2e30] text-[11px] text-[#9aa0a6]">
            待投递 <b className="text-[#a8c7fa]">{data?.queue_stats.queued ?? 0}</b> · 已送达{" "}
            <b className="text-[#81c995]">{data?.queue_stats.delivered ?? 0}</b> · 异常{" "}
            <b className="text-[#f28b82]">{data?.queue_stats.failed ?? 0}</b>
          </span>
          <button
            type="button"
            disabled={checkingHealth || loading}
            onClick={() => void handleHealthCheck()}
            className="px-2.5 py-1 rounded bg-[#282a2c] hover:bg-[#35373a] border border-[#3c4043] text-[#e3e3e3] text-[11px] flex items-center gap-1.5 disabled:opacity-40"
          >
            {checkingHealth ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin text-[#a8c7fa]" />
            ) : (
              <Activity className="w-3.5 h-3.5 text-[#81c995]" />
            )}
            <span>通道健康自检</span>
          </button>
          <button
            type="button"
            disabled={loading}
            onClick={() => void loadConnectors()}
            className="p-1.5 rounded bg-[#282a2c] hover:bg-[#35373a] border border-[#3c4043] text-[#9aa0a6] hover:text-[#e3e3e3]"
            title="刷新连接器状态"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* Register New Connector Form */}
      <form
        onSubmit={handleRegister}
        className="p-3 rounded-lg bg-[#1e1f20] border border-[#2d2e30] space-y-2.5"
      >
        <div className="flex items-center justify-between">
          <span className="font-medium text-[#e3e3e3] flex items-center gap-1.5">
            <Plus className="w-3.5 h-3.5 text-[#a8c7fa]" />
            <span>注册新外部业务连接器</span>
          </span>
          <span className="text-[11px] text-[#81c995] flex items-center gap-1">
            <Lock className="w-3 h-3" />
            <span>签名密钥写入后即刻脱敏封存</span>
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-5 gap-2">
          <input
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="连接器名称（如：财务专票回传网关）"
            className="bg-[#131314] border border-[#3c4043] focus:border-[#a8c7fa] outline-none rounded px-2.5 py-1.5 text-xs text-[#e3e3e3]"
          />
          <select
            value={connectorType}
            onChange={(e) => setConnectorType(e.target.value)}
            className="bg-[#131314] border border-[#3c4043] rounded px-2.5 py-1.5 text-xs text-[#e3e3e3]"
          >
            {CONNECTOR_TYPE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          <input
            required={urlRequired}
            type="url"
            value={endpointUrl}
            onChange={(e) => setEndpointUrl(e.target.value)}
            placeholder={
              isLocalWorkbench
                ? "本地工作台直连（免填回调地址）"
                : "回调地址 https://..."
            }
            className="bg-[#131314] border border-[#3c4043] focus:border-[#a8c7fa] outline-none rounded px-2.5 py-1.5 text-xs text-[#e3e3e3]"
          />
          <input
            required={secretRequired}
            type="password"
            autoComplete="new-password"
            value={secretInput}
            onChange={(e) => setSecretInput(e.target.value)}
            placeholder={
              isLocalWorkbench
                ? "本地直连（免填签名密钥）"
                : connectorType === "WECOM_GROUP_BOT"
                  ? "输入签名密钥（选填，不回显）"
                  : "输入签名密钥（仅写入不回显）"
            }
            className="bg-[#131314] border border-[#3c4043] focus:border-[#a8c7fa] outline-none rounded px-2.5 py-1.5 text-xs text-[#e3e3e3]"
          />
          <button
            type="submit"
            disabled={
              submitting ||
              availableSlots.length === 0 ||
              !(slotId || availableSlots[0]?.slot_id) ||
              !name.trim() ||
              (urlRequired && !endpointUrl.trim()) ||
              (secretRequired && !secretInput.trim())
            }
            className="px-3 py-1.5 rounded bg-[#a8c7fa] hover:bg-[#b8d2fc] text-[#062e6f] font-medium flex items-center justify-center gap-1.5 disabled:opacity-40"
          >
            {submitting ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Plus className="w-3.5 h-3.5" />
            )}
            <span>{submitting ? "注册中..." : "注册并启用通道"}</span>
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-[11px] text-[#9aa0a6]">
          <span>目标岗位：</span>
          <select
            value={slotId}
            onChange={(e) => setSlotId(e.target.value)}
            disabled={availableSlots.length === 0}
            className="bg-[#131314] border border-[#2d2e30] rounded px-2 py-0.5 text-[11px] text-[#e3e3e3] disabled:opacity-50"
          >
            {availableSlots.length === 0 ? (
              <option value="">暂无可用岗位</option>
            ) : (
              availableSlots.map((s) => (
                <option key={s.slot_id} value={s.slot_id}>
                  {s.slot_name}
                  {s.department ? ` · ${s.department}` : ""}
                </option>
              ))
            )}
          </select>
          {departments.length > 0 && (
            <>
              <span>归属业务部门：</span>
              <select
                value={targetDept}
                onChange={(e) => setTargetDept(e.target.value)}
                className="bg-[#131314] border border-[#2d2e30] rounded px-2 py-0.5 text-[11px] text-[#e3e3e3]"
              >
                <option value="全司通用">全司通用</option>
                {departments.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </>
          )}
        </div>
      </form>

      {/* Registered Connectors List */}
      <div className="p-3 rounded-lg bg-[#1e1f20] border border-[#2d2e30] space-y-2">
        <div className="font-medium text-[#e3e3e3]">已挂载连接器清单</div>
        {connectors.length === 0 ? (
          <div className="py-4 text-center text-[#9aa0a6]">
            暂未配置外部连接器，可在上方表单注册企微、ERP 或税控回调通道。
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
            {connectors.map((conn) => {
              const health =
                HEALTH_STATUS_LABELS[conn.health_status ?? "HEALTHY"] ??
                HEALTH_STATUS_LABELS.HEALTHY;
              const typeLabel =
                CONNECTOR_TYPE_LABELS[conn.connector_type] ?? "业务回调通道";
              const displayConnName = /^(?:SLOT_|slot_)/i.test(conn.name)
                ? `${
                    (conn.slot_id && slotNameMap.get(conn.slot_id)) ||
                    slotNameMap.get(conn.name) ||
                    "业务岗位"
                  } · ${typeLabel}`
                : conn.name;
              return (
                <div
                  key={conn.connector_id}
                  className="p-2.5 rounded bg-[#131314] border border-[#2d2e30] space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="font-medium text-[#e3e3e3] truncate">
                      {displayConnName}
                    </div>
                    <span
                      className={`px-2 py-0.5 rounded border text-[10px] shrink-0 ${health.cls}`}
                    >
                      {health.label}
                    </span>
                  </div>
                  <div className="text-[11px] text-[#9aa0a6] flex flex-wrap items-center gap-2">
                    <span>
                      {CONNECTOR_TYPE_LABELS[conn.connector_type] ??
                        "业务回调通道"}
                    </span>
                    {conn.target_department && (
                      <span>· {conn.target_department}</span>
                    )}
                  </div>
                  <div className="text-[11px] text-[#9aa0a6] truncate font-mono">
                    目标地址：{conn.endpoint_url || "内部安全总线"}
                  </div>
                  <div className="flex items-center justify-between pt-1 border-t border-[#2d2e30] text-[10px]">
                    <span className="text-[#81c995] flex items-center gap-1">
                      <CheckCircle2 className="w-3 h-3" />
                      <span>签名密钥：已加密托管（**** · 不回显明文）</span>
                    </span>
                    <button
                      type="button"
                      disabled={checkingHealth}
                      onClick={() => void handleHealthCheck()}
                      className="text-[#a8c7fa] hover:underline"
                    >
                      探活校验
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Delivery Queue Status */}
      <div className="p-3 rounded-lg bg-[#1e1f20] border border-[#2d2e30] space-y-2">
        <div className="flex items-center justify-between">
          <span className="font-medium text-[#e3e3e3] flex items-center gap-1.5">
            <Send className="w-3.5 h-3.5 text-[#a8c7fa]" />
            <span>消息投递队列记录</span>
          </span>
          <span className="text-[11px] text-[#9aa0a6]">
            共 {queue.length} 条投递任务
          </span>
        </div>
        {queue.length === 0 ? (
          <div className="py-3 text-center text-[#9aa0a6]">
            当前投递队列空闲，无积压或失败任务。
          </div>
        ) : (
          <div className="space-y-1.5 max-h-48 overflow-y-auto">
            {queue.map((item) => {
              const st =
                DELIVERY_STATUS_LABELS[item.status] ??
                DELIVERY_STATUS_LABELS.DELIVERED;
              const matchedConn = connectors.find(
                (c) =>
                  c.connector_id === item.connector_id ||
                  (c.slot_id && c.slot_id === item.connector_name)
              );
              const rawItemName = item.connector_name || item.event_type;
              const displayItemName = /^(?:SLOT_|slot_)/i.test(rawItemName)
                ? `${
                    slotNameMap.get(rawItemName) ||
                    (matchedConn?.slot_id &&
                      slotNameMap.get(matchedConn.slot_id)) ||
                    "业务岗位"
                  } · ${
                    CONNECTOR_TYPE_LABELS[matchedConn?.connector_type ?? ""] ??
                    "外部连接器"
                  }`
                : rawItemName;
              return (
                <div
                  key={item.delivery_id}
                  className="px-2.5 py-1.5 rounded bg-[#131314] border border-[#2d2e30] flex items-center justify-between gap-3"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className={`px-1.5 py-0.2 rounded border text-[10px] shrink-0 ${st.cls}`}
                    >
                      {st.label}
                    </span>
                    <span className="text-[#e3e3e3] font-medium shrink-0">
                      {displayItemName}
                    </span>
                    {item.summary && (
                      <span className="text-[#9aa0a6] truncate">
                        {item.summary}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {(item.status === "FAILED" || item.status === "DEAD_LETTER") && (
                      <button
                        type="button"
                        onClick={() => void handleRetryDispatch(item.card_id || item.delivery_id)}
                        className="text-[10px] text-[#fdd663] hover:underline"
                      >
                        重试派发
                      </button>
                    )}
                    <span className="text-[10px] text-[#9aa0a6]">
                      尝试 {item.attempts ?? 1} 次
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Dead-Letter Queue (DLQ) & Safe Replay */}
      <div className="p-3 rounded-lg bg-[#1e1f20] border border-[#2d2e30] space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-medium text-[#e3e3e3] flex items-center gap-1.5">
            <RefreshCw className="w-3.5 h-3.5 text-[#fdd663]" />
            <span>死信重放台（DLQ）与厂商协议插件</span>
          </span>
          <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
            {adapters.map((ad) => (
              <span
                key={ad.adapter_id}
                className={`px-1.5 py-0.5 rounded border ${
                  ad.configured
                    ? "bg-[#81c995]/10 text-[#81c995] border-[#81c995]/30"
                    : "bg-[#131314] text-[#9aa0a6] border-[#2d2e30]"
                }`}
              >
                {ad.display_name}
              </span>
            ))}
            <span className="text-[#9aa0a6]">
              死信待重放 {deadLetters.filter((d) => d.status === "DEAD_LETTER").length} 条
            </span>
          </div>
        </div>
        {deadLetters.length === 0 ? (
          <div className="py-2.5 text-center text-[#9aa0a6]">
            当前无失败死信记录；失败投递将自动脱敏转入死信队列。
          </div>
        ) : (
          <div className="space-y-1.5 max-h-40 overflow-y-auto">
            {deadLetters.map((dlq) => (
              <div
                key={dlq.dispatch_id || dlq.card_id}
                className="px-2.5 py-1.5 rounded bg-[#131314] border border-[#2d2e30] flex items-center justify-between gap-3"
              >
                <div className="min-w-0 flex items-center gap-2">
                  <span
                    className={`px-1.5 py-0.5 rounded border text-[10px] shrink-0 ${
                      dlq.status === "REPLAYED"
                        ? "bg-[#81c995]/15 text-[#81c995] border-[#81c995]/40"
                        : "bg-[#f28b82]/15 text-[#f28b82] border-[#f28b82]/40"
                    }`}
                  >
                    {dlq.status === "REPLAYED" ? "已重放送达" : "死信待核"}
                  </span>
                  <span className="text-[#e3e3e3] font-mono shrink-0">{dlq.card_id}</span>
                  <span className="text-[#9aa0a6] truncate">{dlq.error_sanitized || dlq.connector_type}</span>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <span className="text-[10px] text-[#9aa0a6]">重放 {dlq.replayed_count} 次</span>
                  {dlq.status !== "REPLAYED" && (
                    <button
                      type="button"
                      onClick={() => void handleReplayDeadLetter(dlq.dispatch_id || dlq.card_id)}
                      className="px-2 py-0.5 rounded bg-[#fdd663]/15 hover:bg-[#fdd663]/25 border border-[#fdd663]/40 text-[#fdd663] text-[10px]"
                    >
                      安全重放
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
