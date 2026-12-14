import { useState } from "react";
import { Link, useParams } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, Check, Eye, Pencil } from "lucide-react";
import { apiSend } from "../../lib/api";
import { goalKeys, useGoal, useGoalPlan, type GoalPlan } from "../../lib/goals";
import { normalizePlanSteps } from "../../lib/plan";
import { notifyError, notifySuccess } from "../../lib/toast";
import { PlanSteps } from "./Dashboard";
import { MarkdownPreview } from "./MarkdownPreview";

function NoteEditor({ goalId, content }: { goalId: string; content: string }) {
  const [draft, setDraft] = useState<string>();
  const [preview, setPreview] = useState(false);
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (text: string) => apiSend<GoalPlan>("/notes/task", "PUT", { task_id: goalId, content: text }),
    onSuccess: (saved, text) => {
      client.setQueryData(goalKeys.plan(goalId), saved);
      setDraft((current) => (current === text ? undefined : current));
      notifySuccess("笔记已保存");
    },
    onError: (error) => notifyError(error.message),
  });
  const value = draft ?? content;
  return (
    <section className="card">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h2>我的笔记</h2>
        <div className="flex gap-2">
          <button className="secondary" onClick={() => setPreview(!preview)}>
            {preview ? (
              <>
                <Pencil />
                编辑
              </>
            ) : (
              <>
                <Eye />
                预览
              </>
            )}
          </button>
          <button
            className="primary"
            disabled={save.isPending || value === content}
            onClick={() => save.mutate(value)}
          >
            <Check />
            {save.isPending ? "保存中…" : "保存笔记"}
          </button>
        </div>
      </div>
      {preview ? (
        <div className="min-h-64">
          <MarkdownPreview content={value || "还没有写笔记。"} />
        </div>
      ) : (
        <textarea
          aria-label="学习笔记"
          value={value}
          onChange={(e) => setDraft(e.target.value)}
          className="workspace-input min-h-64 resize-y leading-7"
          placeholder="记录今天学到的知识、面试思路和待解决的问题…"
        />
      )}
      <p className="mt-3 text-xs text-[var(--workbench-muted)]">
        支持 Markdown{value !== content && " · 有未保存的修改"}
      </p>
    </section>
  );
}

export function TaskNotePage() {
  const { goalId = "" } = useParams();
  const { data: goal } = useGoal(goalId);
  const { data: plan, isPending, refetch } = useGoalPlan(goalId);
  if (isPending) return <div className="workspace-message">正在加载笔记…</div>;
  if (!plan)
    return (
      <div className="workspace-message">
        无法读取笔记
        <button className="secondary" onClick={() => refetch()}>
          重试
        </button>
      </div>
    );

  const milestones = plan.milestones ?? [];
  const steps = normalizePlanSteps(plan);
  const completed = steps.filter((_, i) => plan.planChecklist?.[i]).length;
  const stats = [
    ["学习天数", (plan.totalDays ?? 0) + " 天"],
    ["累计时长", (plan.totalHours ?? 0) + " 小时"],
    ["完成进度", (steps.length ? Math.round((completed / steps.length) * 100) : plan.progress ?? 0) + "%"],
    ["里程碑", milestones.length],
  ];
  return (
    <div className="h-full overflow-y-auto">
      <div className="dashboard workbench-content">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1>{goal?.title || plan.taskTitle || "学习笔记"}</h1>
          <Link className="secondary" to={`/goals/${goalId}/plan`}>
            <CalendarDays />
            学习计划
          </Link>
        </div>
        <NoteEditor key={goalId} goalId={goalId} content={plan.content ?? plan.userNotes ?? ""} />
        <section className="card">
          <h2>任务概述</h2>
          {plan.overallSummary && <p className="mt-3 leading-7">{plan.overallSummary}</p>}
          <dl className="mt-5 grid grid-cols-2 gap-5 md:grid-cols-4">
            {stats.map(([label, value]) => (
              <div key={label}>
                <dt className="text-sm text-[var(--workbench-muted)]">{label}</dt>
                <dd className="mt-1 text-xl font-semibold">{value}</dd>
              </div>
            ))}
          </dl>
        </section>
        {!!plan.coreKnowledge?.length && (
          <section className="card">
            <h2>核心知识点</h2>
            <ul className="mt-3 list-disc space-y-2 pl-5">
              {plan.coreKnowledge.map((text, i) => (
                <li key={i}>{text}</li>
              ))}
            </ul>
          </section>
        )}
        {!!plan.masteryLevel?.length && (
          <section className="card">
            <h2>掌握程度</h2>
            {plan.masteryLevel.map((item, i) => (
              <div className="skill" key={i}>
                {item.topic}
                <span>
                  <i style={{ width: item.level + "%" }} />
                </span>
                <b>{item.level}%</b>
              </div>
            ))}
          </section>
        )}
        {!!milestones.length && (
          <section className="card">
            <h2>学习里程碑</h2>
            <ul className="mt-4 grid gap-3">
              {milestones.map((item, i) => (
                <li key={i}>
                  <time className="mr-3 text-[var(--workbench-muted)]">{item.date}</time>
                  {item.achievement}
                </li>
              ))}
            </ul>
          </section>
        )}
        {!!steps.length && <PlanSteps goalId={goalId} plan={plan} />}
      </div>
    </div>
  );
}
