import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useLocation, useParams } from "react-router";
import {
  ArrowLeft,
  ArrowRight,
  BarChart3,
  Brain,
  Check,
  CheckCircle2,
  ChevronRight,
  ClipboardList,
  History,
  Lightbulb,
  Loader2,
  MessagesSquare,
  Mic,
  RotateCcw,
  Send,
  Square,
  Video,
} from "lucide-react";
import { apiGet, apiSend } from "../../lib/api";
import { interviewScope, isLocalDemoGoal } from "../../lib/local-demo-goal";
import { goalKeys, rememberActiveGoal, useGoal, useGoalProgress, type InterviewReport } from "../../lib/goals";
import { MarkdownPreview } from "./MarkdownPreview";
import { FavoriteButton } from "./QuestionBank";
import { DictationControls, useTutorDictation } from "./TutorDictation";

export type GoalTrainingMode = "practice" | "diagnostic" | "mock" | "review";

const MODES = {
  practice: {
    title: "专项刷题",
    intro: "选择一个或多个知识维度，逐题获得评分、追问和复盘。",
    cta: "开始刷题",
    icon: ClipboardList,
  },
  diagnostic: {
    title: "能力诊断",
    intro: "用三道不同维度的题，找出下一阶段需要补强的方向。",
    cta: "开始 3 题诊断",
    icon: Brain,
  },
  mock: {
    title: "模拟面试",
    intro: "连续完成一轮文字技术面试，结束后查看整体表现与逐题反馈。",
    cta: "开始模拟面试",
    icon: Video,
  },
  review: {
    title: "错题复习",
    intro: "优先复习已到期、掌握度较低的题目，也可以挑选错题重新练习。",
    cta: "开始复习",
    icon: History,
  },
};

interface DimensionInfo {
  id: string;
  label: string;
  count: number;
}

interface Evaluation {
  overall_level: number;
  correctness: number;
  depth: number;
  tradeoff_reasoning: number;
  engineering_evidence: number;
  clarity: number;
  strengths: string[];
  missing_points: string[];
  improvement_advice: string[];
  next_followup?: string;
}

interface ProgressInfo {
  attempts: number;
  best_level: number;
  last_level?: number | null;
  mastery: number;
  next_review_at: string;
}

interface SessionView {
  session_id: string;
  attempt_id?: string;
  pending_answer?: string;
  review_result?: ReviewResult;
  goal_id: string | null;
  mode: GoalTrainingMode;
  phase: string;
  round: number;
  question_count: number;
  question: string | null;
  question_id?: string;
  knowledge_snapshot_id?: string;
  dimension?: string;
  last_answer?: string;
  evaluation?: Evaluation;
  progress?: ProgressInfo;
  followup?: string | null;
  report?: InterviewReport | null;
  error?: string;
  message?: string;
}

interface ReviewResult {
  feedback: string;
  expert_answer: string;
  gap_analysis: string;
  error?: string;
}

interface TrainingProps {
  mode: GoalTrainingMode;
  goalId: string;
  presetDimension?: string;
  questionId: string;
  snapshotId?: string;
  questionText?: string;
  focusGap?: string;
  quickStart?: boolean;
}

const card =
  "flex min-w-0 flex-col gap-5 rounded-2xl border border-[#e6ebf3] bg-white p-5 shadow-[0_2px_5px_rgba(35,59,108,.025)] @lg:p-7 dark:border-gray-800 dark:bg-gray-900";
const muted = "text-sm leading-6 text-slate-500 dark:text-slate-400";
const accent = "text-[#3168f6] dark:text-blue-400";
const primary =
  "inline-flex min-h-10 cursor-pointer items-center justify-center gap-2 rounded-[9px] bg-[#3168f6] px-4 py-2 text-sm font-semibold text-white shadow-sm transition hover:bg-[#2156e8] disabled:cursor-not-allowed disabled:opacity-50";
const secondary =
  "inline-flex min-h-10 cursor-pointer items-center justify-center gap-2 rounded-[9px] border border-[#dce3ee] bg-white px-4 py-2 text-sm font-medium text-slate-700 transition hover:border-blue-300 hover:text-blue-600 disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200 dark:hover:border-blue-500";
const tag =
  "rounded-lg bg-[#edf3ff] px-2.5 py-1 text-[13px] font-semibold text-[#3168f6] dark:bg-blue-950/60 dark:text-blue-300";
const notice =
  "flex items-start gap-2 rounded-xl bg-[#edf4ff] p-4 text-sm leading-6 text-[#375d9e] dark:bg-blue-950/40 dark:text-blue-200";
const choice =
  "cursor-pointer rounded-xl border px-3 py-2 text-sm transition aria-pressed:border-blue-300 aria-pressed:bg-blue-50 aria-pressed:font-semibold aria-pressed:text-blue-600 border-slate-200 text-slate-600 hover:border-blue-300 dark:border-gray-700 dark:text-slate-300 dark:aria-pressed:border-blue-600 dark:aria-pressed:bg-blue-950/50 dark:aria-pressed:text-blue-300";

const SCORE_LABELS = [
  ["correctness", "正确性"],
  ["depth", "深度"],
  ["tradeoff_reasoning", "权衡"],
  ["engineering_evidence", "工程证据"],
  ["clarity", "表达"],
] as const;

function ScoreRows({ values }: { values: Record<string, number> | Evaluation }) {
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,14rem),1fr))] gap-4">
      {SCORE_LABELS.map(([key, label]) => {
        const value = Number(values[key] || 0);
        return (
          <div key={key}>
            <div className="mb-1.5 flex items-center justify-between gap-2 text-[13px] text-slate-600 dark:text-slate-300">
              <span>{label}</span>
              <span className="font-semibold">{value} / 5</span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
              <div
                className="h-full rounded-full bg-[#3168f6]"
                style={{ width: Math.max(0, Math.min(100, value * 20)) + "%" }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}

function BriefEvaluation({ evaluation, previous = false }: { evaluation: Evaluation; previous?: boolean }) {
  return (
    <section className={card}>
      <div className="flex items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 text-lg font-semibold">
          <CheckCircle2 size={19} className="text-emerald-500" />
          {previous ? "上一题简评" : "本题简评"}
        </h2>
        <span className={tag}>L{evaluation.overall_level}</span>
      </div>
      <ScoreRows values={evaluation} />
      {evaluation.strengths?.length > 0 && (
        <p className={muted}>
          <b>做得好　</b>
          {evaluation.strengths.join("、")}
        </p>
      )}
      {evaluation.missing_points?.length > 0 && (
        <p className={muted}>
          <b>待补充　</b>
          {evaluation.missing_points.join("、")}
        </p>
      )}
      {evaluation.improvement_advice?.length > 0 && (
        <p className={notice}>
          <Lightbulb size={18} className="mt-0.5 shrink-0" />
          {evaluation.improvement_advice.join("、")}
        </p>
      )}
    </section>
  );
}

function ReportCard({ report, goalId }: { report: InterviewReport; goalId: string }) {
  return (
    <>
      <section className={card}>
        <div className="flex flex-wrap items-center gap-4">
          <span className="rounded-xl bg-blue-50 px-5 py-3 text-3xl font-bold text-[#3168f6] dark:bg-blue-950/50 dark:text-blue-300">
            L{report.overall_level}
          </span>
          <div>
            <h2 className="text-lg font-semibold">{report.completed ? "已完成训练" : "已提前结束"}</h2>
            <p className={muted}>
              共作答 {report.answered_count} / {report.question_count} 题
            </p>
          </div>
        </div>
        <ScoreRows values={report.scores} />
      </section>
      <div className="grid gap-5 @2xl:grid-cols-2">
        {[
          { label: "优势", items: report.strengths },
          { label: "主要缺失点", items: report.missing_points },
        ].map(({ label, items }) => (
          <section className={card} key={label}>
            <h2 className="text-lg font-semibold">{label}</h2>
            {items.length > 0 ? (
              <ul className={muted + " list-disc space-y-1 pl-4"}>
                {items.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            ) : (
              <p className={muted}>本轮没有记录。</p>
            )}
          </section>
        ))}
      </div>
      <ReportQuestionDetails items={report.question_results} goalId={goalId} />
    </>
  );
}

export function ReportQuestionDetails({ items, goalId }: { items?: InterviewReport["question_results"]; goalId: string }) {
  if (!items?.length) return null;
  return (
    <section className={card}>
      <h2 className="text-lg font-semibold">逐题摘要</h2>
      <div className="divide-y divide-slate-100 dark:divide-slate-800">
        {items.map((item, index) => (
          <details key={item.question_id} className="py-4 first:pt-0 last:pb-0">
            <summary className="cursor-pointer font-medium">
              {index + 1}. {item.question} <span className={tag}>L{item.overall_level}</span>
            </summary>
            <div className="mt-4 space-y-4">
              <p className={muted + " whitespace-pre-wrap rounded-xl bg-slate-50 p-4 dark:bg-slate-800"}>
                {item.answer}
              </p>
              <ScoreRows values={item.scores} />
              {item.missing_points.length > 0 && (
                <p className={muted}>
                  <b>待补充　</b>
                  {item.missing_points.join("、")}
                </p>
              )}
              {item.question_id && (
                <div className="flex items-center gap-3">
                  <Link
                    className={secondary}
                    to={practicePath(goalId, item.question_id)}
                    state={{ question: item.question, focus: item.missing_points[0] }}
                  >
                    重练此题
                    <ArrowRight size={16} />
                  </Link>
                  <FavoriteButton goalId={goalId} id={item.question_id} />
                </div>
              )}
            </div>
          </details>
        ))}
      </div>
    </section>
  );
}

function practicePath(goalId: string, id: string) {
  return "/goals/" + goalId + "/practice?question_id=" + encodeURIComponent(id);
}

function TrainingSetup({
  mode,
  goalId,
  presetDimension,
  questionId,
  questionText,
  snapshotId,
  busy,
  onStart,
}: TrainingProps & {
  busy: boolean;
  onStart: (dimensions: string[], count: number) => void;
}) {
  const [dimensions, setDimensions] = useState<string[]>(presetDimension ? [presetDimension] : []);
  const [count, setCount] = useState(mode === "mock" ? 5 : mode === "diagnostic" ? 3 : 1);
  const { data: goal } = useGoal(goalId);
  const { data: progress } = useGoalProgress(goalId);
  const available = useQuery({
    queryKey: ["knowledge", "dimensions"],
    queryFn: () => apiGet<DimensionInfo[]>("/knowledge/dimensions"),
    enabled: mode === "practice" && !questionId,
  });
  const selected = useQuery({
    queryKey: ["knowledge", "question", snapshotId, questionId],
    queryFn: ({ signal }) =>
      apiGet<{ question: string }>("/knowledge/question?" + new URLSearchParams({
        question_id: questionId, ...(snapshotId ? { snapshot_id: snapshotId } : {}),
      }), { signal }),
    enabled: !!questionId && (!!snapshotId || !questionText),
    retry: false,
  });

  const { cta, icon: Icon } = MODES[mode];
  const due = progress?.review_queue?.length;
  const wrong = progress?.wrong_questions ?? [];
  const company = goal?.target_companies?.join("、");
  const role = goal?.target_role || goal?.title || "面试目标";
  const noReviews = mode === "review" && due === 0;
  const preview = snapshotId ? selected.data?.question : questionText || selected.data?.question;

  return (
    <>
      <div className="grid gap-5 @3xl:grid-cols-[1.46fr_1fr]">
        <section className={card}>
          <div className={accent + " flex items-center gap-2 text-sm font-semibold"}>
            <Icon size={18} />
            {questionId ? "指定题目" : mode === "review" ? "到期复习" : "本轮训练"} · {count} 题
          </div>
          {questionId ? (
            <>
              {preview && (
                <div className="flex items-start justify-between gap-3">
                  <h2 className="text-xl font-semibold">{preview}</h2>
                  <FavoriteButton goalId={goalId} id={questionId} />
                </div>
              )}
              {selected.isLoading && <p className={muted}>加载题目…</p>}
              {selected.error && (
                <p role="alert" className="text-sm text-red-500">
                  {selected.error.message}
                </p>
              )}
              <Link to={"/goals/" + goalId + "/practice"} className={accent + " text-sm"}>
                切换到按维度刷题
              </Link>
            </>
          ) : (
            <>
              <h2 className="text-xl font-semibold">{[company, role].filter(Boolean).join(" · ")}</h2>
              {mode === "practice" && (
                <div>
                  <div className={muted + " mb-3 flex flex-wrap justify-between gap-2"}>
                    <span>知识维度 · 可多选，默认覆盖全部</span>
                    {!!dimensions.length && (
                      <button className={accent + " cursor-pointer"} onClick={() => setDimensions([])}>
                        清空选择
                      </button>
                    )}
                  </div>
                  {available.isLoading ? (
                    <p className={muted}>加载训练维度…</p>
                  ) : available.error ? (
                    <button onClick={() => available.refetch()} className={secondary}>
                      加载失败，重新获取
                    </button>
                  ) : !available.data?.length ? (
                    <p className={muted}>暂无可用训练维度，请先同步知识库。</p>
                  ) : (
                    <div className="flex flex-wrap gap-2">
                      {available.data.map(({ id, label }) => (
                        <button
                          key={id}
                          disabled={busy}
                          aria-pressed={dimensions.includes(id)}
                          onClick={() =>
                            setDimensions((items) =>
                              items.includes(id) ? items.filter((item) => item !== id) : [...items, id],
                            )
                          }
                          className={choice}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
              {mode === "mock" && (
                <>
                  <fieldset className="grid grid-cols-3 gap-2">
                    <legend className={muted + " mb-3"}>题目数量</legend>
                    {[3, 5, 8].map((n) => (
                      <button
                        key={n}
                        disabled={busy}
                        className={choice}
                        aria-pressed={count === n}
                        onClick={() => setCount(n)}
                      >
                        {n} 题
                      </button>
                    ))}
                  </fieldset>
                  <p className={notice}>
                    <Lightbulb size={18} className="mt-0.5 shrink-0" />
                    面试过程中不显示评分和参考答案。完成至少一题后提前结束，也可查看已答题目的报告。
                  </p>
                </>
              )}
              {mode === "diagnostic" && (
                <p className={notice}>
                  优先选择尚未训练或掌握度较低的维度。每题提交后可查看简评，全部完成后生成诊断报告。
                </p>
              )}
              {mode === "review" && (
                <p className={notice}>
                  {noReviews
                    ? "暂无到期题目，可以先做专项练习。"
                    : due
                    ? "当前队列有 " + due + " 道到期题目，每轮复习一道。"
                    : "从到期复习队列中选择一道题。"}
                </p>
              )}
            </>
          )}
          {noReviews ? (
            <Link to={"/goals/" + goalId + "/practice"} className={primary + " mt-auto"}>
              去专项刷题
              <ArrowRight size={18} />
            </Link>
          ) : (
            <button
              className={primary + " mt-auto"}
              disabled={busy || (!!questionId && !preview)}
              onClick={() => onStart(dimensions, count)}
            >
              {busy ? (
                <>
                  <Loader2 size={17} className="animate-spin" />
                  正在准备题目…
                </>
              ) : (
                <>
                  {cta}
                  <ArrowRight size={18} />
                </>
              )}
            </button>
          )}
        </section>
        <section className={card}>
          {mode === "mock" ? (
            <>
              <span className="grid size-11 place-items-center rounded-xl bg-violet-50 text-violet-600 dark:bg-violet-950/50 dark:text-violet-300">
                <MessagesSquare size={22} />
              </span>
              <h2 className="text-xl font-semibold">想从项目经历开始？</h2>
              <p className={muted}>结合简历中的真实项目，练习如何讲清技术选型、个人贡献和可量化的结果。</p>
              <Link to={"/goals/" + goalId + "/resume"} className={secondary}>
                查看简历分析
                <ChevronRight size={16} />
              </Link>
            </>
          ) : (
            <>
              <h2 className="text-lg font-semibold">{mode === "diagnostic" ? "诊断维度" : "训练流程"}</h2>
              <ol className="space-y-4">
                {(mode === "diagnostic"
                  ? SCORE_LABELS.map(([, label]) => label)
                  : ["结合实际项目组织回答", "查看五项评分和改进建议", "对照专家答案进行复盘"]
                ).map((item, i) => (
                  <li key={item} className={muted + " flex items-center gap-3"}>
                    <span className={tag}>{i + 1}</span>
                    {item}
                  </li>
                ))}
              </ol>
              <Link to={"/goals/" + goalId + "/progress"} className={secondary + " mt-auto"}>
                查看学习报告
                <ChevronRight size={16} />
              </Link>
            </>
          )}
        </section>
      </div>
      {mode === "review" && wrong.length > 0 && (
        <section className={card}>
          <h2 className="text-lg font-semibold">错题重练</h2>
          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {wrong.map((item) => (
              <Link
                key={item.question_id}
                to={practicePath(goalId, item.question_id)}
                state={{ question: item.question }}
                className="flex items-center gap-4 py-4 text-[15px] font-medium first:pt-0 last:pb-0 hover:text-blue-600"
              >
                <div className="min-w-0 flex-1">
                  {item.question}
                  <p className={muted + " mt-1"}>
                    {item.dimension_label} · 掌握度 {Math.round(item.mastery * 100)}%
                  </p>
                </div>
                <ChevronRight size={17} />
              </Link>
            ))}
          </div>
        </section>
      )}
    </>
  );
}

function TrainingWorkspace(props: TrainingProps) {
  const { goalId, mode, questionId, snapshotId, presetDimension, quickStart, focusGap } = props;
  const queryClient = useQueryClient();
  const { data: goal } = useGoal(goalId);
  const copy = MODES[mode];
  // Keep the existing keys for ordinary sessions. A deep link to one question
  // must never reopen or replace an unrelated in-progress practice round.
  const scope = questionId ? ".question." + questionId + (snapshotId ? ".snapshot." + snapshotId : "") : presetDimension ? ".dimension." + presetDimension : quickStart ? ".quick" : "";
  const storageKey = "interviewtutor.training." + goalId + "." + mode + scope;
  const draftKey = storageKey + ".draft";
  const [restoring, setRestoring] = useState(true);
  const [session, setSession] = useState<SessionView | null>(null);
  const [answer, setAnswer] = useState("");
  const [lockedAnswer, setLockedAnswer] = useState<string | null>(null);
  const [reviewResult, setReviewResult] = useState<ReviewResult | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"start" | "answer" | "review" | "end" | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const answerRef = useRef<HTMLTextAreaElement>(null);
  const quickStarted = useRef(false);
  const composing = useRef(false);
  const compositionEndedAt = useRef(0);

  const phase = session?.phase || "setup";
  const asking = phase === "awaiting_answer";
  const reviewing = phase === "reviewing";
  const completed = phase === "completed";
  const multiple = mode === "mock" || mode === "diagnostic";
  const report = session?.report;
  const voice = useTutorDictation(
    mode === "mock" && asking ? session?.attempt_id || session?.session_id || null : null,
    (text) => {
      if (!session) return;
      const draft = answerRef.current?.value ?? answer;
      rememberAnswer(draft + (draft && !/\s$/.test(draft) ? " " : "") + text);
      answerRef.current?.focus();
    },
  );

  function rememberAnswer(value: string) {
    setAnswer(value);
    if (session) sessionStorage.setItem(draftKey, JSON.stringify({
      id: session.session_id, round: session.round, answer: value,
    }));
  }

  const proposal = useMutation({
    mutationFn: () => apiSend("/agent/task-plan/propose", "POST", { task_id: goalId, source: "progress" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: goalKeys.plan(goalId) }),
  });

  useEffect(() => {
    rememberActiveGoal(goalId);
    const stored = localStorage.getItem(storageKey);
    if (!stored) {
      setRestoring(false);
      return;
    }
    let cancelled = false;
    apiGet<SessionView>("/interview/session/" + encodeURIComponent(stored))
      .then((view) => {
        if (cancelled || view.goal_id !== goalId || view.mode !== mode ||
          (snapshotId && (view.knowledge_snapshot_id !== snapshotId || view.question_id !== questionId))) return;
        if (view.phase === "awaiting_answer" && view.question) {
          setSession(view);
          const draft = sessionStorage.getItem(draftKey);
          if (view.pending_answer) {
            setAnswer(view.pending_answer);
            setLockedAnswer(view.pending_answer);
          } else if (draft) {
            const saved = JSON.parse(draft);
            if (saved.id === view.session_id && saved.round === view.round) setAnswer(saved.answer);
          }
        } else if (view.phase === "reviewing" || (view.phase === "completed" && (view.report || view.review_result))) {
          setSession(view);
          if (view.review_result) setReviewResult(view.review_result);
        } else {
          localStorage.removeItem(storageKey);
        }
      })
      .catch(() => {
        if (!cancelled) setError("上次训练暂时无法恢复。可以刷新页面重试，或开始新一轮训练。");
      })
      .finally(() => {
        if (!cancelled) setRestoring(false);
      });
    return () => {
      cancelled = true;
    };
  }, [goalId, mode, storageKey, draftKey, snapshotId, questionId]);

  useEffect(() => {
    if (scroller.current) scroller.current.scrollTop = 0;
    if (asking && !busy) answerRef.current?.focus({ preventScroll: true });
  }, [phase, session?.round, asking, busy]);

  useEffect(() => {
    if (!quickStart || quickStarted.current || restoring || session || busy || error) return;
    quickStarted.current = true;
    void start([], 1);
  }, [quickStart, restoring, session, busy, error]);

  function invalidateProgress() {
    void queryClient.invalidateQueries({ queryKey: goalKeys.progress(goalId) });
    void queryClient.invalidateQueries({ queryKey: goalKeys.reports(goalId) });
  }

  function reset() {
    localStorage.removeItem(storageKey);
    sessionStorage.removeItem(draftKey);
    setSession(null);
    setAnswer("");
    setLockedAnswer(null);
    setError("");
    setReviewResult(null);
    proposal.reset();
  }

  function complete(final: SessionView) {
    setSession(final);
    localStorage.removeItem(storageKey);
    sessionStorage.removeItem(draftKey);
    invalidateProgress();
    if (!isLocalDemoGoal(goalId)) proposal.mutate();
  }

  async function start(dimensions: string[], count: number) {
    setBusy("start");
    setError("");
    try {
      const view = await apiSend<SessionView>("/interview/start", "POST", {
        ...interviewScope(goalId),
        goal_id: goalId,
        mode,
        question_id: questionId || undefined,
        snapshot_id: snapshotId || undefined,
        dimensions: questionId ? [] : dimensions,
        companies: [],
        difficulty: 0,
        question_count: count,
        quick_start: quickStart || undefined,
      });
      if (snapshotId && (view.knowledge_snapshot_id !== snapshotId || view.question_id !== questionId)) {
        throw new Error("训练服务未确认使用原题版本，请返回题库重选。");
      }
      if (view.error || !view.question || view.phase === "completed") {
        throw new Error(view.error || view.message || "当前筛选下暂无可用题目");
      }
      localStorage.setItem(storageKey, view.session_id);
      sessionStorage.removeItem(draftKey);
      setSession(view);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "开始训练失败");
    } finally {
      setBusy(null);
    }
  }

  async function submit() {
    const submitted = lockedAnswer ?? answer.trim();
    if (!session || !submitted || busy || voice.busy) return;
    setBusy("answer");
    setLockedAnswer(submitted);
    setError("");
    try {
      const data = await apiSend<Partial<SessionView>>("/interview/answer", "POST", {
        session_id: session.session_id,
        question_id: session.question_id,
        round: session.attempt_id ? session.round : undefined,
        attempt_id: session.attempt_id,
        answer: submitted,
      });
      if (data.error) throw new Error(data.error);
      if (data.report) {
        complete({ ...session, phase: "completed", report: data.report });
      } else if (!multiple) {
        setSession({ ...session, ...data, phase: "reviewing", last_answer: submitted });
        invalidateProgress();
      } else if (data.question) {
        setSession({
          ...session,
          ...data,
          phase: "awaiting_answer",
          question_id: data.question_id,
          round: data.round || session.round + 1,
          evaluation: mode === "diagnostic" ? data.evaluation : undefined,
        });
        invalidateProgress();
      } else {
        throw new Error("未收到下一道题目或训练报告，请刷新后继续。");
      }
      sessionStorage.removeItem(draftKey);
      setAnswer("");
      setLockedAnswer(null);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "提交作答失败");
    } finally {
      setBusy(null);
    }
  }

  async function finishReview() {
    if (!session || busy) return;
    setBusy("review");
    setError("");
    try {
      const result = await apiSend<ReviewResult>("/interview/review", "POST", { session_id: session.session_id });
      if (result.error) throw new Error(result.error);
      setReviewResult(result);
      complete({ ...session, phase: "completed" });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "生成复盘失败");
    } finally {
      setBusy(null);
    }
  }

  async function endEarly() {
    if (!session || busy) return;
    setBusy("end");
    setError("");
    try {
      const result = await apiSend<Partial<SessionView>>("/interview/session/end", "POST", {
        session_id: session.session_id,
      });
      if (result.error) throw new Error(result.error);
      if (result.report) complete({ ...session, phase: "completed", report: result.report });
      else reset();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "结束会话失败");
    } finally {
      setBusy(null);
    }
  }

  if (restoring) {
    return (
      <div className={muted + " flex h-full items-center justify-center gap-2"}>
        <Loader2 size={18} className="animate-spin" />
        恢复训练会话…
      </div>
    );
  }

  const activeId = session?.question_id || questionId;
  const followup = session?.followup || session?.evaluation?.next_followup;
  const title = report ? copy.title + "报告" : completed ? "训练复盘" : copy.title;
  const base = "/goals/" + goalId;

  return (
    <div
      ref={scroller}
      className="@container h-full overflow-y-auto bg-[#f5f7fb] text-[#17233c] [overflow-wrap:anywhere] dark:bg-gray-950 dark:text-slate-100"
    >
      <div className="mx-auto flex w-[92%] max-w-7xl flex-col gap-5 pt-5 pb-10 @2xl:w-[94%] @2xl:pt-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-[22px] font-bold tracking-tight @xl:text-[26px]">{title}</h1>
            <p className={muted + " mt-1"}>{session ? goal?.title || goal?.target_role : copy.intro}</p>
          </div>
          {session && !completed && (
            <Link className={secondary} to={base + "/workspace"}>
              <ArrowLeft size={17} />
              保存并退出
            </Link>
          )}
        </div>
        {error && (
          <div
            role="alert"
            className="rounded-xl bg-red-50 px-4 py-3 text-sm text-red-600 dark:bg-red-950/40 dark:text-red-300"
          >
            {error}
          </div>
        )}
        {focusGap && !completed && <p className={notice}><Lightbulb size={18} />本次只补一处：{focusGap}。上次报告和评分会保留。</p>}
        {!session && <TrainingSetup {...props} busy={!!busy} onStart={start} />}

        {session && (asking || reviewing) && (
          <div className="grid items-start gap-5 @3xl:grid-cols-[minmax(0,1fr)_minmax(245px,.38fr)]">
            <div className="flex min-w-0 flex-col gap-5">
              <section className={card}>
                <div className="flex items-center gap-3">
                  <span className={tag}>
                    第 {session.round} / {session.question_count} 题
                  </span>
                  <span className={muted + " mr-auto"}>面试官</span>
                  {activeId && <FavoriteButton goalId={goalId} id={activeId} />}
                </div>
                <h2 className="text-lg leading-relaxed font-semibold whitespace-pre-wrap @xl:text-[22px]">
                  {session.question}
                </h2>
                {asking && (
                  <>
                    {mode === "mock" && !lockedAnswer && (
                      <div className="space-y-2">
                        {!voice.busy && <button type="button" className={secondary} disabled={!!busy}
                          onClick={() => void voice.start()}>
                          <Mic size={16} />口述本题
                        </button>}
                        <p className={muted}>每段最多 30 秒，可分段口述。先校对转写，再手动提交；只评分答案内容。</p>
                        <DictationControls voice={voice} />
                      </div>
                    )}
                    <textarea
                      ref={answerRef}
                      aria-label="你的回答"
                      rows={7}
                      value={answer}
                      readOnly={!!busy || lockedAnswer !== null}
                      onChange={(event) => rememberAnswer(event.target.value)}
                      onCompositionStart={() => {
                        composing.current = true;
                      }}
                      onCompositionEnd={() => {
                        composing.current = false;
                        compositionEndedAt.current = Date.now();
                      }}
                      onKeyDown={(event) => {
                        if (event.key !== "Enter" || event.shiftKey) return;
                        if (composing.current || event.nativeEvent.isComposing || event.keyCode === 229) return;
                        event.preventDefault();
                        if (Date.now() - compositionEndedAt.current > 150) void submit();
                      }}
                      placeholder="说说你的思路，可以结合实际项目中的取舍与结果…"
                      className="min-h-36 w-full resize-y rounded-xl border border-[#dae1ed] bg-transparent p-4 text-[15px] leading-7 outline-none placeholder:text-slate-400 focus:border-blue-400 focus:ring-3 focus:ring-blue-500/10 dark:border-gray-700 dark:focus:border-blue-500"
                    />
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <span className="text-[13px] text-slate-500 dark:text-slate-400">
                        Enter 提交 · Shift + Enter 换行
                      </span>
                      <button
                        disabled={!answer.trim() || !!busy || voice.busy}
                        onClick={submit}
                        className={primary + " w-full @xl:w-auto"}
                      >
                        {busy === "answer" ? (
                          <>
                            <Loader2 size={17} className="animate-spin" />
                            等待评分…
                          </>
                        ) : (
                          <>
                            <Send size={17} />
                            {lockedAnswer !== null ? "重试评分" : "提交回答"}
                          </>
                        )}
                      </button>
                    </div>
                    <p className={notice}>
                      <Lightbulb size={18} className="mt-0.5 shrink-0" />
                      {mode === "mock"
                        ? "全部作答后可查看完整报告，面试过程中不会展示评分。"
                        : "回答会计入当前目标的训练进度，提交后可以查看评分。"}
                    </p>
                  </>
                )}
                {reviewing && session.last_answer && (
                  <div className="rounded-xl bg-slate-50 p-4 dark:bg-gray-800">
                    <h3 className="text-sm font-semibold">你的回答</h3>
                    <p className={muted + " mt-2 whitespace-pre-wrap"}>{session.last_answer}</p>
                  </div>
                )}
              </section>
              {reviewing && (
                <>
                  {session.evaluation && <BriefEvaluation evaluation={session.evaluation} />}
                  {followup && (
                    <section className={card}>
                      <h2 className="text-lg font-semibold">针对缺失点的追问</h2>
                      <p className={muted}>{followup}</p>
                    </section>
                  )}
                  <button disabled={!!busy} onClick={finishReview} className={primary}>
                    {busy ? (
                      <>
                        <Loader2 size={18} className="animate-spin" />
                        正在生成复盘…
                      </>
                    ) : (
                      <>
                        查看专家答案与复盘
                        <ArrowRight size={18} />
                      </>
                    )}
                  </button>
                </>
              )}
            </div>

            <div className="flex min-w-0 flex-col gap-5">
              <section className={card}>
                <h2 className="text-lg font-semibold">训练进度</h2>
                <ol className="grid gap-4">
                  {Array.from({ length: session.question_count }, (_, i) => {
                    const done = i < session.round - 1 || (reviewing && i === session.round - 1);
                    const current = asking && i === session.round - 1;
                    return (
                      <li
                        key={i}
                        className={
                          "flex items-center gap-3 text-sm " +
                          (current ? accent + " font-semibold" : "text-slate-500 dark:text-slate-400")
                        }
                      >
                        {done ? (
                          <CheckCircle2 size={26} className="text-emerald-500" />
                        ) : (
                          <span
                            className={
                              "grid size-[26px] place-items-center rounded-full text-[13px] " +
                              (current ? "bg-[#3168f6] text-white" : "bg-slate-100 dark:bg-slate-800")
                            }
                          >
                            {i + 1}
                          </span>
                        )}
                        第 {i + 1} 题 · {current ? "作答中" : done ? "已提交" : "待作答"}
                      </li>
                    );
                  })}
                </ol>
                {reviewing && session.progress && (
                  <p className={muted}>
                    {session.progress.last_level ? "本次 L" + session.progress.last_level + " · " : ""}
                    最佳 L{session.progress.best_level} ·
                    {session.progress.attempts < 2 ? "待复测 · " : ""}
                    已练 {session.progress.attempts} 次
                  </p>
                )}
                {multiple ? (
                  <>
                    <p className={muted}>至少回答一题后，提前结束也能生成报告。</p>
                    <button disabled={!!busy || voice.busy || lockedAnswer !== null} className={secondary} onClick={endEarly}>
                      <Square size={14} />
                      提前结束
                    </button>
                  </>
                ) : (
                  asking && (
                    <button disabled={!!busy || lockedAnswer !== null} className={secondary} onClick={reset}>
                      <RotateCcw size={15} />
                      重新选题
                    </button>
                  )
                )}
              </section>
              {mode === "diagnostic" && session.evaluation && (
                <BriefEvaluation evaluation={session.evaluation} previous />
              )}
            </div>
          </div>
        )}

        {completed && (
          <>
            {report && <ReportCard report={report} goalId={goalId} />}
            {reviewResult && (
              <>
                {session?.evaluation && <BriefEvaluation evaluation={session.evaluation} />}
                <section className={card}>
                  <h2 className="text-lg font-semibold">教练复盘</h2>
                  <MarkdownPreview content={reviewResult.feedback} />
                  <details className="border-t border-slate-100 pt-4 dark:border-slate-800">
                    <summary className={accent + " cursor-pointer text-sm font-semibold"}>
                      查看专家答案与差距分析
                    </summary>
                    <MarkdownPreview content={reviewResult.expert_answer} className="mt-4" />
                    {reviewResult.gap_analysis && (
                      <MarkdownPreview content={reviewResult.gap_analysis} className="mt-4 border-t pt-4" />
                    )}
                  </details>
                </section>
              </>
            )}
            <section className={card}>
              <h2 className="text-lg font-semibold">学习计划</h2>
              <p className={muted}>{isLocalDemoGoal(goalId) ? "此目标展示示例计划。你可以查看已有计划，或在自己的目标里生成建议。" : "根据本轮表现生成调整草案，确认后才会更新正式计划。"}</p>
              {proposal.error && (
                <p role="alert" className="text-sm text-red-500">
                  {proposal.error.message}
                </p>
              )}
              <div className="flex flex-wrap items-center gap-3">
                {isLocalDemoGoal(goalId) ? (
                  <Link to={base + "/plan"} className={primary}>查看示例计划</Link>
                ) : proposal.isSuccess ? (
                  <Link to={base + "/plan"} className={primary}>
                    <Check size={17} />
                    查看调整草案
                  </Link>
                ) : (
                  <button className={primary} disabled={proposal.isPending} onClick={() => proposal.mutate()}>
                    {proposal.isPending ? (
                      <>
                        <Loader2 size={17} className="animate-spin" />
                        正在生成草案…
                      </>
                    ) : (
                      "生成计划调整建议"
                    )}
                  </button>
                )}
                <button onClick={reset} className={secondary}>
                  <RotateCcw size={17} />
                  再来一轮
                </button>
                <Link to={base + "/progress"} className={secondary}>
                  <BarChart3 size={17} />
                  查看目标进度
                </Link>
              </div>
            </section>
          </>
        )}
      </div>
    </div>
  );
}

export function GoalTrainingPage({ initialMode }: { initialMode: GoalTrainingMode }) {
  const { goalId = "" } = useParams<{ goalId: string }>();
  const location = useLocation();
  const search = new URLSearchParams(location.search);
  const state = location.state as { dimension?: string; question?: string; focus?: string } | null;
  const questionId = initialMode === "practice" ? search.get("question_id") || "" : "";
  const snapshotId = questionId ? search.get("snapshot_id") || undefined : undefined;
  const quickStart = initialMode === "practice" && !questionId && search.get("quick") === "1";
  const presetDimension =
    initialMode === "practice" && !questionId
      ? state?.dimension || search.get("dimension") || undefined
      : undefined;
  return (
    <TrainingWorkspace
      key={JSON.stringify([goalId, initialMode, questionId, snapshotId, presetDimension, quickStart])}
      goalId={goalId}
      mode={initialMode}
      questionId={questionId}
      snapshotId={snapshotId}
      questionText={state?.question}
      focusGap={state?.focus}
      quickStart={quickStart}
      presetDimension={presetDimension}
    />
  );
}
