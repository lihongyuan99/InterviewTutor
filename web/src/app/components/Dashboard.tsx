import { Link, useOutletContext, useParams } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  Brain,
  Building2,
  CalendarDays,
  Check,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  Circle,
  FileText,
  History,
  ListChecks,
  MessagesSquare,
  Sparkles,
  Target,
  Video,
} from "lucide-react";
import { MetricCards, SkillRadar } from "../../shared/Charts";
import { apiSend } from "../../lib/api";
import { isLocalDemoGoal } from "../../lib/local-demo-goal";
import {
  goalKeys,
  useGoal,
  useGoalPlan,
  useGoalProgress,
  useGoalReports,
  useGoalTimeline,
  type GoalProgress,
  type GoalPlan,
} from "../../lib/goals";
import { normalizePlanSteps } from "../../lib/plan";
import { notifyError } from "../../lib/toast";
import { nextTrainingAction, useUnfinishedTraining } from "../../lib/nextTraining";
import type { WorkspaceOutletContext } from "./RootLayout";

function localDate(offset = 0) {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, "0"), String(d.getDate()).padStart(2, "0")].join(
    "-",
  );
}

function MiniBars({ values, title, max }: { values: number[]; title: string; max?: number }) {
  const step = 100 / values.length;
  const ceiling = max ?? Math.max(1, ...values);
  return (
    <svg className="spark" viewBox="0 0 100 45" role="img" aria-label={title}>
      <title>{title}</title>
      {values.map((value, i) => {
        const height = Math.max(4, (38 * value) / ceiling);
        return (
          <g key={i} transform={`translate(${step * (i + 0.2)},3)`} fill="currentColor">
            <rect width={step * 0.6} height="38" rx="4" opacity=".1" />
            <rect y={38 - height} width={step * 0.6} height={height} rx="4" opacity={value ? 0.88 : 0.33} />
          </g>
        );
      })}
    </svg>
  );
}

export function GoalMetrics({ goalId }: { goalId: string }) {
  const { data: progress } = useGoalProgress(goalId);
  const { data: reports = [] } = useGoalReports(goalId);
  const { data: timeline = [] } = useGoalTimeline(goalId);
  const days = new Set([
    ...(progress?.study_days ?? []),
    ...timeline.filter((t) => t.message_count > 0).map((t) => t.date),
    ...reports.map((r) => r.created_at.slice(0, 10)),
  ]);
  let streak = 0;
  const offset = days.has(localDate()) ? 0 : -1;
  while (days.has(localDate(offset - streak))) streak++;
  const week = Array.from({ length: 7 }, (_, i) => localDate(i - 6));
  const mocks = reports.filter((r) => r.mode === "mock" && r.completed);
  const skills = groupedSkills(progress);
  const charts = [
    { values: week.map((d) => progress?.daily_questions?.[d] ?? 0), title: "近 7 天每日练习题数" },
    {
      values: week.map((d) => mocks.filter((r) => r.created_at.startsWith(d)).length),
      title: "近 7 天每日完成的模拟面试",
    },
    {
      values: skills.map((s) => s.value),
      title: skills.map((s) => s.label + " " + s.value + "%").join("，"),
      max: 100,
    },
    { values: week.map((d) => Number(days.has(d))), title: "近 7 天学习记录" },
  ];
  return (
    <MetricCards
      renderChart={(i) => <MiniBars {...charts[i]} />}
      values={{
        total: progress?.total_attempted ?? 0,
        mocks: mocks.length,
        mastery: progress?.evidence_count === 0 ? null : Math.round((progress?.average_mastery ?? 0) * 100),
        streak,
      }}
    />
  );
}

const skillGroups = [
  ["Agent 架构", ["architecture", "agent-concepts", "multi-agent"]],
  ["RAG 检索", ["rag"]],
  ["模型评测", ["evaluation", "training", "ai-code-testing"]],
  ["工程实践", ["engineering-pitfalls", "business-ai", "agent-infra", "ai-infra", "project-deep-dive"]],
  ["工具调用", ["tool-management", "fault-tolerance"]],
  ["上下文管理", ["memory-context", "prompt-engineering"]],
] as const;

function groupedSkills(progress?: GoalProgress) {
  return skillGroups.map(([label, keys]) => {
    const stats = (progress?.dimension_stats ?? []).filter((item) => keys.some((key) => key === item.dimension));
    const n = stats.reduce((total, s) => total + s.count, 0);
    const value = n ? Math.round((100 * stats.reduce((total, s) => total + s.count * s.avg_mastery, 0)) / n) : 0;
    return { label, value };
  });
}

export function GoalRadar({ progress, report }: { progress?: GoalProgress; report?: string }) {
  return <SkillRadar skills={groupedSkills(progress)} report={report} />;
}

function GoalBanner({ goalId }: { goalId: string }) {
  const { data: goal } = useGoal(goalId);
  const { manageGoals } = useOutletContext<WorkspaceOutletContext>();
  const { data: progress, isPending } = useGoalProgress(goalId);
  const { data: unfinished, isFetching } = useUnfinishedTraining(goalId);
  const next = nextTrainingAction(goalId, progress, unfinished);
  const days = goal?.interview_date ? (Date.parse(goal.interview_date) - Date.parse(localDate())) / 86400000 : NaN;
  return (
    <section className="hero">
      <button className="goal-label" onClick={manageGoals}>
        <Target size={17} />
        当前面试目标
        <ChevronDown size={15} />
      </button>
      <h1>{goal?.target_role || goal?.title || "面试工作台"}</h1>
      <div className="goal-details">
        <span>
          <Building2 />
          {goal?.target_companies?.join("、") || "不限公司"}
        </span>
        <i />
        <span>
          <CalendarDays />
          {!Number.isFinite(days) ? (
            "未设置面试日期"
          ) : days > 0 ? (
            <>
              距面试还有 <b>{days}</b> 天
            </>
          ) : days === 0 ? (
            "今天面试"
          ) : (
            "面试日期已过"
          )}
        </span>
      </div>
      <p className="next-action-reason"><strong>今日下一步：</strong>{isPending || isFetching ? "检查上次训练…" : next.reason}</p>
      <div className="hero-actions">
        {!isPending && !isFetching && <Link className="primary" to={next.href} state={next.state}>
          <Video />
          {next.label}
        </Link>}
        <Link className="secondary" to={`/goals/${goalId}/tutor`}>
          <Sparkles />
          咨询 AI 导师
        </Link>
      </div>
    </section>
  );
}

function Recommendations({ goalId, showPlan = false }: { goalId: string; showPlan?: boolean }) {
  const { data: progress } = useGoalProgress(goalId);
  const { data: goal } = useGoal(goalId);
  const { data: plan } = useGoalPlan(goalId);
  const weak = progress?.weak_dimensions?.[0];
  const due = progress?.review_queue?.length ?? 0;
  const items = [
    ["diagnostic", "评估当前面试能力", "能力诊断 · 3 道题", "开始诊断", Brain, "blue"],
    [
      "practice",
      weak ? weak.dimension_label + " 专项练习" : "选择知识维度练习",
      "专项刷题 · 逐题反馈",
      "开始刷题",
      ListChecks,
      "purple",
    ],
    [
      "mock",
      (goal?.target_companies?.[0] || "岗位") + " · 技术面试",
      "模拟面试 · 综合评估",
      "开始面试",
      MessagesSquare,
      "green",
    ],
    due
      ? (["review", "回顾到期错题", "错题复习 · " + due + " 道题", "开始复习", History, "orange"] as const)
      : (["bank", "探索面试高频知识点", "知识题库 · 可让导师讲解原题", "打开题库", BookOpen, "orange"] as const),
  ] as const;
  return (
    <section className="card task-list">
      <div className="section-title">
        <h2>今日建议</h2>
        {showPlan && (
          <Link className="more" to={`/goals/${goalId}/plan`}>
            {plan?.draft_plan ? "确认草案" : "制定计划"}
            <ChevronRight size={15} />
          </Link>
        )}
      </div>
      {items.map(([route, title, subtitle, action, Icon, color]) => (
        <Link
          className="task"
          key={route}
          to={
            `/goals/${goalId}/${route}` +
            (route === "practice" && weak ? "?dimension=" + encodeURIComponent(weak.dimension) : "")
          }
        >
          <span className={"tile " + color}>
            <Icon size={21} />
          </span>
          <span className="task-copy">
            <strong>{title}</strong>
            <span>{subtitle}</span>
          </span>
          <span className="secondary">{action}</span>
        </Link>
      ))}
    </section>
  );
}

export function PlanSteps({
  goalId,
  plan,
  compact = false,
}: {
  goalId: string;
  plan: GoalPlan;
  compact?: boolean;
}) {
  const steps = normalizePlanSteps(plan);
  const checklist = plan.planChecklist ?? {};
  const done = steps.filter((_, i) => checklist[i]).length;
  const current = steps.findIndex((_, i) => !checklist[i]);
  const from = compact ? Math.max(0, Math.min(current < 0 ? steps.length : current - 1, steps.length - 4)) : 0;
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (index: number) =>
      apiSend("/notes/task/plan-checklist", "PUT", {
        task_id: goalId,
        checklist: { ...checklist, [index]: !checklist[index] },
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: goalKeys.plan(goalId) }),
    onError: (e) => notifyError(e.message),
  });
  return (
    <section className="card task-list">
      <div className="section-title">
        <h2>{compact ? "近期计划" : "计划步骤"}</h2>
        <span className="task-count">
          {done} / {steps.length}
        </span>
        {compact && (
          <Link className="more" to={`/goals/${goalId}/plan`}>
            {plan.draft_plan ? "待确认草案" : "全部计划"}
            <ChevronRight size={15} />
          </Link>
        )}
      </div>
      {steps.slice(from, compact ? from + 4 : undefined).map((step, i) => {
        const index = from + i;
        const Icon = checklist[index] ? CircleCheck : Circle;
        return (
          <div key={index} className="task">
            <button
              className={"tile " + (checklist[index] ? "green" : ["blue", "purple", "green", "orange"][i % 4])}
              disabled={save.isPending}
              onClick={() => save.mutate(index)}
              title={checklist[index] ? "标为未完成" : "标为已完成"}
              aria-label={`第 ${index + 1} 步，${checklist[index] ? "标为未完成" : "标为已完成"}`}
            >
              <Icon size={20} />
            </button>
            <div className="task-copy">
              <strong className={compact ? "line-clamp-2" : ""} title={step}>
                {step}
              </strong>
              <span>
                第 {index + 1} 步 · {checklist[index] ? "已完成" : index === current ? "当前任务" : "待学习"}
              </span>
            </div>
            <Link
              to={`/goals/${goalId}/tutor`}
              state={{ prompt: "请带我学习计划中的这个主题：" + step }}
              className={index === current ? "primary" : "secondary"}
            >
              {checklist[index] ? "回顾要点" : "开始学习"}
            </Link>
          </div>
        );
      })}
    </section>
  );
}

export function Dashboard() {
  const { goalId = "" } = useParams();
  const { data: goal, isError, isPending, refetch } = useGoal(goalId);
  const { data: progress } = useGoalProgress(goalId);
  const { data: plan } = useGoalPlan(goalId);
  if (isPending) return <div className="workspace-message">正在加载工作台…</div>;
  if (isError || !goal)
    return (
      <div className="workspace-message">
        读取面试目标失败
        <button className="secondary" onClick={() => refetch()}>
          重试
        </button>
        <Link to="/">返回首页</Link>
      </div>
    );
  return (
    <div className="h-full overflow-y-auto">
      <div className="dashboard workbench-content">
        <GoalBanner goalId={goalId} />
        {isLocalDemoGoal(goalId) && (
          <aside className="card flex flex-wrap items-center justify-between gap-3" aria-label="本地演示">
            <div>
              <p className="font-semibold">本地演示 · 虚构数据</p>
              <p className="text-sm opacity-75">这里的训练、评分和学习计划是样例。查看报告和错题无需调用模型。</p>
            </div>
            <Link className="secondary" to={`/goals/${goalId}/progress`}>查看示例报告 <ChevronRight size={16} /></Link>
          </aside>
        )}
        <GoalMetrics goalId={goalId} />
        <div className="split">
          {plan && normalizePlanSteps(plan).length ? (
            <PlanSteps goalId={goalId} plan={plan} compact />
          ) : (
            <Recommendations goalId={goalId} showPlan />
          )}
          <GoalRadar progress={progress} report={`/goals/${goalId}/progress`} />
        </div>
      </div>
    </div>
  );
}

export function PlanPage() {
  const { goalId = "" } = useParams();
  const { data: plan, isError, isPending, refetch } = useGoalPlan(goalId);
  const { data: goal } = useGoal(goalId);
  const steps = normalizePlanSteps(plan);
  const client = useQueryClient();
  const mutation = useMutation({
    mutationFn: (action: "propose" | "confirm" | "proposal/reject") =>
      apiSend("/agent/task-plan/" + action, "POST", {
        task_id: goalId,
        ...(action === "propose"
          ? { source: steps.length ? "progress" : "goal_setup" }
          : action === "confirm"
          ? { plan: plan?.draft_plan }
          : {}),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: goalKeys.plan(goalId) }),
    onError: (e) => notifyError(e.message),
  });
  return (
    <div className="h-full overflow-y-auto">
      <div className="dashboard workbench-content">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1>学习计划</h1>
          <div className="flex flex-wrap gap-2">
            <Link to={`/goals/${goalId}/notes`} className="secondary">
              <FileText />
              学习笔记
            </Link>
            {!isLocalDemoGoal(goalId) && !plan?.draft_plan && (
              <button
                className="primary"
                disabled={mutation.isPending || isPending || isError}
                onClick={() => mutation.mutate("propose")}
              >
                <Sparkles />
                {mutation.isPending ? "正在生成…" : steps.length ? "根据进度调整" : "生成学习计划"}
              </button>
            )}
          </div>
        </div>
        {isError && (
          <button className="secondary" onClick={() => refetch()}>
            计划加载失败，点击重试
          </button>
        )}
        {plan?.draft_plan && (
          <section className="card">
            <h2>待确认的学习计划</h2>
            <ol className="my-5 list-decimal space-y-3 pl-5">
              {normalizePlanSteps(plan.draft_plan).map((step, i) => (
                <li key={i}>{step}</li>
              ))}
            </ol>
            <div className="flex flex-wrap justify-end gap-2">
              <button
                className="secondary"
                disabled={mutation.isPending}
                onClick={() => mutation.mutate("proposal/reject")}
              >
                暂不采用
              </button>
              <button className="primary" disabled={mutation.isPending} onClick={() => mutation.mutate("confirm")}>
                <Check />
                确认更新
              </button>
            </div>
          </section>
        )}
        {isLocalDemoGoal(goalId) && <p className="text-sm text-[var(--muted)]">示例学习计划，可查看和勾选。建议在自己的目标里生成个性化计划。</p>}
        {steps.length && plan ? (
          <PlanSteps goalId={goalId} plan={plan} />
        ) : (
          !isPending &&
          !isError &&
          !plan?.draft_plan && (
            <>
              <p>根据「{goal?.title}」生成学习计划，确认后就可以逐项练习并标记完成。也可以先从以下建议开始。</p>
              <Recommendations goalId={goalId} />
            </>
          )
        )}
      </div>
    </div>
  );
}
