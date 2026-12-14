import { useState } from "react";
import { useNavigate } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowRight, BriefcaseBusiness, Building2, CalendarDays, ChartNoAxesColumn, Loader2, Target } from "lucide-react";
import { upsertTask } from "../../lib/tasks-api";
import { goalKeys, rememberActiveGoal, type ExperienceLevel } from "../../lib/goals";

import flight from "../../../demo/assets/flight.webp";
import "./goal-details.css";

const levels = [
  { id: "beginner", title: "入门", description: "正在建立知识框架" },
  { id: "intermediate", title: "进阶", description: "已有项目实战经验" },
  { id: "advanced", title: "资深", description: "准备高阶系统设计" },
] as const;

function makeGoalId() {
  return `task_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
}

export function GoalCreatePage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [role, setRole] = useState("");
  const [companies, setCompanies] = useState("");
  const [interviewDate, setInterviewDate] = useState("");
  const [level, setLevel] = useState<ExperienceLevel | "">("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const createGoal = async () => {
    if (saving) return;
    const targetRole = role.trim();
    if (!targetRole) {
      setError("请先填写目标岗位");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const goal = await upsertTask({
        task_id: makeGoalId(),
        kind: "interview_goal",
        target_role: targetRole,
        target_companies: companies.split(/[，,、]/).map((item) => item.trim()).filter(Boolean),
        interview_date: interviewDate || null,
        experience_level: level || null,
        icon: "🎯",
        status: "active",
      });
      rememberActiveGoal(goal.id);
      await queryClient.invalidateQueries({ queryKey: goalKeys.tasks });
      queryClient.setQueryData(goalKeys.goal(goal.id), goal);
      navigate(`/goals/${goal.id}/workspace`, { replace: true, state: { newGoal: true } });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "创建面试目标失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="goal-detail-screen">
      <div className="goal-detail-wrap" style={{ maxWidth: 920 }}>
        <header className="goal-create-banner">
          <img src={flight} alt="" />
          <div className="flex items-center gap-2 text-sm font-semibold text-[#285fe5] dark:text-blue-300">
            <Target size={17} /> 新建面试目标
          </div>
          <h1>你的目标岗位是？</h1>
          <p className="text-sm text-[#4c5f7c] dark:text-blue-100">
            为这个岗位单独管理学习计划、刷题进度和面试报告。
          </p>
        </header>

        <form
          className="goal-detail-card @container"
          onSubmit={(event) => {
            event.preventDefault();
            void createGoal();
          }}
        >
          <div className="space-y-5 @2xl:p-2">
            <div>
              <label className="block">
                <span className="goal-field-title">
                  <BriefcaseBusiness /> 目标岗位 <span className="text-[var(--detail-accent)]">*</span>
                </span>
                <input
                  autoFocus
                  aria-required
                  value={role}
                  onChange={(event) => {
                    setRole(event.target.value);
                    setError("");
                  }}
                  placeholder="例如：AI Agent 应用工程师"
                  className="workspace-input"
                />
              </label>
              <div className="mt-2.5 flex flex-wrap gap-2">
                {["AI Agent 应用工程师", "大模型算法工程师", "AI 平台工程师"].map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    onClick={() => {
                      setRole(preset);
                      setError("");
                    }}
                    className="cursor-pointer rounded-md bg-[var(--detail-soft)] px-2.5 py-1 text-xs text-[var(--detail-accent)] hover:underline"
                  >
                    {preset}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid gap-5 @lg:grid-cols-2">
              <label className="min-w-0">
                <span className="goal-field-title"><Building2 /> 目标公司</span>
                <input
                  value={companies}
                  onChange={(event) => setCompanies(event.target.value)}
                  placeholder="选填，多家公司用逗号分隔"
                  className="workspace-input"
                />
              </label>
              <label className="min-w-0">
                <span className="goal-field-title"><CalendarDays /> 面试日期</span>
                <input
                  type="date"
                  value={interviewDate}
                  onChange={(event) => setInterviewDate(event.target.value)}
                  className="workspace-input"
                />
              </label>
            </div>

            <fieldset>
              <legend className="goal-field-title">
                <ChartNoAxesColumn /> 当前水平
                <button
                  type="button"
                  onClick={() => setLevel("")}
                  disabled={!level}
                  className="cursor-pointer text-xs font-normal text-[var(--detail-accent)] hover:underline disabled:cursor-default disabled:text-[var(--detail-muted)] disabled:no-underline"
                >
                  稍后补充
                </button>
              </legend>
              <div className="grid gap-2.5 @xl:grid-cols-3">
                {levels.map((option) => (
                  <label className="goal-level" key={option.id}>
                    <input
                      type="radio"
                      name="experience"
                      value={option.id}
                      checked={level === option.id}
                      onChange={() => setLevel(option.id)}
                      className="size-4 shrink-0 accent-[#3168f6]"
                    />
                    <span className="flex flex-wrap items-center gap-x-3 gap-y-1 @xl:flex-col @xl:items-start">
                      <span className="text-sm font-semibold">{option.title}</span>
                      <span className="text-xs font-normal text-[var(--detail-muted)]">{option.description}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>

            {error && <div role="alert" className="rounded-xl bg-red-50 px-3 py-2 text-sm text-red-600 dark:bg-red-950/30 dark:text-red-300">{error}</div>}

            <footer className="flex flex-col-reverse gap-4 border-t border-[var(--detail-line)] pt-5 @lg:flex-row @lg:items-center @lg:justify-between">
              <p className="text-xs leading-5 text-[var(--detail-muted)]">创建后可生成计划、做能力诊断或直接提问。创建目标不会调用模型。</p>
              <button type="submit" disabled={saving} className="goal-cta shrink-0">
                {saving ? "正在创建…" : "创建面试目标"}
                {saving ? <Loader2 className="size-4 animate-spin" /> : <ArrowRight size={16} />}
              </button>
            </footer>
          </div>
        </form>
      </div>
    </div>
  );
}
