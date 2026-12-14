import { useState } from "react";
import { useParams } from "react-router";
import {
  Briefcase,
  Crosshair,
  FileText,
  Lightbulb,
  Loader2,
  RefreshCw,
  Target,
} from "lucide-react";
import {
  apiSend,
  deepDiveResume,
  getResume,
  matchResume,
  suggestResume,
  type ProjectQuestionLink,
  type Resume,
  type ResumeMatch,
  type ResumeSuggestion,
} from "../../lib/api";
import { goalKeys, useGoal } from "../../lib/goals";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { notifyError, notifySuccess } from "../../lib/toast";
import { ResumeUploader } from "./ResumeUploader";
import { ResumePreview } from "./ResumePreview";
import { GrillPanel } from "./GrillPanel";
import "./goal-details.css";

type TabKey = "deepdive" | "match" | "suggest";

const SEVERITY_LABEL: Record<string, { text: string; cls: string }> = {
  high: { text: "高", cls: "bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300" },
  medium: { text: "中", cls: "bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-300" },
  low: { text: "低", cls: "bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-300" },
};

const CATEGORY_LABEL: Record<string, string> = {
  star: "STAR 完整性",
  metrics: "量化成果",
  tech_stack: "技术栈",
  wording: "表述",
  missing: "缺失项",
};

const actions = [
  { id: "deepdive", label: "项目深挖", icon: Crosshair, color: "bg-blue-50 text-blue-600 dark:bg-blue-950 dark:text-blue-300", description: "从项目和工作经历中提炼面试问题，作答后查看评分与复盘。" },
  { id: "match", label: "匹配分析", icon: Target, color: "bg-violet-50 text-violet-600 dark:bg-violet-950 dark:text-violet-300", description: "对照目标岗位和公司，看看哪些经历能证明你的能力。" },
  { id: "suggest", label: "优化建议", icon: Lightbulb, color: "bg-amber-50 text-amber-600 dark:bg-amber-950 dark:text-amber-300", description: "检查技术细节、量化成果和表达方式，按优先级修改简历。" },
] as const;

export function ResumePage() {
  const { goalId = "" } = useParams<{ goalId: string }>();
  return <GoalResume key={goalId} goalId={goalId} />;
}

function GoalResume({ goalId }: { goalId: string }) {
  const { data: goal, isLoading: loadingGoal, isError: goalError } = useGoal(goalId);
  const queryClient = useQueryClient();
  const [uploaded, setUploaded] = useState<Resume | null>(null);
  const [replacing, setReplacing] = useState(false);
  const existing = useQuery({
    queryKey: ["goalResume", goalId, goal?.resume_id],
    queryFn: () => getResume(goal?.resume_id || ""),
    enabled: Boolean(goal?.resume_id && !uploaded),
    retry: false,
  });
  const resume = uploaded || existing.data;
  const [tab, setTab] = useState<TabKey>("deepdive");
  const [loading, setLoading] = useState(false);
  const [results, setResults] = useState<Awaited<ReturnType<typeof deepDiveResume>>>();
  const [match, setMatch] = useState<ResumeMatch | null>(null);
  const [suggestions, setSuggestions] = useState<ResumeSuggestion[]>();
  const questions = results?.project_questions ?? [];
  const workQuestions = results?.work_questions ?? [];
  const resumeId = resume?.resume_id;
  const targetRole = goal?.target_role || resume?.target_role || "";
  const targetCompany = goal?.target_companies?.[0] || "";

  // 上传解析成功后，把简历关联到当前目标，并刷新 goal 缓存
  const handleParsed = async (parsed: Resume) => {
    setUploaded(parsed);
    setReplacing(false);
    setResults(undefined);
    setMatch(null);
    setSuggestions(undefined);
    setTab("deepdive");
    if (goalId) {
      try {
        await apiSend(`/tasks/${goalId}`, "PATCH", { resume_id: parsed.resume_id });
        await queryClient.invalidateQueries({ queryKey: goalKeys.goal(goalId) });
        await queryClient.invalidateQueries({ queryKey: goalKeys.tasks });
      } catch {
        notifyError("简历已解析，但关联到目标失败");
        return;
      }
      notifySuccess("简历已保存到当前目标");
    }
  };

  const runAnalysis = async (key: TabKey) => {
    if (!resumeId || loading) return;
    setTab(key);
    setLoading(true);
    try {
      if (key === "deepdive") setResults(await deepDiveResume(resumeId));
      if (key === "match") setMatch(await matchResume(resumeId, { targetRole, targetCompany }));
      if (key === "suggest") setSuggestions((await suggestResume(resumeId, { targetRole })).suggestions);
    } catch (error) {
      notifyError(error instanceof Error ? error.message : "简历分析失败");
    } finally {
      setLoading(false);
    }
  };

  const analysis = { deepdive: results, match, suggest: suggestions };
  const active = actions.find((action) => action.id === tab)!;
  const title = [targetRole, targetCompany].filter(Boolean).join(" · ");
  const showUpload = replacing || !resume;

  return (
    <div className="goal-detail-screen">
      <div className="goal-detail-wrap @container">
        <header className="goal-detail-intro">
          <div>
            <h1>简历分析</h1>
            <p>{title || "结合项目与工作经历，准备面试追问。"}</p>
          </div>
          {resume && !replacing && (
            <button disabled={loading} onClick={() => setReplacing(true)} className="goal-secondary">
              <RefreshCw size={16} /> 重新上传
            </button>
          )}
        </header>

        {goalError ? <div className="goal-detail-card text-sm text-red-500" role="alert">无法读取当前目标，请刷新后再试。</div> : loadingGoal || existing.isLoading ? (
          <div className="goal-detail-card flex items-center gap-2 text-sm" role="status">
            <Loader2 className="size-4 animate-spin" />正在读取简历…
          </div>
        ) : showUpload ? (
          <div className="grid gap-[var(--detail-gap)] @3xl:grid-cols-[1.3fr_1fr]">
            <section className="goal-detail-card flex flex-col gap-5">
              <h2>上传简历</h2>
              {existing.isError && !uploaded && (
                <p className="text-sm text-red-500" role="alert">
                  无法读取已关联的简历。
                  <button className="cursor-pointer underline" onClick={() => void existing.refetch()}>重新加载</button>
                </p>
              )}
              <ResumeUploader
                targetRole={targetRole || undefined}
                targetCompanies={goal?.target_companies?.join(",") || undefined}
                onParsed={(parsed) => void handleParsed(parsed)}
                onCancel={replacing ? () => setReplacing(false) : undefined}
              />
              <p className="text-xs leading-5 text-[var(--detail-muted)]">
                上传后会将简历文本发送给已配置的模型解析，并关联到当前面试目标。
              </p>
            </section>
            <section className="goal-detail-card">
              <h2>从简历到面试</h2>
              <div className="mt-6 grid gap-6">
                {actions.map(({ id, label, icon: Icon, color, description }) => (
                  <div key={id} className="flex items-start gap-3">
                    <span className={`flex size-10 shrink-0 items-center justify-center rounded-xl ${color}`}><Icon size={20} /></span>
                    <div>
                      <h3 className="text-[15px] font-semibold">{label}</h3>
                      <p className="mt-1.5 text-sm leading-6 text-[var(--detail-muted)]">{description}</p>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </div>
        ) : (
          <div className="grid items-start gap-[var(--detail-gap)] @4xl:grid-cols-[minmax(0,0.77fr)_minmax(0,1.23fr)]">
            <section className="goal-detail-card order-2 @4xl:order-1">
              <h2 className="flex items-center gap-2">
                <FileText className="size-5 text-[var(--detail-accent)]" />简历内容
              </h2>
              <p className="my-3 text-sm text-[var(--detail-muted)]">
                {resume.name || "简历"} · {resume.projects.length} 个项目 · {resume.skills.length} 项技能
              </p>
              <ResumePreview resume={resume} />
            </section>
            <section className="goal-detail-card order-1 @4xl:order-2">
              <div className="mb-5 flex gap-1 rounded-xl bg-slate-100 p-1 dark:bg-slate-800">
                {actions.map(({ id, label, icon: Icon }) => (
                  <button
                    key={id}
                    type="button"
                    disabled={loading}
                    aria-pressed={tab === id}
                    onClick={() => analysis[id] ? setTab(id) : void runAnalysis(id)}
                    className={`flex flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-lg py-2.5 text-[13px] font-medium disabled:cursor-wait sm:text-sm ${
                      tab === id ? "bg-[var(--detail-card)] text-[var(--detail-accent)] shadow-sm" : "text-[var(--detail-muted)] hover:text-[var(--detail-accent)]"
                    }`}
                  >
                    <Icon size={16} className="hidden @lg:block" />{label}
                  </button>
                ))}
              </div>
              {loading ? (
                <div className="flex justify-center gap-2 py-10 text-sm text-[var(--detail-muted)]" role="status">
                  <Loader2 className="size-5 animate-spin" />正在分析简历…
                </div>
              ) : analysis[tab] ? (
                <button onClick={() => void runAnalysis(tab)} className="mb-4 ml-auto flex cursor-pointer items-center gap-1 text-sm text-[var(--detail-accent)]">
                  <RefreshCw size={14} />重新分析
                </button>
              ) : (
                <div className="flex flex-col items-center gap-4 px-3 py-7 text-center">
                  <span className={`rounded-2xl p-4 ${active.color}`}><active.icon size={26} /></span>
                  <p className="max-w-xs text-sm leading-6 text-[var(--detail-muted)]">{active.description}</p>
                  <button className="goal-cta" onClick={() => void runAnalysis(tab)}>开始{active.label}</button>
                </div>
              )}
              {tab === "deepdive" && results && !loading && (
                <div className="space-y-6">
                  {!questions.length && !workQuestions.length && <EmptyHint text="未找到相关题目。补充项目或工作经历后可以重新上传。" />}
                {/* 项目经历深挖 */}
                {questions.length > 0 && (
                  <div>
                    <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold text-gray-800 dark:text-gray-200">
                      <Crosshair className="h-4 w-4 text-blue-600" />
                      项目经历深挖（{questions.length}）
                    </h3>
                    <div className="space-y-3">
                      {questions.map((q, index) => (
                        <QuestionCard key={`project-${index}`} q={q} index={index} sourceLabel="项目" resumeId={resumeId} goalId={goalId} />
                      ))}
                    </div>
                  </div>
                )}

                {/* 实习/工作经历深挖 */}
                {workQuestions.length > 0 && (
                  <div>
                    <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold text-gray-800 dark:text-gray-200">
                      <Briefcase className="h-4 w-4 text-blue-600" />
                      实习 / 工作经历深挖（{workQuestions.length}）
                    </h3>
                    <div className="space-y-3">
                      {workQuestions.map((q, index) => (
                        <QuestionCard key={`work-${index}`} q={q} index={index} sourceLabel="经历" resumeId={resumeId} goalId={goalId} />
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* 匹配 */}
            {tab === "match" && match && !loading && (
              <div className="space-y-4">
                <div className="rounded-xl border border-gray-200 bg-white p-5 dark:border-gray-800 dark:bg-gray-900">
                  <div className="flex items-center justify-between">
                    <div>
                      <p className="text-sm text-[var(--detail-muted)]">综合匹配度</p>
                      <p className="mt-1 text-3xl font-semibold text-gray-900 dark:text-white">
                        {Math.round(match.overall_score * 100)}%
                      </p>
                    </div>
                    <div className="text-right text-sm text-[var(--detail-muted)]">
                      <p>目标公司 · {match.target_company}</p>
                      {match.target_role && <p>岗位 · {match.target_role}</p>}
                    </div>
                  </div>

                  {/* 维度评分条 */}
                  {Object.keys(match.dimension_scores).length > 0 && (
                    <div className="mt-5 space-y-2.5">
                      {Object.entries(match.dimension_scores).map(([dim, score]) => (
                        <div key={dim}>
                          <div className="mb-1 flex items-center justify-between text-xs">
                            <span className="text-gray-600 dark:text-gray-300">{dim}</span>
                            <span className="text-gray-400">{Math.round(score * 100)}%</span>
                          </div>
                          <div className="h-1.5 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
                            <div
                              className="h-full rounded-full bg-blue-500"
                              style={{ width: `${Math.round(score * 100)}%` }}
                            />
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="rounded-xl border border-green-200 bg-green-50 p-4 dark:border-green-900 dark:bg-green-950/30">
                    <h3 className="mb-2 text-sm font-semibold text-green-700 dark:text-green-400">匹配亮点</h3>
                    <ul className="space-y-1.5 text-sm text-gray-700 dark:text-gray-300">
                      {match.matched_points.map((p, i) => (
                        <li key={i} className="flex gap-1.5">· {p}</li>
                      ))}
                    </ul>
                  </div>
                  <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 dark:border-amber-900 dark:bg-amber-950/30">
                    <h3 className="mb-2 text-sm font-semibold text-amber-700 dark:text-amber-400">差距与短板</h3>
                    <ul className="space-y-1.5 text-sm text-gray-700 dark:text-gray-300">
                      {match.gap_points.map((p, i) => (
                        <li key={i} className="flex gap-1.5">· {p}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              </div>
            )}

            {/* 建议 */}
            {tab === "suggest" && suggestions && !loading && (
              <div className="space-y-3">
                {suggestions.length === 0 && <EmptyHint text="暂无优化建议。" />}
                {suggestions.map((s, i) => {
                  const sev = SEVERITY_LABEL[s.severity] || SEVERITY_LABEL.medium;
                  return (
                    <div
                      key={i}
                      className="rounded-xl border border-gray-200 bg-white p-4 dark:border-gray-800 dark:bg-gray-900"
                    >
                      <div className="flex items-center gap-2">
                        <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${sev.cls}`}>
                          {sev.text}优先级
                        </span>
                        <span className="text-xs text-[var(--detail-muted)]">{CATEGORY_LABEL[s.category] || s.category}</span>
                        {s.target && <span className="text-xs text-blue-600 dark:text-blue-400">→ {s.target}</span>}
                      </div>
                      <p className="mt-2 text-sm leading-6 text-gray-700 dark:text-gray-300">{s.advice}</p>
                    </div>
                  );
                })}
              </div>
            )}

            </section>
          </div>
        )}
      </div>
    </div>
  );
}

function QuestionCard({
  q,
  index,
  sourceLabel,
  resumeId,
  goalId,
}: {
  q: ProjectQuestionLink;
  index: number;
  sourceLabel: string;
  resumeId: string | null;
  goalId?: string;
}) {
  return (
    <div className="rounded-xl border border-gray-200 bg-white p-4 dark:border-gray-800 dark:bg-gray-900">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-blue-100 text-xs font-semibold text-blue-700 dark:bg-blue-950 dark:text-blue-300">
          {index + 1}
        </span>
        <div className="min-w-0 flex-1">
          <p className="font-medium text-gray-900 dark:text-white">{q.question}</p>
          <p className="mt-1 text-xs text-blue-600 dark:text-blue-400">
            来自{sourceLabel}「{q.project_name}」
          </p>
          {q.reason && (
            <p className="mt-2 text-sm leading-6 text-gray-600 dark:text-gray-300">
              <span className="font-medium text-[var(--detail-muted)]">考察重点　</span>
              {q.reason}
            </p>
          )}
          {resumeId && (
            <GrillPanel
              resumeId={resumeId}
              goalId={goalId}
              question={q.question}
              sourceName={q.project_name}
              sourceType={q.source_type === "work" ? "work" : "project"}
            />
          )}
        </div>
      </div>
    </div>
  );
}

function EmptyHint({ text }: { text: string }) {
  return (
    <div className="rounded-xl border border-dashed border-gray-300 p-8 text-center text-sm text-gray-400 dark:border-gray-700">
      {text}
    </div>
  );
}
