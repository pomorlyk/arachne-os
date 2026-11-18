import React, { useCallback, useEffect, useState } from "react";
import {
  decideMemoryCandidateBall,
  fetchMemoryCandidateBalls,
  publishEvolutionCandidate,
} from "../api";
import { ArenaReport, ArenaSampleResult, MemoryCandidateBallItem } from "../types";

export type CandidateReviewReport = Pick<
  ArenaReport,
  "proposal_id" | "promoted" | "source_hash" | "candidate_status" | "validation_status"
> & {
  proposer_id?: string;
  sample_results?: ArenaSampleResult[];
  generated_code?: string;
};

interface EditableSampleItem {
  input_payload: Record<string, unknown>;
  expected_output: unknown;
}

function buildInitialSamples(report: CandidateReviewReport): EditableSampleItem[] {
  const fromArena: EditableSampleItem[] = (report.sample_results ?? [])
    .filter(
      (s) =>
        s &&
        typeof s.input_payload === "object" &&
        s.input_payload !== null &&
        !Array.isArray(s.input_payload)
    )
    .map((s) => ({
      input_payload: { ...s.input_payload },
      expected_output:
        s.expected_output !== undefined ? s.expected_output : (s.actual_output ?? 0),
    }));

  if (fromArena.length >= 3) {
    return fromArena.slice(0, 3);
  }

  const basePayload =
    fromArena[0]?.input_payload ?? { quantity: 15, amount: 320, weight: 6 };
  const baseExpected = fromArena[0]?.expected_output ?? 22;

  const padded: EditableSampleItem[] = [...fromArena];
  const multipliers = [1, 1.5, 2];
  while (padded.length < 3) {
    const idx = padded.length;
    const factor = multipliers[idx] ?? idx + 1;
    const nextPayload: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(basePayload)) {
      nextPayload[k] = typeof v === "number" ? Math.round(v * factor * 100) / 100 : v;
    }
    padded.push({
      input_payload: nextPayload,
      expected_output:
        typeof baseExpected === "number"
          ? Math.round(baseExpected * factor * 100) / 100
          : baseExpected,
    });
  }
  return padded;
}

function parseScalarValue(raw: string): unknown {
  const trimmed = raw.trim();
  if (trimmed === "") return "";
  if (trimmed === "true") return true;
  if (trimmed === "false") return false;
  const num = Number(trimmed);
  if (!Number.isNaN(num) && trimmed !== "") return num;
  try {
    return JSON.parse(trimmed);
  } catch {
    return raw;
  }
}

function formatScalarValue(val: unknown): string {
  if (val === undefined || val === null) return "";
  if (typeof val === "string" || typeof val === "number" || typeof val === "boolean") {
    return String(val);
  }
  try {
    return JSON.stringify(val);
  } catch {
    return String(val);
  }
}

const VALIDATION_STATUS_LABELS: Record<string, string> = {
  PENDING_INDEPENDENT_REVIEW: "待独立复核",
  PENDING: "待独立复核",
  VALIDATED: "已通过复核",
  PASSED: "已通过验证",
  REJECTED: "未通过复核",
  FAILED: "验证未通过",
  SYNTHETIC_ONLY: "合成样本初验",
  UNVALIDATED: "待独立验证",
  SANDBOX_ONLY: "仅沙箱试跑",
};

export function CandidateReview({
  report,
  reviewerId,
  onPublished,
}: {
  report: CandidateReviewReport;
  reviewerId?: string;
  onPublished?: (report?: CandidateReviewReport) => Promise<void>;
}) {
  const [formSamples, setFormSamples] = useState<EditableSampleItem[]>(() =>
    buildInitialSamples(report)
  );
  const [samplesJson, setSamplesJson] = useState<string>(() =>
    JSON.stringify(buildInitialSamples(report), null, 2)
  );
  const [showRawJson, setShowRawJson] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    const initial = buildInitialSamples(report);
    setFormSamples(initial);
    setSamplesJson(JSON.stringify(initial, null, 2));
  }, [report.proposal_id]);

  if (report.promoted || report.candidate_status === "ACTIVE") return null;
  if (report.proposer_id && report.proposer_id === reviewerId) {
    return (
      <p className="text-xs text-[#fdd663]">
        当前账号为该候选工具发起人，请由另一名有权限的管理账号独立审核并发布。
      </p>
    );
  }
  if (report.candidate_status === "REJECTED") {
    const statusLabel =
      (report.validation_status &&
        VALIDATION_STATUS_LABELS[report.validation_status]) ||
      report.validation_status ||
      "未通过验证";
    return <p className="text-xs text-[#f28b82]">候选已拒绝 · {statusLabel}</p>;
  }

  const syncSamplesToState = (next: EditableSampleItem[]) => {
    setFormSamples(next);
    setSamplesJson(JSON.stringify(next, null, 2));
  };

  const handleParamValueChange = (
    sampleIdx: number,
    paramKey: string,
    rawVal: string
  ) => {
    const next = formSamples.map((item, idx) =>
      idx === sampleIdx
        ? {
            ...item,
            input_payload: {
              ...item.input_payload,
              [paramKey]: parseScalarValue(rawVal),
            },
          }
        : item
    );
    syncSamplesToState(next);
  };

  const handleExpectedOutputChange = (sampleIdx: number, rawVal: string) => {
    const next = formSamples.map((item, idx) =>
      idx === sampleIdx
        ? { ...item, expected_output: parseScalarValue(rawVal) }
        : item
    );
    syncSamplesToState(next);
  };

  const validationLabel =
    (report.validation_status &&
      VALIDATION_STATUS_LABELS[report.validation_status]) ||
    report.validation_status ||
    "待独立验证";

  return (
    <form
      className="space-y-2.5 text-xs pt-2 border-t border-[#2d2e30]"
      onSubmit={async (event) => {
        event.preventDefault();
        if (!reviewerId || !report.source_hash || !confirmed || busy) return;
        setMessage(null);
        try {
          const samples: unknown = JSON.parse(samplesJson);
          if (
            !Array.isArray(samples) ||
            samples.length < 3 ||
            samples.some(
              (sample) =>
                !sample ||
                typeof sample.input_payload !== "object" ||
                Array.isArray(sample.input_payload) ||
                sample.input_payload === null ||
                !("expected_output" in sample)
            )
          ) {
            throw new Error(
              "请提供至少 3 组独立测试样本，每组包含输入参数和预期结果。"
            );
          }
          setBusy(true);
          const result = await publishEvolutionCandidate(report.proposal_id, {
            reviewer_id: reviewerId,
            approved_source_hash: report.source_hash,
            independent_samples: samples,
          });
          setMessage(
            result.report?.promoted === true
              ? "独立复核通过，候选工具已正式发布启用。"
              : `尚未发布：${result.status ?? "请核对试跑验证结果"}`
          );
          await onPublished?.(result.report);
        } catch (error) {
          setMessage(
            error instanceof Error ? error.message : "发布失败，请检查样本后重试。"
          );
        } finally {
          setBusy(false);
        }
      }}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[#fdd663] font-medium">
          候选技能尚未挂载 · {validationLabel}{report.validation_status && validationLabel !== report.validation_status ? `（${report.validation_status}）` : ""}
        </span>
        <span className="font-mono text-[10px] text-[#9aa0a6]">
          代码校验指纹：
          {report.source_hash
            ? report.source_hash.length > 24
              ? `${report.source_hash.slice(0, 16)}…`
              : report.source_hash
            : "未提供，无法发布"}
        </span>
      </div>

      {/* Form-based Editable Pre-filled Test Samples */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between text-[11px] text-[#9aa0a6]">
          <span>
            已自动预填 {formSamples.length} 组试跑测试样本（可直接修改参数或预期结果）
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                const template = formSamples[formSamples.length - 1] ?? {
                  input_payload: { quantity: 10, amount: 100 },
                  expected_output: 10,
                };
                syncSamplesToState([
                  ...formSamples,
                  {
                    input_payload: { ...template.input_payload },
                    expected_output: template.expected_output,
                  },
                ]);
              }}
              className="text-[#a8c7fa] hover:underline"
            >
              + 新增样本行
            </button>
            <button
              type="button"
              onClick={() => setShowRawJson((v) => !v)}
              className="text-[#9aa0a6] hover:text-[#e3e3e3] underline"
            >
              {showRawJson ? "收起原始数据" : "查看原始数据"}
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
          {formSamples.map((sample, sIdx) => (
            <div
              key={sIdx}
              className="p-2 rounded bg-[#131314] border border-[#2d2e30] space-y-1.5"
            >
              <div className="text-[10px] font-medium text-[#a8c7fa]">
                测试样本 #{sIdx + 1}
              </div>
              {Object.entries(sample.input_payload).map(([k, v]) => (
                <div key={k} className="flex items-center justify-between gap-1.5">
                  <span className="text-[10px] text-[#9aa0a6] truncate">{k}</span>
                  <input
                    value={formatScalarValue(v)}
                    onChange={(e) =>
                      handleParamValueChange(sIdx, k, e.target.value)
                    }
                    className="w-24 bg-[#1e1f20] border border-[#3c4043] rounded px-1.5 py-0.5 font-mono text-[11px] text-[#e3e3e3]"
                  />
                </div>
              ))}
              <div className="flex items-center justify-between gap-1.5 pt-1 border-t border-[#2d2e30]">
                <span className="text-[10px] text-[#81c995]">预期结果</span>
                <input
                  value={formatScalarValue(sample.expected_output)}
                  onChange={(e) =>
                    handleExpectedOutputChange(sIdx, e.target.value)
                  }
                  className="w-24 bg-[#1e1f20] border border-[#81c995]/50 rounded px-1.5 py-0.5 font-mono text-[11px] text-[#81c995]"
                />
              </div>
            </div>
          ))}
        </div>
      </div>

      <label className="block text-[#9aa0a6]">
        独立测试样本数据（至少 3 项，与上方表单实时同步）
        <textarea
          required
          value={samplesJson}
          onChange={(event) => {
            const raw = event.target.value;
            setSamplesJson(raw);
            try {
              const parsed = JSON.parse(raw);
              if (Array.isArray(parsed)) {
                setFormSamples(parsed as EditableSampleItem[]);
              }
            } catch {
              // Keep raw text while user is typing
            }
          }}
          placeholder={'[{"input_payload":{},"expected_output":{}}]'}
          className={`block w-full mt-1 p-2 rounded bg-[#131314] border border-[#3c4043] font-mono text-[11px] ${showRawJson ? "" : "max-h-20"}`}
        />
      </label>

      <label className="flex gap-2 items-center text-[#e3e3e3] cursor-pointer">
        <input
          type="checkbox"
          checked={confirmed}
          onChange={(event) => setConfirmed(event.target.checked)}
        />
        <span>我已核对上方代码与预填测试样本，确认独立复核无误并准予发布。</span>
      </label>

      <button
        disabled={!reviewerId || !report.source_hash || !confirmed || busy}
        className="px-3 py-1.5 rounded bg-[#a8c7fa] hover:bg-[#b8d2fc] text-[#062e6f] font-medium disabled:opacity-40"
      >
        {busy ? "正在验证并发布…" : "批准并发布候选工具"}
      </button>

      {message && (
        <p role="status" className="text-[#fdd663] whitespace-pre-wrap">
          {message}
        </p>
      )}
    </form>
  );
}

/** 记忆蒸馏候选知识卡片独立复核区（对接 /api/v1/memory/candidate-balls/*） */
export const MemoryCandidateBallReviewSection: React.FC<{
  reviewerId?: string;
  onReviewed?: () => Promise<void>;
  onToast?: (text: string, kind?: "ok" | "err") => void;
}> = ({ reviewerId, onReviewed, onToast }) => {
  const [candidates, setCandidates] = useState<MemoryCandidateBallItem[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [commentMap, setCommentMap] = useState<Record<string, string>>({});

  const loadCandidates = useCallback(async () => {
    setLoading(true);
    try {
      const raw = await fetchMemoryCandidateBalls();
      const list = Array.isArray(raw)
        ? raw
        : Array.isArray(raw?.candidate_balls)
          ? raw.candidate_balls
          : Array.isArray(raw?.candidates)
            ? raw.candidates
            : Array.isArray(raw?.balls)
              ? raw.balls
              : [];
      setCandidates(
        list.filter((item) => !item.status || item.status === "CANDIDATE")
      );
    } catch {
      setCandidates([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadCandidates();
  }, [loadCandidates]);

  const handleDecide = async (ball: MemoryCandidateBallItem, approve: boolean) => {
    if (!reviewerId || busyId) return;
    setBusyId(ball.ball_id);
    try {
      await decideMemoryCandidateBall(ball.ball_id, {
        approve,
        reviewer_id: reviewerId,
        comment:
          commentMap[ball.ball_id]?.trim() ||
          (approve ? "独立复核通过，转正挂载" : "复核未通过，予以驳回"),
      });
      onToast?.(
        approve
          ? `已批准知识卡片《${ball.title}》转正入库`
          : `已驳回候选知识卡片《${ball.title}》`,
        "ok"
      );
      await loadCandidates();
      await onReviewed?.();
    } catch (err) {
      onToast?.(
        err instanceof Error ? err.message : "候选知识卡片审批失败",
        "err"
      );
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section
      aria-label="记忆蒸馏候选知识卡片审批"
      className="p-3 rounded-lg bg-[#1e1f20] border border-[#2d2e30] space-y-2.5 text-xs"
    >
      <div className="flex items-center justify-between">
        <div>
          <h4 className="font-medium text-[#e3e3e3]">
            记忆蒸馏 · 候选业务知识卡片审批台
          </h4>
          <p className="text-[11px] text-[#9aa0a6]">
            对一线对话中自动提炼的业务规则与经验卡片进行独立复核，通过后正式挂载至对应岗位（发起人本人不可自审）
          </p>
        </div>
        <span className="px-2 py-0.5 rounded bg-[#131314] border border-[#2d2e30] text-[11px] text-[#a8c7fa]">
          待审卡片 {candidates.length}
        </span>
      </div>

      {loading ? (
        <p className="text-[#9aa0a6] py-2">正在加载候选知识卡片…</p>
      ) : candidates.length === 0 ? (
        <p className="text-[#9aa0a6] py-2">
          当前暂无待复核的记忆蒸馏候选知识卡片。
        </p>
      ) : (
        <div className="space-y-2">
          {candidates.map((ball) => {
            const isSelfProposer =
              Boolean(ball.proposer_id) && ball.proposer_id === reviewerId;
            return (
              <div
                key={ball.ball_id}
                className="p-2.5 rounded bg-[#131314] border border-[#2d2e30] space-y-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="font-medium text-[#e3e3e3]">{ball.title}</div>
                  <span className="px-1.5 py-0.2 rounded bg-[#282a2c] text-[10px] text-[#a8c7fa]">
                    {ball.ball_type === "REDLINE"
                      ? "风控底线"
                      : ball.ball_type === "AUTHORITY"
                        ? "审批规则"
                        : ball.ball_type === "SKILL"
                          ? "计算规则"
                          : "业务资料"}
                  </span>
                </div>
                <div className="text-[11px] text-[#9aa0a6] whitespace-pre-wrap">
                  {ball.summary || ball.content}
                </div>
                {isSelfProposer ? (
                  <p className="text-[11px] text-[#fdd663]">
                    当前账号为该候选知识卡片提炼发起人，需由另一名管理账号独立复核。
                  </p>
                ) : (
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <input
                      value={commentMap[ball.ball_id] ?? ""}
                      onChange={(e) =>
                        setCommentMap({
                          ...commentMap,
                          [ball.ball_id]: e.target.value,
                        })
                      }
                      placeholder="填写独立复核意见（选填）..."
                      className="flex-1 min-w-[180px] bg-[#1e1f20] border border-[#3c4043] rounded px-2 py-1 text-[11px] text-[#e3e3e3]"
                    />
                    <button
                      type="button"
                      disabled={!reviewerId || busyId !== null}
                      onClick={() => void handleDecide(ball, true)}
                      className="px-3 py-1 rounded bg-[#81c995] hover:bg-[#97d6a8] text-[#062e1f] font-medium disabled:opacity-40"
                    >
                      {busyId === ball.ball_id ? "处理中…" : "批准转正"}
                    </button>
                    <button
                      type="button"
                      disabled={!reviewerId || busyId !== null}
                      onClick={() => void handleDecide(ball, false)}
                      className="px-3 py-1 rounded bg-[#282a2c] hover:bg-[#35373a] border border-[#3c4043] text-[#e3e3e3] disabled:opacity-40"
                    >
                      驳回
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
};
