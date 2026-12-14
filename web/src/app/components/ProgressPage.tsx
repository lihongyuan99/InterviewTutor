import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link, useOutletContext, useParams } from "react-router";
import { ArrowRight, Brain, ChevronRight, ClipboardList, Loader2, RotateCcw } from "lucide-react";
import { apiSend } from "../../lib/api";
import { isLocalDemoGoal } from "../../lib/local-demo-goal";
import { goalKeys, useGoal, useGoalProgress, useGoalReports, useGoalPlan, type GoalProgress, type InterviewReport } from "../../lib/goals";
import { GoalMetrics, GoalRadar } from "./Dashboard";
import { ReportQuestionDetails } from "./GoalTrainingPage";
import type { WorkspaceOutletContext } from "./RootLayout";
import "./goal-details.css";

interface WrongQuestion {
  question_id: string;
  question: string;
  dimension_label: string;
  best_level: number;
  last_level?: number | null;
  mastery: number;
  attempts: number;
  missing_points: string[];
}

function Dimensions({ data, goalId }: { data: GoalProgress; goalId: string }) {
  const [showAll, setShowAll] = useState(false);
  const hasWeak = data.weak_dimensions.length > 0;
  const weak = hasWeak && !showAll;
  const dimensions = weak ? data.weak_dimensions : data.dimension_stats;
  const rows = weak ? dimensions.slice(0, 5) : dimensions;
  return (
    <section className="goal-detail-card h-full">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2>{weak ? "优先补强" : "能力维度"}</h2>
        {hasWeak && <button type="button" onClick={() => setShowAll(!showAll)} className="flex cursor-pointer items-center gap-1 text-[13px] text-[var(--detail-accent)]">
          {weak ? "全部维度" : "优先补强"} <ChevronRight size={14} />
        </button>}
      </div>
      <p className="mt-2 text-[13px] leading-5 text-[var(--detail-muted)]">
        {weak ? "这些维度有近期作答缺口，或有尚未复练的旧错题。" : "样本少表示待复测，不等于薄弱。"}
      </p>
      <div className="mt-4 grid gap-2">
        {rows.map((item) => (
          <Link key={item.dimension} to={`/goals/${goalId}/practice`} state={{ dimension: item.dimension }}
            className="group -mx-2 rounded-lg px-2 py-2.5 transition hover:bg-[var(--detail-soft)]">
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-semibold group-hover:text-[var(--detail-accent)]">{item.dimension_label}</span>
              <span className="flex shrink-0 items-center gap-1.5 text-xs text-[var(--detail-muted)]">
                {item.count} 题 · 历史最佳均值 L{item.avg_level}
                {item.avg_latest_level != null && <b> · 近期 L{item.avg_latest_level}</b>}
                <b className="ml-1 text-[13px] text-[var(--detail-accent)]">
                  {item.evidence === "limited" ? "待复测" : item.evidence === "gap" ? "待补强" : "已复测"}
                </b>
                <ChevronRight size={14} />
              </span>
            </div>
            <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-[var(--detail-soft)]">
              <div className="h-full rounded-full bg-[#3168f6] dark:bg-blue-400" style={{ width: `${item.avg_mastery * 100}%` }} />
            </div>
          </Link>
        ))}
      </div>
    </section>
  );
}

function Reports({ reports, goalId }: { reports: InterviewReport[]; goalId: string }) {
  return (
    <section className="goal-detail-card">
      <h2>诊断与模拟历史 <span className="ml-1 text-sm text-[var(--detail-muted)]">{reports.length}</span></h2>
      <div className="mt-4 divide-y divide-[var(--detail-line)]">
        {reports.map((report) => (
          <details key={report.report_id} className="group py-4 first:pt-0 last:pb-0">
            <summary className="flex cursor-pointer list-none items-center gap-3">
              <span className={`rounded-lg px-2.5 py-1.5 text-xs font-medium ${report.mode === "mock" ? "bg-violet-50 text-violet-700 dark:bg-violet-950/40 dark:text-violet-300" : "bg-[var(--detail-soft)] text-[var(--detail-accent)]"}`}>{report.mode === "mock" ? "模拟" : "诊断"}</span>
              <div className="min-w-0 flex-1">
                <div className="text-sm font-semibold">总体 L{report.overall_level} · {report.answered_count}/{report.question_count} 题</div>
                <div className="mt-1 text-xs text-[var(--detail-muted)]">{new Date(report.created_at).toLocaleString("zh-CN")}{report.completed ? "" : " · 未完成"}</div>
              </div>
              <ChevronRight className="size-4 text-[var(--detail-muted)] transition-transform group-open:rotate-90" />
            </summary>
            <div className="mt-4 grid gap-4 rounded-xl bg-[var(--detail-soft)] p-4 text-sm @xl:grid-cols-2">
              {[
                ["优势", report.strengths],
                ["缺失点", report.missing_points],
                ["学习建议", report.study_recommendations],
                ["计划调整", report.plan_adjustment_points],
              ].map(([label, points]: [string, string[]]) => (
                <div key={label}>
                  <h3 className="text-sm font-semibold">{label}</h3>
                  <p className="mt-1 text-[13px] leading-6 text-[var(--detail-muted)]">{points?.join("、") || "暂无"}</p>
                </div>
              ))}
            </div>
            <ReportQuestionDetails items={report.question_results} goalId={goalId} />
          </details>
        ))}
      </div>
    </section>
  );
}

export function ProgressPage() {
  const { goalId = "" } = useParams<{ goalId: string }>();
  const queryClient = useQueryClient();
  const { setIsPanelOpen } = useOutletContext<WorkspaceOutletContext>();
  const { data: goal } = useGoal(goalId);
  const { data, isLoading, error } = useGoalProgress(goalId);
  const { data: reports = [] } = useGoalReports(goalId);
  const [proposing, setProposing] = useState(false);
  const { data: plan } = useGoalPlan(goalId);
  const [proposalError, setProposalError] = useState("");

  const proposePlan = async () => {
    setProposing(true);
    setProposalError("");
    try {
      await apiSend("/agent/task-plan/propose", "POST", { task_id: goalId, source: "progress" });
      await queryClient.invalidateQueries({ queryKey: goalKeys.plan(goalId) });
      setIsPanelOpen(true);
    } catch (caught) {
      setProposalError(caught instanceof Error ? caught.message : "生成建议失败");
    } finally {
      setProposing(false);
    }
  };

  if (isLoading) {
    return <div className="goal-detail-screen flex items-center justify-center text-sm"><Loader2 className="mr-2 size-4 animate-spin" />正在加载学习报告…</div>;
  }
  if (error || !data) {
    return <div className="goal-detail-screen flex items-center justify-center px-5 text-sm text-red-500" role="alert">{error instanceof Error ? error.message : "进度加载失败"}</div>;
  }

  const wrong = data.wrong_questions as WrongQuestion[];
  return (
    <div className="goal-detail-screen">
      <div className="goal-detail-wrap @container">
        <header className="goal-detail-intro">
          <div>
            <h1>学习报告</h1>
            <p>{goal?.title || "当前目标"} · 已覆盖 {data.dimension_stats.length} 个知识维度</p>
          </div>
          <Link to={`/goals/${goalId}/review`} className="goal-secondary"><RotateCcw size={16} />待复习 · {data.review_due_count ?? data.review_queue.length} 题</Link>
        </header>
        <GoalMetrics goalId={goalId} />
        <div className="grid items-start gap-[var(--detail-gap)] @3xl:grid-cols-[1.46fr_1fr]">
          {data.dimension_stats.length === 0 ? (
            <section className="goal-detail-card flex h-full flex-col items-center justify-center gap-4 text-center">
              <span className="flex size-12 items-center justify-center rounded-xl bg-[var(--detail-soft)] text-[var(--detail-accent)]"><Brain size={24} /></span>
              <h2>先了解自己的优势与短板</h2>
              <p className="max-w-xs text-sm leading-6 text-[var(--detail-muted)]">
                完成三道诊断题，在这里查看各维度的掌握度和优先练习的知识点。
              </p>
              <Link to={`/goals/${goalId}/diagnostic`} className="goal-cta">开始能力诊断<ArrowRight size={16} /></Link>
            </section>
          ) : <Dimensions data={data} goalId={goalId} />}
          <GoalRadar progress={data} />
        </div>

        {wrong.length > 0 && <section className="goal-detail-card">
          <h2>错题与缺失点</h2>
          <div className="mt-4 divide-y divide-[var(--detail-line)]">
            {wrong.slice(0, 8).map((item) => (
              <div key={item.question_id} className="flex flex-wrap items-center justify-between gap-3 py-4 first:pt-0 last:pb-0">
                <div className="min-w-0 flex-1 basis-56">
                  <p className="text-sm font-semibold leading-6">{item.question}</p>
                  <p className="mt-1.5 text-xs text-[var(--detail-muted)]">{item.dimension_label} · {item.last_level != null ? "最近 L" + item.last_level : "近期等级未知"} · 最佳 L{item.best_level} · 练习 {item.attempts} 次</p>
                  {item.missing_points.length > 0 && <p className="mt-2 text-[13px] leading-5 text-[var(--detail-muted)]"><b>缺失点</b>　{item.missing_points.join("、")}</p>}
                </div>
                <Link className="goal-secondary" state={{ question: item.question }} to={`/goals/${goalId}/practice?question_id=${encodeURIComponent(item.question_id)}`}>再练一次</Link>
              </div>
            ))}
          </div>
        </section>}

        {reports.length > 0 && <Reports reports={reports} goalId={goalId} />}

        {data.total_attempted > 0 && !isLocalDemoGoal(goalId) && (
          <section className="goal-detail-card flex flex-wrap items-center gap-4">
            <span className="flex size-10 items-center justify-center rounded-xl bg-[var(--detail-soft)] text-[var(--detail-accent)]"><ClipboardList size={20} /></span>
            <div className="flex-1 basis-56">
              <h2>调整学习计划</h2>
              <p className="mt-1 text-sm leading-6 text-[var(--detail-muted)]">根据最近的训练表现生成草案，确认后才会更新计划。</p>
              {proposalError && <p className="mt-1 text-xs text-red-500" role="alert">{proposalError}</p>}
            </div>
            <button disabled={proposing} onClick={() => plan?.draft_plan ? setIsPanelOpen(true) : void proposePlan()} className="goal-cta">
              {proposing && <Loader2 className="size-4 animate-spin" />}
              {plan?.draft_plan ? "查看草案" : proposing ? "生成中…" : "生成调整建议"}
            </button>
          </section>
        )}
      </div>
    </div>
  );
}
