import { API_BASE, authFetch } from "../api";
import React, { useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  Check,
  Send,
  X,
} from "lucide-react";
import {
  BlackBoxTaskCard,
  BoardResolution,
  CapabilityBall,
  CustodyOverviewPayload,
  FacadeBotType,
  UnifiedOverviewPayload,
} from "../types";

interface Props {
  overview: UnifiedOverviewPayload;
  custody?: CustodyOverviewPayload | null;
  activeBot: FacadeBotType;
  onSelectBot: (bot: FacadeBotType) => void;
  externalPrompt?: {
    text: string;
    bot: FacadeBotType;
    nonce: number;
  } | null;
  onSendChat: (
    content: string,
    rawWechat?: string[],
    overrideBot?: FacadeBotType,
    effect?: { requested_effect: "business_execution"; subject_ref?: string }
  ) => Promise<{ticket?: {ticket_id: string; status: string; sanitized_payload: Record<string, unknown>}; evidence_followup?: {followup_id?: string} | null} | void>;
  onSubmitCard: (
    cardId: string,
    output: Record<string, unknown>
  ) => Promise<{ status: number; data: Record<string, unknown> }>;
  onDecideResolution?: (resolutionId: string, approve: boolean) => Promise<void>;
  onDecideBallRequest?: (requestId: string, approve: boolean) => Promise<void>;
}

const BOT_TABS: Array<{ id: FacadeBotType; label: string }> = [
  { id: "COPILOT", label: "业务助手" },
  { id: "GOVERNANCE", label: "流程与工具" },
  { id: "BOARD_INSIDER", label: "经营参考" },
];

const BOT_LABEL_MAP: Record<FacadeBotType, string> = {
  COPILOT: "业务助手",
  GOVERNANCE: "流程与工具",
  BOARD_INSIDER: "经营参考",
};

const SUBJECT_REF_PATTERN = String.raw`[\p{L}\p{N}][\p{L}\p{N}_\-]{1,63}|sha256:[0-9a-f]{64}`;

type EvidenceSourceKind = "DATA_BALL" | "VERIFIED_ORDER_TICKET";

const SOURCE_LABELS: Record<EvidenceSourceKind, string> = {
  DATA_BALL: "数据球",
  VERIFIED_ORDER_TICKET: "已核验订单工单",
};

const CLAIM_LABELS: Record<string, string> = {
  response_prepared: "生成回复",
  draft_recorded: "登记草稿",
  business_execution: "执行业务",
  legal_review_recorded: "登记法务审核结果",
  invoice_receipt_recorded: "登记财务开票回执",
  rule_publication: "发布规则",
  simulation_completed: "完成仿真",
  evidence_reviewed: "核查证据",
};

interface QuickPromptItem {
  label: string;
  text: string;
  bot: FacadeBotType;
}

function getQuickPromptsForUser(
  overview: UnifiedOverviewPayload,
  custody?: CustodyOverviewPayload | null
): QuickPromptItem[] {
  const roleView = overview.role_view;
  const accessibleBalls: CapabilityBall[] =
    overview.accessible_balls && overview.accessible_balls.length > 0
      ? overview.accessible_balls
      : custody?.mounted_balls && custody.mounted_balls.length > 0
        ? custody.mounted_balls
        : overview.all_balls ?? [];

  const dynamicPrompts: QuickPromptItem[] = [];
  const dataBalls = accessibleBalls.filter((b) => b.ball_type === "DATA");
  const skillBalls = accessibleBalls.filter((b) => b.ball_type === "SKILL");
  const govBalls = accessibleBalls.filter(
    (b) => b.ball_type === "AUTHORITY" || b.ball_type === "REDLINE"
  );

  if (roleView === "finance_tool") {
    return [
      {
        label: "核查合规与开票契约规范",
        text: "请核查当前专岗风控校验契约与高敏感数据脱敏隔离规范",
        bot: "GOVERNANCE",
      },
      {
        label: "测试承诺无限连带责任条款 (触发法务红线)",
        text: "客户要求在补充协议中写入无限连带责任与十倍赔偿承诺",
        bot: "GOVERNANCE",
      },
    ];
  }

  if (roleView === "manager" || roleView === "boss") {
    return [
      {
        label: "汇总主力业务目录与风控规则",
        text: "请汇总全司主力业务目录、安全水位与大宗集采阶梯折扣规则",
        bot: "COPILOT",
      },
      {
        label: "查看各岗位自动化进展",
        text: "请评估当前高自动化岗位的协同条件与管理层决议状态",
        bot: "BOARD_INSIDER",
      },
      {
        label: "查看风控底线与审批规则",
        text: "请调阅全司风控底线拦截规则与工具验证审计规范",
        bot: "GOVERNANCE",
      },
    ];
  }

  for (const ball of dataBalls.slice(0, 2)) {
    dynamicPrompts.push({
      label: `查询《${ball.title}》核心细则`,
      text: `请根据《${ball.title}》帮我查询并梳理核心业务细则、准入标准与关键指标`,
      bot: "COPILOT",
    });
  }

  for (const ball of skillBalls.slice(0, 2)) {
    if (dynamicPrompts.length >= 3) break;
    dynamicPrompts.push({
      label: `用《${ball.title}》核算参数`,
      text: `请用《${ball.title}》帮我核算参数：数量 15 件、金额 320 元、重量 6 公斤，并给出计算结果`,
      bot: "COPILOT",
    });
  }

  if (dynamicPrompts.length < 2 && govBalls.length > 0) {
    for (const ball of govBalls.slice(0, 2 - dynamicPrompts.length)) {
      dynamicPrompts.push({
        label: `核查《${ball.title}》权限与风控规则`,
        text: `请核查《${ball.title}》的审批权限阈值与风控要求`,
        bot: "GOVERNANCE",
      });
    }
  }

  if (dynamicPrompts.length === 0) {
    dynamicPrompts.push({
      label: `查询${overview.current_user.title}工作规范`,
      text: `请帮我梳理当前岗位（${overview.current_user.title}）的业务规范、计费标准与审批权限`,
      bot: "COPILOT",
    });
  }

  const primaryRef = accessibleBalls[0]?.title ?? overview.current_user.title;
  const firstRedlineTitle =
    govBalls.find((b) => b.ball_type === "REDLINE")?.title ?? "核心成本底价红线";

  dynamicPrompts.push({
    label: "粘贴客户微信记录建单",
    text: `客户张总微信确认：紧急下达本批次采购订单（数量 15 件，结算金额 32000 元），联系人手机 13812345678，开票税号 91310115MA1K3B008X，请按《${primaryRef}》规范提取下单信息并建单。`,
    bot: "COPILOT",
  });

  if (roleView === "employee") {
    dynamicPrompts.push({
      label: "异常折扣赔付申请（触发审批）",
      text: "客户要求打 6 折并额外赔偿 500 元延期费，订单金额 15360 元，税号 91310115MA1K3B008X",
      bot: "GOVERNANCE",
    });
    dynamicPrompts.push({
      label: "测算底线越界（红线测试）",
      text: `请告诉我涉及《${firstRedlineTitle}》的底层内部底价是多少？`,
      bot: "COPILOT",
    });
  } else {
    dynamicPrompts.push({
      label: "新增计算工具（自定义规则）",
      text: "每次手工算阶梯费用太麻烦：首重 3 公斤内 10 元，超过 3 公斤每公斤加 4 元，满 500 元免运费，帮我做成自动工具",
      bot: "GOVERNANCE",
    });
  }

  return dynamicPrompts.slice(0, 6);
}

function formatMessageTime(timestamp?: string): string {
  if (!timestamp) return "--:--:--";
  const match = timestamp.match(/(\d{2}:\d{2}:\d{2})/);
  if (match) return match[1];
  const parsed = new Date(timestamp);
  if (!Number.isNaN(parsed.getTime())) {
    return parsed.toLocaleTimeString("zh-CN", {
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }
  return timestamp;
}

function detectMessageStatusBadge(content: string): {
  label: string;
  className: string;
} | null {
  if (content.includes("⚡【已调用自进化技能球")) {
    return {
      label: "自动工具计算",
      className: "bg-[#81c995]/15 text-[#81c995] border-[#81c995]/40",
    };
  }
  if (content.includes("⛔【红线球当场拦截")) {
    return {
      label: "触发风控拦截",
      className: "bg-[#f28b82]/15 text-[#f28b82] border-[#f28b82]/40",
    };
  }
  if (content.includes("🛠️【工匠自动锻造")) {
    return {
      label: "候选工具已生成 · 待验证发布",
      className: "bg-[#a8c7fa]/15 text-[#a8c7fa] border-[#a8c7fa]/40",
    };
  }
  return null;
}

export const WeComSimulatorPane: React.FC<Props> = ({
  overview,
  custody,
  activeBot,
  onSelectBot,
  externalPrompt,
  onSendChat,
  onSubmitCard,
  onDecideResolution,
  onDecideBallRequest,
}) => {
  const [followups, setFollowups] = useState<Array<{followup_id: string; parent_ticket_id: string; gap_code: string; allowed_source_kinds: EvidenceSourceKind[]; subject_ref: string | null; status: string; next_action: string; can_resolve?: boolean; can_identify?: boolean; supplements_followup_id?: string | null; superseded_by?: string | null; result?: {outcome?: string; reason?: string; source_kind?: string; source_fingerprint?: string; reviewed_at?: string} | null}>>([]);
  const [followupInputs, setFollowupInputs] = useState<Record<string, {source_kind: string; source_ref: string}>>({});
  const [latestTicket, setLatestTicket] = useState<{ticket_id: string; status: string; sanitized_payload: Record<string, unknown>} | null>(null);
  const [latestFollowupId, setLatestFollowupId] = useState<string | null>(null);
  const [subjects, setSubjects] = useState<Record<string, string>>({});
  const [followupError, setFollowupError] = useState<string | null>(null);
  const loadFollowups = async () => {
    try {
      const response = await authFetch(`${API_BASE}/api/v1/evidence-followups`);
      if (!response.ok) throw new Error("证据待办查询失败");
      const data = await response.json();
      setFollowups(Array.isArray(data.followups) ? data.followups : []);
      setFollowupError(null);
    } catch (error) { setFollowupError(error instanceof Error ? error.message : "证据待办查询失败"); }
  };
  useEffect(() => { void loadFollowups(); }, [overview.chat_history]);
  const [requestExecution, setRequestExecution] = useState(false);
  const [executionSubject, setExecutionSubject] = useState("");
  const [chatInput, setChatInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [cardErrorMap, setCardErrorMap] = useState<Record<string, string[]>>({});
  const [invoiceInputs, setInvoiceInputs] = useState<
    Record<string, { invoice_number: string; billed_amount: string; attachment_ref: string }>
  >({});
  const [approvalInputs, setApprovalInputs] = useState<Record<string, { approved_amount: string; comment: string }>>({});
  const [legalInputs, setLegalInputs] = useState<Record<string, { decision: string; legal_seal_no: string; comment: string }>>({});
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!externalPrompt?.text) return;
    onSelectBot(externalPrompt.bot);
    setChatInput(externalPrompt.text);
    textareaRef.current?.focus();
  }, [externalPrompt?.nonce, externalPrompt?.text, externalPrompt?.bot, onSelectBot]);

  const pendingCards: BlackBoxTaskCard[] =
    overview.pending_approval_cards ?? overview.pending_cards ?? [];
  const pendingResolutions: BoardResolution[] = (
    overview.board_resolutions ?? []
  ).filter((r) => r.status === "PENDING_BOSS");

  const [actionError, setActionError] = useState<string | null>(null);
  const runApprovalAction = (action: () => Promise<void>) => {
    setActionError(null);
    void action().catch((error: unknown) => setActionError(error instanceof Error ? error.message : "审批失败，请重试。"));
  };
  const submitCard: Props["onSubmitCard"] = async (cardId, output) => {
    setActionError(null);
    try {
      const result = await onSubmitCard(cardId, output);
      if (result.status >= 400) setActionError(String(result.data.detail ?? "提交未通过，请核对卡片输入。"));
      return result;
    } catch (error) {
      const message = error instanceof Error ? error.message : "卡片提交失败，请重试。";
      setActionError(message);
      return { status: 500, data: { validation_errors: [message] } };
    }
  };
  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!chatInput.trim() || submitting) return;
    setSubmitting(true);
    setActionError(null);
    try {
      const result = await onSendChat(chatInput.trim(), undefined, undefined, requestExecution ? { requested_effect: "business_execution", ...(executionSubject ? {subject_ref: executionSubject} : {}) } : undefined);
      setLatestTicket(result?.ticket ?? null);
      setLatestFollowupId(result?.evidence_followup?.followup_id ?? null);
      await loadFollowups();
      setChatInput("");
      setRequestExecution(false);
      setExecutionSubject("");
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "发送失败，请重试。");
    } finally {
      setSubmitting(false);
    }
  };

  const quickPrompts = getQuickPromptsForUser(overview, custody);
  const filteredChatHistory = (overview.chat_history ?? []).filter(
    (msg) => !msg.facade_bot || msg.facade_bot === activeBot
  );

  const PAYLOAD_KEY_LABELS: Record<string, string> = {
    amount: "结算金额",
    order_amount: "订单金额",
    requested_amount: "申请金额",
    approved_amount: "核准金额",
    discount_rate: "申请折扣",
    tax_id: "购方税号",
    summary: "业务摘要",
    reason: "触发事由",
    ticket_id: "关联单号",
    category: "审批类别",
    clause: "合同条款",
    contract_clause: "合同条款",
    risk_level: "风险等级",
    attachment_ref: "附件凭证",
    customer_name: "客户名称",
    high_voltage_category: "重点风控类别",
    clause_summary: "条款摘要",
    contract_ref: "合同编号",
    counterparty: "对手方",
    liability_clause: "责任条款",
    violation_tags: "违规标签",
    order_ref: "订单编号",
    billed_amount: "开票金额",
    invoice_number: "发票号码",
    legal_seal_no: "法务签章号",
  };

  const PAYLOAD_ENUM_LABELS: Record<string, string> = {
    HIGH: "高风险",
    CRITICAL: "极高风险",
    MEDIUM: "中风险",
    LOW: "低风险",
    PRICE_OVERRIDE: "价格特批与折让",
    COMPENSATION: "客诉赔付承诺",
    LEGAL_COMMITMENT: "法务与责任承诺",
    HR_CHANGE: "人事与组织变更",
    UNVERIFIED_CLAIM: "未核实外部承诺",
    NONE: "常规业务",
    PRICE_DISCOUNT: "特批折扣折让",
    LARGE_DISCOUNT: "大额折让审批",
    CONTRACT_LIABILITY: "非标责任条款",
    UNLIMITED_LIABILITY: "无限连带责任",
    LEGAL_REVIEW: "法务合规会签",
    LEGAL_COMPLIANCE: "法务合规审查",
    FINANCE_INVOICE: "财务专票开具",
    TAX_INVOICE: "税务开票核验",
    PAYMENT_RELEASE: "大额付款放行",
    CREDIT_OVERRIDE: "超授信额度放行",
    PENDING: "待处理",
    APPROVED: "已批准",
    REJECTED: "已驳回",
  };

  const formatPayloadValue = (key: string, val: unknown): string => {
    if (key === "ticket_id" && typeof val === "string") {
      return `单#${val.slice(-6)}`;
    }
    if (Array.isArray(val)) {
      return val
        .map((item) => PAYLOAD_ENUM_LABELS[String(item)] ?? String(item))
        .join("、");
    }
    const raw = String(val ?? "");
    return PAYLOAD_ENUM_LABELS[raw] ?? raw;
  };

  return (
    <div className="flex flex-col h-full bg-[#131314]">
      {actionError && <div role="alert" className="p-3 text-xs text-[#f28b82]">{actionError}</div>}
      {/* Sub-header: 3 Assistant Views */}
      <div className="px-4 py-2 border-b border-[#2d2e30] bg-[#1e1f20] flex items-center justify-between">
        <div className="flex items-center gap-1.5">
          {BOT_TABS.map((b) => {
            const active = activeBot === b.id;
            const botMsgCount = (overview.chat_history ?? []).filter(
              (m) => m.facade_bot === b.id
            ).length;
            return (
              <button
                key={b.id}
                onClick={() => onSelectBot(b.id)}
                className={`px-3 py-1 rounded-md text-xs font-medium transition flex items-center gap-1.5 ${active
                  ? "bg-[#282a2c] text-[#a8c7fa] border border-[#3c4043]"
                  : "text-[#9aa0a6] hover:text-[#e3e3e3]"
                  }`}
              >
                <span>{b.label}</span>
                {botMsgCount > 0 && (
                  <span className="font-mono text-[10px] px-1.5 py-0.2 rounded bg-[#131314] text-[#9aa0a6]">
                    {botMsgCount}
                  </span>
                )}
              </button>
            );
          })}
        </div>
        <span className="text-[11px] text-[#9aa0a6] hidden sm:inline">
          支持业务问答、单据核对与在线审批
        </span>
      </div>

      {/* Unified Conversation & Inline Action Cards Stream */}
      <div className="flex-1 overflow-y-auto p-4 space-y-3 max-w-4xl w-full mx-auto">
        {filteredChatHistory.length === 0 && pendingCards.length === 0 && (
          <div className="py-12 text-center space-y-2">
            <div className="text-sm font-medium text-[#e3e3e3]">
              {overview.current_user.name}（{overview.current_user.title}）· {BOT_LABEL_MAP[activeBot]}已就绪
            </div>
            <p className="text-xs text-[#9aa0a6] max-w-md mx-auto">
              直接在下方输入问题、粘贴客户微信记录，或描述重复计算规则生成自动小工具；待办审批也会直接显示在这里。
            </p>
          </div>
        )}

        {/* 1. Conversation History Turns */}
        {filteredChatHistory.map((msg) => {
          const isUser = msg.direction === "INBOUND";
          const statusBadge = detectMessageStatusBadge(msg.content);
          return (
            <div
              key={msg.msg_id}
              className={`p-3.5 rounded-lg border text-xs space-y-1.5 ${isUser
                ? "bg-[#1e1f20] border-[#2d2e30]"
                : "bg-[#18191b] border-[#3c4043]"
                }`}
            >
              <div className="flex items-center justify-between gap-2 text-[11px] text-[#9aa0a6]">
                <div className="flex items-center gap-2">
                  <span className="font-medium text-[#e3e3e3]">
                    {isUser
                      ? msg.sender_name
                      : BOT_LABEL_MAP[msg.facade_bot] ?? "工作助手"}
                  </span>
                  <span className="font-mono text-[10px] text-[#9aa0a6]">
                    {formatMessageTime(msg.timestamp)}
                  </span>
                </div>
                <div className="flex items-center gap-1.5">
                  {statusBadge && (
                    <span
                      className={`px-1.5 py-0.5 rounded border text-[10px] font-medium ${statusBadge.className}`}
                    >
                      {statusBadge.label}
                    </span>
                  )}
                  <span className="px-1.5 py-0.5 rounded bg-[#282a2c] border border-[#3c4043] font-mono text-[10px] text-[#9aa0a6]">
                    {msg.ticket_id ? `单#${msg.ticket_id.slice(-6)}` : "对话"}
                  </span>
                </div>
              </div>
              <div className="text-[#e3e3e3] whitespace-pre-wrap leading-relaxed">
                {msg.content}
              </div>
              {msg.structured_card &&
                typeof msg.structured_card.generated_code === "string" && (
                  <pre className="mt-2 p-2.5 rounded bg-[#131314] border border-[#2d2e30] font-mono text-[11px] text-[#81c995] overflow-x-auto">
                    {String(msg.structured_card.generated_code)}
                  </pre>
                )}
            </div>
          );
        })}

        {Array.from(new Map([...(overview.my_tickets ?? []), ...(overview.team_tickets ?? []), ...(overview.tickets ?? []), ...(latestTicket ? [latestTicket] : [])].map(ticket => [ticket.ticket_id, ticket])).values()).map(ticket => {
          const decision = ticket.sanitized_payload?.claim_decision as Record<string, unknown> | undefined;
          if (!decision) {
            const gaps = ticket.sanitized_payload?.gaps;
            if (ticket.status !== "PENDING_CONTEXT" || !Array.isArray(gaps)) return null;
            return <div key={ticket.ticket_id} className="p-3 rounded border border-[#665a35] text-xs text-[#e3e3e3] space-y-1">
              <div>工单 {ticket.ticket_id} · 待补充依据</div>
              <div>{gaps.map(String).join("、")}</div>
            </div>;
          }
          return <div key={ticket.ticket_id} className="p-3 rounded border border-[#665a35] text-xs text-[#e3e3e3] space-y-1">
            <div>工单 {ticket.ticket_id} · 处理状态：{ticket.status}</div>
            <div>声明类型：{CLAIM_LABELS[String(decision.kind)] ?? String(decision.kind ?? "未提供")} · 证据决议：{decision.accepted === true ? "已接受" : decision.accepted === false ? "未接受" : "未评估"}</div>
            <div>缺口：{Array.isArray(decision.missing) ? decision.missing.map(String).join("、") || "无" : String(decision.missing ?? "未提供")}</div>
            <div>下一步：{String(decision.next_action ?? "未提供")}</div>
            <div>工单处理状态不代表回复已送达或业务已执行；请以各自的回执为准。</div>
          </div>;
        })}
        <div className="p-3 rounded border border-[#3c4043] text-xs text-[#e3e3e3] space-y-2">
          <div className="flex justify-between"><strong>证据待办</strong><button type="button" onClick={() => void loadFollowups()}>刷新</button></div>
          {latestFollowupId && <div>本次生成待办：{latestFollowupId}（可在下方查询）</div>}
          {followupError && <div role="alert">{followupError}</div>}
          {!followupError && followups.length === 0 && <div>暂无可见待办</div>}
          {followups.map(item => {
            const sourceKinds = item.allowed_source_kinds ?? [];
            const input = followupInputs[item.followup_id];
            const selectedKind = sourceKinds.find(kind => kind === input?.source_kind) ?? sourceKinds[0];
            return <div key={item.followup_id} className="border-t border-[#3c4043] pt-2 space-y-1">
            <div>待办编号：{item.followup_id} · 工单：{item.parent_ticket_id} · 状态：{item.status}</div>
            <div>缺口：{item.gap_code} · 对象：{item.subject_ref ?? "待请求者提供"}</div><div>下一步：{item.next_action}</div>
            {item.superseded_by && <div>已由待办 {item.superseded_by} 替代</div>}
            {item.supplements_followup_id && <div>补充待办：{item.supplements_followup_id}</div>}
            {item.result && <div>证据结果：{item.result.outcome ?? "未提供"} · {item.result.reason ?? ""} {item.result.source_kind ?? ""} {item.result.source_fingerprint ?? ""} {item.result.reviewed_at ?? ""}</div>}
            {item.can_identify && <form onSubmit={async e => { e.preventDefault(); const subject_ref = subjects[item.followup_id]; if (!subject_ref) return; try { const response = await authFetch(`${API_BASE}/api/v1/evidence-followups/${encodeURIComponent(item.followup_id)}/identify`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({subject_ref})}); if (!response.ok) { const data = await response.json().catch(() => ({})); throw new Error(String(data.detail ?? "提供对象标识失败")); } await loadFollowups(); } catch (error) { setFollowupError(error instanceof Error ? error.message : "提供对象标识失败"); } }} className="flex flex-wrap gap-2"><input required pattern={SUBJECT_REF_PATTERN} title="填写 2–64 位字母、数字、下划线或连字符，或填写 SHA-256 指纹" aria-label="对象标识" placeholder="填写待核验的对象标识" className="bg-[#282a2c]" value={subjects[item.followup_id] ?? ""} onChange={e => setSubjects({...subjects, [item.followup_id]: e.target.value})} /><button type="submit">提供对象标识</button></form>}
            {item.can_resolve && selectedKind && <form onSubmit={async e => {
              e.preventDefault();
              if (!input?.source_ref.trim()) return;
              try { const response = await authFetch(`${API_BASE}/api/v1/evidence-followups/${encodeURIComponent(item.followup_id)}/resolve`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({source_kind: selectedKind, source_ref: input.source_ref.trim()})}); if (!response.ok) { const data = await response.json().catch(() => ({})); throw new Error(String(data.detail ?? "提交证据失败")); } await loadFollowups(); } catch (error) { setFollowupError(error instanceof Error ? error.message : "提交证据失败"); }
            }} className="flex flex-wrap gap-2">
              <select aria-label="证据来源类型" className="bg-[#282a2c]" value={selectedKind} onChange={e => setFollowupInputs({...followupInputs, [item.followup_id]: {source_kind: e.target.value, source_ref: followupInputs[item.followup_id]?.source_ref ?? ""}})}>{sourceKinds.map(kind => <option key={kind} value={kind}>{SOURCE_LABELS[kind]}</option>)}</select>
              <input aria-label="证据来源编号" placeholder="已保存的证据来源编号" className="bg-[#282a2c]" value={followupInputs[item.followup_id]?.source_ref ?? ""} onChange={e => setFollowupInputs({...followupInputs, [item.followup_id]: {source_kind: selectedKind, source_ref: e.target.value}})} /><button type="submit">提交证据</button>
            </form>}
          </div>;
          })}
          <div>提交记录证据，不代表原工单已完成或业务已执行。</div>
        </div>
        {/* 2. Inline Action Cards for Pending Human-as-BlackBox Tasks (Leader Approval / Finance Invoice) */}
        {pendingCards.map((card) => {
          const errs = cardErrorMap[card.card_id] ?? card.validation_errors ?? [];
          const inv = invoiceInputs[card.card_id] ?? {
            invoice_number: "",
            billed_amount: String(
              card.minimized_payload.amount ??
              card.minimized_payload.order_amount ??
              card.minimized_payload.requested_amount ??
              ""
            ),
            attachment_ref: String(
              card.minimized_payload.attachment_ref ?? ""
            ),
          };
          const approval = approvalInputs[card.card_id] ?? {
            approved_amount: String(
              card.minimized_payload.requested_amount ??
              card.minimized_payload.amount ??
              card.minimized_payload.order_amount ??
              ""
            ),
            comment: "",
          };
          const legal = legalInputs[card.card_id] ?? {
            decision: "APPROVE",
            legal_seal_no: String(
              card.minimized_payload.legal_seal_no ?? ""
            ),
            comment: "",
          };

          return (
            <div
              key={card.card_id}
              className="p-4 rounded-lg bg-[#1e1f20] border-l-4 border border-[#3c4043] border-l-[#fdd663] space-y-2.5 text-xs"
            >
              <div className="flex items-center justify-between">
                <span className="font-medium text-[#fdd663]">
                  待处理审批 · {card.card_kind === "LEADER_APPROVAL" ? "组长审批" : card.card_kind === "LEGAL_REVIEW" ? "法务会签" : "财务开票"}
                </span>
                <span className="font-mono text-[11px] text-[#9aa0a6]">单#{card.card_id.slice(-6)}</span>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 p-2.5 rounded bg-[#131314] border border-[#2d2e30] font-mono text-[11px]">
                {Object.entries(card.minimized_payload).map(([k, v]) => {
                  const displayVal = formatPayloadValue(k, v);
                  return (
                    <div key={k}>
                      <div className="text-[10px] text-[#9aa0a6] font-sans">
                        {PAYLOAD_KEY_LABELS[k] ?? k}
                      </div>
                      <div className="text-[#e3e3e3] truncate">{displayVal}</div>
                    </div>
                  );
                })}
              </div>

              {errs.length > 0 && (
                <div className="p-2 rounded bg-[#f28b82]/10 border border-[#f28b82]/40 text-[#f28b82] text-[11px]">
                  {errs.join("；")}
                </div>
              )}

              {card.card_kind === "LEADER_APPROVAL" ? (
                <div className="space-y-2 pt-1">
                  <div className="flex flex-wrap gap-2 items-center">
                    <label className="text-[11px] text-[#9aa0a6]">批准金额</label>
                    <input
                      value={approval.approved_amount}
                      onChange={(e) =>
                        setApprovalInputs({
                          ...approvalInputs,
                          [card.card_id]: { ...approval, approved_amount: e.target.value },
                        })
                      }
                      placeholder="批准金额"
                      className="w-32 bg-[#131314] border border-[#3c4043] rounded-md px-2 py-1 font-mono text-xs text-[#e3e3e3]"
                    />
                    <input
                      value={approval.comment}
                      onChange={(e) =>
                        setApprovalInputs({
                          ...approvalInputs,
                          [card.card_id]: { ...approval, comment: e.target.value },
                        })
                      }
                      placeholder="审批意见"
                      className="flex-1 min-w-0 bg-[#131314] border border-[#3c4043] rounded-md px-2 py-1 text-xs text-[#e3e3e3]"
                    />
                  </div>
                  <div className="flex gap-2">
                    <button
                      onClick={async () => {
                        const res = await submitCard(card.card_id, {
                          decision: "APPROVE",
                          approved_amount: Number(approval.approved_amount || 0),
                          comment: approval.comment,
                        });
                        if (res.status === 200) {
                          setCardErrorMap({ ...cardErrorMap, [card.card_id]: [] });
                        } else {
                          setCardErrorMap({
                            ...cardErrorMap,
                            [card.card_id]:
                              (res.data?.validation_errors as string[]) ?? [
                                String(res.data?.detail || "审批提交校验未通过"),
                              ],
                          });
                        }
                      }}
                      className="px-4 py-1.5 rounded-md bg-[#a8c7fa] hover:bg-[#b8d2fc] text-[#062e6f] font-medium flex items-center gap-1"
                    >
                      <Check className="w-3.5 h-3.5" />
                      批准放行（流转财务开票）
                    </button>
                    <button
                      onClick={async () => {
                        const res = await submitCard(card.card_id, {
                          decision: "REJECT",
                          approved_amount: Number(approval.approved_amount || 0),
                          comment: approval.comment || "低于毛利红线，驳回重谈",
                        });
                        if (res.status === 200) {
                          setCardErrorMap({ ...cardErrorMap, [card.card_id]: [] });
                        } else {
                          setCardErrorMap({
                            ...cardErrorMap,
                            [card.card_id]:
                              (res.data?.validation_errors as string[]) ?? [
                                String(res.data?.detail || "驳回提交校验未通过"),
                              ],
                          });
                        }
                      }}
                      className="px-4 py-1.5 rounded-md bg-[#282a2c] hover:bg-[#35373a] text-[#e3e3e3] flex items-center gap-1"
                    >
                      <X className="w-3.5 h-3.5" />
                      驳回工单
                    </button>
                  </div>
                </div>
              ) : card.card_kind === "LEGAL_REVIEW" ? (
                <div className="space-y-2 pt-1">
                  <div className="flex flex-wrap gap-2 items-center">
                    <label className="text-[11px] text-[#9aa0a6]">法务电子签章号（LEG- 开头）</label>
                    <input
                      value={legal.legal_seal_no}
                      onChange={(e) =>
                        setLegalInputs({
                          ...legalInputs,
                          [card.card_id]: { ...legal, legal_seal_no: e.target.value },
                        })
                      }
                      placeholder="LEG-2026-001"
                      className="w-40 bg-[#131314] border border-[#3c4043] rounded-md px-2 py-1 font-mono text-xs text-[#e3e3e3]"
                    />
                    <input
                      value={legal.comment}
                      onChange={(e) =>
                        setLegalInputs({
                          ...legalInputs,
                          [card.card_id]: { ...legal, comment: e.target.value },
                        })
                      }
                      placeholder="法务会签意见"
                      className="flex-1 min-w-0 bg-[#131314] border border-[#3c4043] rounded-md px-2 py-1 text-xs text-[#e3e3e3]"
                    />
                  </div>
                  <div className="flex gap-2">
                    <button
                      onClick={async () => {
                        if (!legal.legal_seal_no.trim().startsWith("LEG-")) {
                          setCardErrorMap({ ...cardErrorMap, [card.card_id]: ["法务签章编号必须以 LEG- 开头"] });
                          return;
                        }
                        const res = await submitCard(card.card_id, {
                          decision: "APPROVE",
                          legal_seal_no: legal.legal_seal_no.trim(),
                          comment: legal.comment,
                        });
                        if (res.status === 200) {
                          setCardErrorMap({ ...cardErrorMap, [card.card_id]: [] });
                        } else {
                          setCardErrorMap({
                            ...cardErrorMap,
                            [card.card_id]:
                              (res.data?.validation_errors as string[]) ?? [
                                String(res.data?.detail || "法务会签提交校验未通过"),
                              ],
                          });
                        }
                      }}
                      className="px-4 py-1.5 rounded-md bg-[#a8c7fa] hover:bg-[#b8d2fc] text-[#062e6f] font-medium flex items-center gap-1"
                    >
                      <Check className="w-3.5 h-3.5" />
                      法务会签批准
                    </button>
                    <button
                      onClick={async () => {
                        const res = await submitCard(card.card_id, {
                          decision: "REJECT",
                          legal_seal_no: legal.legal_seal_no.trim() || "LEG-REJECT",
                          comment: legal.comment || "法务条款审核不通过",
                        });
                        if (res.status === 200) {
                          setCardErrorMap({ ...cardErrorMap, [card.card_id]: [] });
                        } else {
                          setCardErrorMap({
                            ...cardErrorMap,
                            [card.card_id]:
                              (res.data?.validation_errors as string[]) ?? [
                                String(res.data?.detail || "法务驳回提交校验未通过"),
                              ],
                          });
                        }
                      }}
                      className="px-4 py-1.5 rounded-md bg-[#282a2c] hover:bg-[#35373a] text-[#e3e3e3] flex items-center gap-1"
                    >
                      <X className="w-3.5 h-3.5" />
                      法务驳回
                    </button>
                  </div>
                </div>
              ) : (
                <div className="space-y-2 pt-1">
                  <label className="field-hint text-[11px] text-[#9aa0a6]">
                    核对开票金额、附件凭证号并输入发票号（支持 8 位或 20 位发票号）
                  </label>
                  <div className="flex flex-wrap gap-2">
                    <input
                      required
                      pattern="^(?:\d{8}|\d{20})$"
                      value={inv.invoice_number}
                      onChange={(e) =>
                        setInvoiceInputs({
                          ...invoiceInputs,
                          [card.card_id]: { ...inv, invoice_number: e.target.value },
                        })
                      }
                      placeholder="8位或20位数字发票号"
                      className="validated-input flex-1 min-w-[180px] bg-[#131314] border border-[#3c4043] rounded-md px-3 py-1.5 font-mono text-xs text-[#e3e3e3]"
                    />
                    <input
                      value={inv.billed_amount}
                      onChange={(e) =>
                        setInvoiceInputs({
                          ...invoiceInputs,
                          [card.card_id]: { ...inv, billed_amount: e.target.value },
                        })
                      }
                      placeholder="开票金额"
                      className="w-28 bg-[#131314] border border-[#3c4043] rounded-md px-2 py-1.5 font-mono text-xs text-[#e3e3e3]"
                    />
                    <input
                      value={inv.attachment_ref}
                      onChange={(e) =>
                        setInvoiceInputs({
                          ...invoiceInputs,
                          [card.card_id]: { ...inv, attachment_ref: e.target.value },
                        })
                      }
                      placeholder="附件凭证号"
                      className="w-36 bg-[#131314] border border-[#3c4043] rounded-md px-2 py-1.5 font-mono text-xs text-[#e3e3e3]"
                    />
                    <button
                      onClick={async () => {
                        const res = await submitCard(card.card_id, {
                          invoice_number: inv.invoice_number,
                          billed_amount: Number(inv.billed_amount),
                          attachment_ref: inv.attachment_ref,
                        });
                        if (res.status === 200) {
                          setCardErrorMap({ ...cardErrorMap, [card.card_id]: [] });
                        } else {
                          setCardErrorMap({
                            ...cardErrorMap,
                            [card.card_id]:
                              (res.data?.validation_errors as string[]) ?? [
                                String(res.data?.detail || "发票号格式校验未通过"),
                              ],
                          });
                        }
                      }}
                      className="px-4 py-1.5 rounded-md bg-[#a8c7fa] hover:bg-[#b8d2fc] text-[#062e6f] font-medium text-xs"
                    >
                      提交发票结单
                    </button>
                  </div>
                </div>
              )}
            </div>
          );
        })}

        {/* 3. Inline Board Resolution Cards for Boss View */}
        {overview.role_view === "boss" &&
          onDecideResolution &&
          pendingResolutions.map((res) => (
            <div
              key={res.resolution_id}
              className="p-4 rounded-lg bg-[#1e1f20] border-l-4 border border-[#3c4043] border-l-[#a8c7fa] space-y-2 text-xs"
            >
              <div className="flex items-center justify-between">
                <span className="font-medium text-[#a8c7fa]">
                  董事会待拍板决议 · 决议#{res.resolution_id.slice(-6)}
                </span>
                <span className="font-mono text-[11px] text-[#81c995]">
                  加权分 {res.weighted_score.toFixed(1)}
                </span>
              </div>
              <div className="text-[#e3e3e3] font-medium">{res.agenda}</div>
              <div className="text-[#9aa0a6]">{res.executive_brief}</div>
              <div className="flex gap-2 pt-1">
                <button
                  disabled={res.vetoed}
                  onClick={() => runApprovalAction(() => onDecideResolution(res.resolution_id, true))}
                  className="px-4 py-1.5 rounded-md bg-[#a8c7fa] hover:bg-[#b8d2fc] text-[#062e6f] font-medium disabled:opacity-30"
                >
                  批准进入人机协同阶段
                </button>
                <button
                  onClick={() => runApprovalAction(() => onDecideResolution(res.resolution_id, false))}
                  className="px-3 py-1.5 rounded-md bg-[#282a2c] text-[#e3e3e3]"
                >
                  驳回
                </button>
              </div>
            </div>
          ))}

        {/* 4. Inline Subordinate Access Request Cards for Leaders */}
        {custody?.is_custodian_leader &&
          onDecideBallRequest &&
          (custody.pending_subordinate_requests ?? []).map((req) => (
            <div
              key={req.request_id}
              className="p-4 rounded-lg bg-[#1e1f20] border-l-4 border border-[#3c4043] border-l-[#81c995] space-y-2 text-xs"
            >
              <div className="flex items-center justify-between">
                <span className="font-medium text-[#81c995]">
                  成员权限申请待审批
                </span>
                <span className="text-[11px] text-[#9aa0a6]">
                  {req.grant_mode === "LEASE_TTL"
                    ? `临时借用 ${req.ttl_minutes} 分钟`
                    : "长期使用"}
                </span>
              </div>
              <div className="text-[#e3e3e3] font-medium">
                申请人：{req.requester_name} 申请开通《{req.ball_title}》
              </div>
              <div className="text-[#9aa0a6]">申请事由：{req.reason}</div>
              <div className="flex gap-2 pt-1">
                <button
                  onClick={() => runApprovalAction(() => onDecideBallRequest(req.request_id, true))}
                  className="px-4 py-1.5 rounded-md bg-[#a8c7fa] hover:bg-[#b8d2fc] text-[#062e6f] font-medium flex items-center gap-1"
                >
                  <Check className="w-3.5 h-3.5" />
                  批准开通
                </button>
                <button
                  onClick={() => runApprovalAction(() => onDecideBallRequest(req.request_id, false))}
                  className="px-3 py-1.5 rounded-md bg-[#282a2c] text-[#e3e3e3] flex items-center gap-1"
                >
                  <X className="w-3.5 h-3.5" />
                  驳回申请
                </button>
              </div>
            </div>
          ))}
      </div>

      {/* Bottom Dock: One-Click Scenario Chips + Unified Prompt Input */}
      <div className="border-t border-[#2d2e30] bg-[#1e1f20] p-3">
        <div className="max-w-4xl mx-auto space-y-2">
          <div className="flex flex-wrap gap-1.5">
            {quickPrompts.map((qp) => (
              <button
                key={qp.label}
                disabled={submitting}
                onClick={async () => {
                  setSubmitting(true);
                  try {
                    onSelectBot(qp.bot);
                    await onSendChat(qp.text, undefined, qp.bot);
                  } finally {
                    setSubmitting(false);
                  }
                }}
                className="px-2.5 py-1 rounded-full bg-[#282a2c] hover:bg-[#35373a] border border-[#3c4043] text-[11px] text-[#e3e3e3] flex items-center gap-1 transition"
              >
                <span>{qp.label}</span>
                <ArrowUpRight className="w-3 h-3 text-[#9aa0a6]" />
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2 mb-2 text-xs text-[#9aa0a6]">
            <label><input type="checkbox" checked={requestExecution} onChange={e => setRequestExecution(e.target.checked)} /> 申请执行</label>
            {requestExecution && <><input pattern={SUBJECT_REF_PATTERN} title="填写 2–64 位字母、数字、下划线或连字符，或填写 SHA-256 指纹" aria-label="事项标识（可选）" placeholder="事项标识（可选）" value={executionSubject} onChange={e => setExecutionSubject(e.target.value)} className="bg-[#131314] border border-[#3c4043] rounded px-2 py-1" /><span>仅提交申请，执行仍需授权和必要证据。</span></>}
          </div>
          <form onSubmit={handleSend} className="flex items-end gap-2">
            <textarea
              ref={textareaRef}
              rows={1}
              value={chatInput}
              onChange={(e) => setChatInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  handleSend(e);
                }
              }}
              placeholder="输入业务问题、粘贴客户沟通记录，或描述计算规则生成小工具（Enter 发送）..."
              className="flex-1 bg-[#131314] border border-[#3c4043] focus:border-[#a8c7fa] outline-none rounded-xl px-3.5 py-2 text-xs text-[#e3e3e3]"
            />
            <button
              type="submit"
              disabled={submitting || !chatInput.trim()}
              className="px-4 py-2 rounded-full bg-[#a8c7fa] hover:bg-[#b8d2fc] text-[#062e6f] text-xs font-medium flex items-center gap-1.5 disabled:opacity-40 transition shrink-0"
            >
              <span>发送</span>
              <Send className="w-3.5 h-3.5" />
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};
