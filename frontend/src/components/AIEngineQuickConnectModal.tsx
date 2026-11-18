import React, { useEffect, useState } from "react";
import {
  CheckCircle2,
  Cpu,
  KeyRound,
  Loader2,
  PlugZap,
  ShieldCheck,
  Sparkles,
  X,
  XCircle,
} from "lucide-react";
import { fetchLLMConfig, probeLLMConnection, updateLLMConfig } from "../api";
import { LLMPresetItem, LLMProbeResponse, LLMRuntimeConfigResponse } from "../types";

interface Props {
  open: boolean;
  onClose: () => void;
  onConfigUpdated: () => Promise<void>;
  onToast: (text: string, kind?: "ok" | "err") => void;
}

const DEFAULT_PRESETS: LLMPresetItem[] = [
  {
    provider: "local_deterministic",
    label: "零配置内置引擎（开箱即用）",
    mode: "DETERMINISTIC",
    base_url: "local://deterministic",
    model_l2_fast: "local-deterministic-l2",
    model_l3_reasoner: "local-deterministic-l3",
    requires_api_key: false,
    description: "无需任何外部密钥或联网即可完整运转业务门禁、脱敏、算子沙箱与审批流程。",
  },
  {
    provider: "deepseek",
    label: "DeepSeek 官方",
    mode: "LIVE",
    base_url: "https://api.deepseek.com/v1",
    model_l2_fast: "deepseek-chat",
    model_l3_reasoner: "deepseek-reasoner",
    requires_api_key: true,
    description: "高性价比中文推理与工具代码生成（DeepSeek-V3 / R1）。",
  },
  {
    provider: "openai",
    label: "OpenAI 兼容",
    mode: "LIVE",
    base_url: "https://api.openai.com/v1",
    model_l2_fast: "gpt-4o-mini",
    model_l3_reasoner: "gpt-4o",
    requires_api_key: true,
    description: "OpenAI 官方或兼容 Chat Completions 协议的企业级 HTTPS 网关。",
  },
  {
    provider: "dashscope",
    label: "阿里云百炼（通义千问）",
    mode: "LIVE",
    base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    model_l2_fast: "qwen-plus",
    model_l3_reasoner: "qwen-max",
    requires_api_key: true,
    description: "国内企业合规高速直连，适合中文合同清洗与多部门推理。",
  },
  {
    provider: "ollama",
    label: "本地 Ollama（免云端 Key）",
    mode: "LIVE",
    base_url: "http://127.0.0.1:11434/v1",
    model_l2_fast: "qwen2.5:7b",
    model_l3_reasoner: "qwen2.5:14b",
    requires_api_key: false,
    description: "私有化离线本地部署，业务数据绝对不出内网。",
  },
];

export const AIEngineQuickConnectModal: React.FC<Props> = ({
  open,
  onClose,
  onConfigUpdated,
  onToast,
}) => {
  const [presets, setPresets] = useState<LLMPresetItem[]>(DEFAULT_PRESETS);
  const [selectedProvider, setSelectedProvider] = useState<string>("local_deterministic");
  const [mode, setMode] = useState<"DETERMINISTIC" | "LIVE">("DETERMINISTIC");
  const [baseUrl, setBaseUrl] = useState<string>("https://api.deepseek.com/v1");
  const [modelL2, setModelL2] = useState<string>("deepseek-chat");
  const [modelL3, setModelL3] = useState<string>("deepseek-reasoner");
  const [apiKeyInput, setApiKeyInput] = useState<string>("");
  const [keepExistingKey, setKeepExistingKey] = useState<boolean>(true);
  const [runtimeSnapshot, setRuntimeSnapshot] = useState<LLMRuntimeConfigResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [probing, setProbing] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [probeResult, setProbeResult] = useState<LLMProbeResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setErrorMsg(null);
    setProbeResult(null);
    fetchLLMConfig()
      .then((cfg) => {
        if (cancelled) return;
        setRuntimeSnapshot(cfg);
        if (Array.isArray(cfg.presets) && cfg.presets.length > 0) {
          setPresets(cfg.presets);
        }
        const live = cfg.mode === "LIVE" || cfg.live_enabled;
        setMode(live ? "LIVE" : "DETERMINISTIC");
        setSelectedProvider(cfg.provider_hint || (live ? "deepseek" : "local_deterministic"));
        setBaseUrl(cfg.base_url || "https://api.deepseek.com/v1");
        setModelL2(cfg.model_l2_fast || "deepseek-chat");
        setModelL3(cfg.model_l3_reasoner || "deepseek-reasoner");
        setApiKeyInput("");
        setKeepExistingKey(Boolean(cfg.has_api_key));
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setErrorMsg(err instanceof Error ? err.message : "无法读取 AI 引擎配置");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  if (!open) return null;

  const activePreset = presets.find((p) => p.provider === selectedProvider);
  const isDeterministic = mode === "DETERMINISTIC" || selectedProvider === "local_deterministic";
  const isOllama = selectedProvider === "ollama";

  const applyPreset = (preset: LLMPresetItem) => {
    setSelectedProvider(preset.provider);
    setProbeResult(null);
    setErrorMsg(null);
    if (preset.mode === "DETERMINISTIC") {
      setMode("DETERMINISTIC");
      return;
    }
    setMode("LIVE");
    setBaseUrl(preset.base_url);
    setModelL2(preset.model_l2_fast);
    setModelL3(preset.model_l3_reasoner);
    if (preset.provider === "ollama") {
      setApiKeyInput("");
      setKeepExistingKey(false);
    } else {
      setKeepExistingKey(
        Boolean(runtimeSnapshot?.has_api_key && runtimeSnapshot?.provider_hint === preset.provider)
      );
    }
  };

  const handleProbe = async () => {
    if (probing || saving) return;
    setProbing(true);
    setProbeResult(null);
    setErrorMsg(null);
    try {
      const res = await probeLLMConnection({
        mode: isDeterministic ? "DETERMINISTIC" : "LIVE",
        provider: selectedProvider,
        api_key: apiKeyInput.trim() || undefined,
        keep_existing_key: !isOllama && keepExistingKey,
        base_url: isDeterministic ? undefined : baseUrl.trim(),
        model_l2_fast: isDeterministic ? undefined : modelL2.trim(),
      });
      setProbeResult(res);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "连接测试失败");
    } finally {
      setProbing(false);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving || probing) return;
    setSaving(true);
    setErrorMsg(null);
    try {
      const updated = await updateLLMConfig({
        mode: isDeterministic ? "DETERMINISTIC" : "LIVE",
        provider: selectedProvider,
        api_key: apiKeyInput.trim() || undefined,
        keep_existing_key: !isOllama && keepExistingKey,
        base_url: isDeterministic ? undefined : baseUrl.trim(),
        model_l2_fast: isDeterministic ? undefined : modelL2.trim(),
        model_l3_reasoner: isDeterministic ? undefined : modelL3.trim(),
      });
      setRuntimeSnapshot(updated);
      setApiKeyInput("");
      await onConfigUpdated();
      onToast(
        updated.live_enabled
          ? `已切换至实时大模型（${updated.model_l2_fast}）`
          : "已切换至零配置内置引擎（无需 API Key）",
        "ok"
      );
      onClose();
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "保存 AI 引擎配置失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4">
      <div className="w-full max-w-2xl bg-[#1e1f20] border border-[#3c4043] rounded-xl shadow-2xl overflow-hidden text-xs">
        <div className="px-4 py-3 border-b border-[#2d2e30] flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Cpu className="w-4 h-4 text-[#a8c7fa]" />
            <span className="font-medium text-sm text-[#e3e3e3]">
              AI 引擎即插即用 · 零重启热切换
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:bg-[#282a2c] text-[#9aa0a6]"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSave} className="p-4 space-y-4 max-h-[82vh] overflow-y-auto">
          <div className="p-2.5 rounded-lg bg-[#131314] border border-[#2d2e30] flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span
                className={`w-2 h-2 rounded-full ${
                  runtimeSnapshot?.live_enabled ? "bg-[#81c995]" : "bg-[#a8c7fa]"
                }`}
              />
              <span className="text-[#e3e3e3] font-medium">
                {loading
                  ? "正在读取运行态…"
                  : runtimeSnapshot?.live_enabled
                    ? `当前运行：实时大模型 (${runtimeSnapshot.model_l2_fast})`
                    : "当前运行：零配置内置引擎（开箱即用）"}
              </span>
            </div>
            {runtimeSnapshot?.masked_api_key && (
              <span className="font-mono text-[11px] text-[#9aa0a6]">
                已加载密钥: {runtimeSnapshot.masked_api_key}
              </span>
            )}
          </div>

          <div className="space-y-1.5">
            <div className="text-[11px] text-[#9aa0a6]">一键选择接入方案：</div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {presets.map((preset) => {
                const selected = selectedProvider === preset.provider;
                return (
                  <button
                    key={preset.provider}
                    type="button"
                    onClick={() => applyPreset(preset)}
                    className={`text-left p-2.5 rounded-lg border transition space-y-1 ${
                      selected
                        ? "bg-[#a8c7fa]/15 border-[#a8c7fa] text-[#e3e3e3]"
                        : "bg-[#131314] hover:bg-[#282a2c] border-[#2d2e30] text-[#e3e3e3]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="font-medium flex items-center gap-1.5">
                        <Sparkles className="w-3.5 h-3.5 text-[#a8c7fa] shrink-0" />
                        <span>{preset.label}</span>
                      </span>
                      <span className="text-[10px] px-1.5 py-0.2 rounded bg-[#282a2c] text-[#9aa0a6] shrink-0">
                        {preset.requires_api_key ? "需密钥" : "免密钥"}
                      </span>
                    </div>
                    <div className="text-[10px] text-[#9aa0a6] leading-snug">
                      {preset.description}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {isDeterministic ? (
            <div className="p-3 rounded-lg bg-[#81c995]/10 border border-[#81c995]/30 text-[#81c995] flex items-start gap-2">
              <ShieldCheck className="w-4 h-4 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <div className="font-medium">零配置内置引擎已就绪</div>
                <div className="text-[11px] text-[#e3e3e3]/90">
                  无需任何 API Key 或外部联网，即可直接体验企业冷启动、L1 隐私脱敏、算子净室沙箱锻造与审批流。后续随时填入密钥即可无缝升级云端大模型。
                </div>
              </div>
            </div>
          ) : (
            <div className="space-y-3 p-3 rounded-lg bg-[#131314] border border-[#2d2e30]">
              <div className="space-y-1">
                <label className="text-[11px] text-[#9aa0a6] block">
                  API 网关地址（Cloud 仅允许 HTTPS；Ollama 允许本机 11434 端口）
                </label>
                <input
                  required
                  value={baseUrl}
                  onChange={(e) => setBaseUrl(e.target.value)}
                  placeholder="https://api.deepseek.com/v1"
                  className="w-full bg-[#1e1f20] border border-[#3c4043] focus:border-[#a8c7fa] outline-none rounded-md px-3 py-1.5 font-mono text-xs text-[#e3e3e3]"
                />
              </div>

              {!isOllama && (
                <div className="space-y-1">
                  <label className="text-[11px] text-[#9aa0a6] flex items-center justify-between">
                    <span>API Key（仅驻留运行内存，绝不写入数据库或 .env）</span>
                    {runtimeSnapshot?.has_api_key && keepExistingKey && (
                      <span className="text-[#81c995]">留空将沿用当前密钥</span>
                    )}
                  </label>
                  <div className="relative">
                    <input
                      type="password"
                      value={apiKeyInput}
                      onChange={(e) => setApiKeyInput(e.target.value)}
                      placeholder={
                        runtimeSnapshot?.has_api_key && keepExistingKey
                          ? `已配置 (${runtimeSnapshot.masked_api_key})，输入新密钥以替换`
                          : "sk-..."
                      }
                      className="w-full bg-[#1e1f20] border border-[#3c4043] focus:border-[#a8c7fa] outline-none rounded-md pl-3 pr-8 py-1.5 font-mono text-xs text-[#e3e3e3]"
                    />
                    <KeyRound className="w-3.5 h-3.5 text-[#9aa0a6] absolute right-2.5 top-2" />
                  </div>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div className="space-y-1">
                  <label className="text-[11px] text-[#9aa0a6] block">
                    L2 快速路由模型
                  </label>
                  <input
                    required
                    value={modelL2}
                    onChange={(e) => setModelL2(e.target.value)}
                    placeholder={activePreset?.model_l2_fast ?? "deepseek-chat"}
                    className="w-full bg-[#1e1f20] border border-[#3c4043] focus:border-[#a8c7fa] outline-none rounded-md px-3 py-1.5 font-mono text-xs text-[#e3e3e3]"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-[#9aa0a6] block">
                    L3 深度推理模型
                  </label>
                  <input
                    required
                    value={modelL3}
                    onChange={(e) => setModelL3(e.target.value)}
                    placeholder={activePreset?.model_l3_reasoner ?? "deepseek-reasoner"}
                    className="w-full bg-[#1e1f20] border border-[#3c4043] focus:border-[#a8c7fa] outline-none rounded-md px-3 py-1.5 font-mono text-xs text-[#e3e3e3]"
                  />
                </div>
              </div>
            </div>
          )}

          {probeResult && (
            <div
              className={`p-2.5 rounded-lg border flex items-start gap-2 ${
                probeResult.ok
                  ? "bg-[#81c995]/10 border-[#81c995]/40 text-[#81c995]"
                  : "bg-[#f28b82]/10 border-[#f28b82]/40 text-[#f28b82]"
              }`}
            >
              {probeResult.ok ? (
                <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
              ) : (
                <XCircle className="w-4 h-4 shrink-0 mt-0.5" />
              )}
              <div>
                <div className="font-medium">{probeResult.message}</div>
                <div className="text-[10px] opacity-80">
                  模型: {probeResult.model} · 耗时: {probeResult.latency_ms} ms
                </div>
              </div>
            </div>
          )}

          {errorMsg && (
            <div className="p-2.5 rounded-lg bg-[#f28b82]/10 border border-[#f28b82]/40 text-[#f28b82]">
              {errorMsg}
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[#2d2e30]">
            <button
              type="button"
              onClick={() => void handleProbe()}
              disabled={probing || saving}
              className="px-3.5 py-1.5 rounded-md bg-[#282a2c] hover:bg-[#35373a] border border-[#3c4043] text-[#e3e3e3] flex items-center gap-1.5 disabled:opacity-40"
            >
              {probing ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <PlugZap className="w-3.5 h-3.5 text-[#a8c7fa]" />
              )}
              <span>{probing ? "正在测试连通性…" : "测试连接"}</span>
            </button>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onClose}
                className="px-3 py-1.5 rounded-md bg-[#282a2c] text-[#9aa0a6] hover:text-[#e3e3e3]"
              >
                关闭
              </button>
              <button
                type="submit"
                disabled={saving || probing}
                className="px-4 py-1.5 rounded-md bg-[#a8c7fa] hover:bg-[#b8d2fc] text-[#062e6f] font-medium flex items-center gap-1.5 disabled:opacity-40"
              >
                {saving && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                <span>保存并立即生效</span>
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
};
