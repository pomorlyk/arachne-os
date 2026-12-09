import React from "react";
import { CheckCircle2, Cpu, ShieldAlert } from "lucide-react";
import {
  CustodyOverviewPayload,
  EmployeeProfile,
  UnifiedOverviewPayload,
} from "../../types";

interface ExecutiveThreeCardSummaryProps {
  overview: UnifiedOverviewPayload;
  custody?: CustodyOverviewPayload | null;
  viewMode: "simple" | "expert";
  onChangeViewMode: (mode: "simple" | "expert") => void;
  onSelectTab: (tab: "board" | "slots" | "arena" | "pulse" | "connectors") => void;
}

export const ExecutiveThreeCardSummary: React.FC<ExecutiveThreeCardSummaryProps> = ({
  overview,
  custody,
  viewMode,
  onChangeViewMode,
  onSelectTab,
}) => {
  const pendingBoardCount = (overview.board_resolutions ?? []).filter(
    (r) => r.status === "PENDING_BOSS"
  ).length;
  const pendingCardCount =
    (overview.pending_cards?.length ?? 0) +
    (overview.pending_approval_cards?.length ?? 0);
  const pendingCustodyCount = (custody?.pending_subordinate_requests ?? []).length;
  const pendingTotal =
    pendingBoardCount + pendingCardCount + pendingCustodyCount;

  const profiles: EmployeeProfile[] = overview.all_profiles ?? [];
  const totalSavedHours = profiles.reduce(
    (acc, p) => acc + (p.employee_view?.saved_hours ?? 0),
    overview.current_user?.employee_view?.saved_hours && profiles.length === 0
      ? overview.current_user.employee_view.saved_hours
      : 0
  );
  const activeSkillsCount = (overview.all_balls ?? []).filter(
    (b) => b.ball_type === "SKILL" && b.status === "ACTIVE"
  ).length;

  const boundaryProbes = profiles.reduce(
    (acc, p) => acc + (p.management_view?.boundary_probes ?? 0),
    0
  );
  const vaultIntact = overview.vault_health?.intact ?? true;

  return (
    <div className="px-3.5 py-2.5 border-b border-[#2d2e30] bg-[#18191b] space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[11px] font-medium text-[#9aa0a6]">
          经营决策三件事总览
        </span>
        <div className="inline-flex rounded-md bg-[#131314] border border-[#3c4043] p-0.5 text-[11px]">
          <button
            type="button"
            onClick={() => onChangeViewMode("simple")}
            className={`px-2 py-0.5 rounded transition ${
              viewMode === "simple"
                ? "bg-[#a8c7fa] text-[#062e6f] font-medium"
                : "text-[#9aa0a6] hover:text-[#e3e3e3]"
            }`}
          >
            简洁视图
          </button>
          <button
            type="button"
            onClick={() => onChangeViewMode("expert")}
            className={`px-2 py-0.5 rounded transition ${
              viewMode === "expert"
                ? "bg-[#a8c7fa] text-[#062e6f] font-medium"
                : "text-[#9aa0a6] hover:text-[#e3e3e3]"
            }`}
          >
            专家模式
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
        <button
          type="button"
          onClick={() => onSelectTab("board")}
          className="text-left p-2.5 rounded-lg bg-[#1e1f20] hover:bg-[#242628] border border-[#2d2e30] transition"
        >
          <div className="flex items-center justify-between text-[11px] text-[#9aa0a6]">
            <span>1. 今日待您拍板</span>
            <CheckCircle2 className="w-3.5 h-3.5 text-[#fdd663]" />
          </div>
          <div className="mt-1 text-base font-semibold text-[#e3e3e3] font-mono">
            {pendingTotal} 项待裁决
          </div>
          <div className="mt-0.5 text-[10px] text-[#9aa0a6]">
            高压线审批 {pendingCardCount} · 董事会决议 {pendingBoardCount} · 离职/借球 {pendingCustodyCount}
          </div>
        </button>

        <button
          type="button"
          onClick={() => onSelectTab("arena")}
          className="text-left p-2.5 rounded-lg bg-[#1e1f20] hover:bg-[#242628] border border-[#2d2e30] transition"
        >
          <div className="flex items-center justify-between text-[11px] text-[#9aa0a6]">
            <span>2. AI 提效账本</span>
            <Cpu className="w-3.5 h-3.5 text-[#81c995]" />
          </div>
          <div className="mt-1 text-base font-semibold text-[#81c995] font-mono">
            {totalSavedHours.toFixed(1)}h 累计省时
          </div>
          <div className="mt-0.5 text-[10px] text-[#9aa0a6]">
            已启用技能球 {activeSkillsCount} 颗 · 工具审批入账
          </div>
        </button>

        <button
          type="button"
          onClick={() => onSelectTab("pulse")}
          className="text-left p-2.5 rounded-lg bg-[#1e1f20] hover:bg-[#242628] border border-[#2d2e30] transition"
        >
          <div className="flex items-center justify-between text-[11px] text-[#9aa0a6]">
            <span>3. 风险拦截至账</span>
            <ShieldAlert className="w-3.5 h-3.5 text-[#f28b82]" />
          </div>
          <div className="mt-1 text-base font-semibold text-[#e3e3e3] font-mono">
            {boundaryProbes} 次拦截 · {vaultIntact ? "WORM 完整" : "需核验"}
          </div>
          <div className="mt-0.5 text-[10px] text-[#9aa0a6]">
            红线探针统计与防篡改账本实时校验
          </div>
        </button>
      </div>
    </div>
  );
};
