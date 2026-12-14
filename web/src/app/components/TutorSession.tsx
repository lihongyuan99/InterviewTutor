import { Link, useLocation, useNavigate, useOutletContext, useParams } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowUp,
  Brain,
  BookOpen,
  Building2,
  CalendarDays,
  CheckCircle,
  ChevronRight,
  Loader2,
  MessageCircleQuestion,
  Mic,
  Sparkles,
  Square,
} from "lucide-react";
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import "./TutorConversation.css";
import { TutorReplySources } from "./TutorReplySources";
import { observedWebSearch, pendingReplyBody, replySourceView, type ReplySearchReport } from "../../lib/reply-sources";
import { API_BASE_URL, ENABLE_STREAMING, apiSend } from "../../lib/api";
import { clearDraftTask, loadDraftTask } from "../../lib/draftTask";
import { normalizePlanSteps, type TaskPlan } from "../../lib/plan";
import { EVENT_REQUEST_PLAN } from "../../lib/events";
import { goalKeys, rememberActiveGoal, useGoal } from "../../lib/goals";
import { TutorTurnMenu, useTutorTurnOptions, type TutorTurnOptions } from "./TutorTurnMenu";
import { TutorSpeechButton, useTutorSpeech } from "./TutorSpeech";
import { DictationControls, useTutorDictation } from "./TutorDictation";
import { TutorPrepButton } from "./PrepWorkspace";
import { KnowledgeModelPicker, TutorKnowledgeFeed, useTutorKnowledge } from "./TutorKnowledge";
import type { KnowledgeScope } from "../../lib/knowledge-route";
import { readTutorContextUsage, type TutorContextUsage } from "../../lib/tutor-context-usage";
import { TutorBranchBar, TutorForkDialog, TutorMessageForkActions } from "./TutorBranches";
import { branchFetch, branchPath, isBranchId, newBranchOperation, type Branch, type ForkAnchor } from "../../lib/session-branches";

interface ReplyMetrics {
  elapsed_ms: number;
  first_visible_ms: number | null;
  first_visible_mode: "model_stream" | "buffered" | null;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  llm_calls: number;
  usage_reported_calls: number | null;
  cache_read_input_tokens: number | null;
  cache_write_input_tokens: number | null;
  other_input_tokens: number | null;
}

type ReplyProcessState = "running" | "complete" | "stopped" | "error";

interface Message {
  id: string;
  speechId?: string;
  role: "user" | "assistant" | "divider";
  content: string;
  timestamp: string;
  planProposal?: TaskPlan;
  planConfirmed?: boolean;
  planError?: string;
  suggestedReplies?: string[];
  metrics?: ReplyMetrics;
  process?: ReplyProcessState;
  webSearch?: ReplySearchReport;
  loadedHistory?: boolean;
  contextUsage?: TutorContextUsage;
  savedId?: string;
}

interface OutletContext {
  setIsPanelOpen: (open: boolean) => void;
}

interface HistorySession {
  session_id: string;
  task_id: string;
  topic: string;
  last_updated: string;
  message_count: number;
}

interface TaskSessionsResponse {
  task_id: string;
  sessions: HistorySession[];
}

interface SessionMessage {
  message_id: string;
  speech_id?: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  metrics?: ReplyMetrics;
  web_search?: ReplySearchReport;
  context_usage?: TutorContextUsage | null;
}

interface SessionMessagesResponse {
  session_id: string;
  task_id: string;
  topic: string;
  last_updated: string;
  messages: SessionMessage[];
}

interface StreamEvent {
  event: "start" | "delta" | "done" | "error" | "interrupted" | "intent" | "node" | "progress" | "action";
  data: Record<string, any>;
}

interface ChatPayload {
  task_id: string;
  session_id: string;
  message: string;
  topic: string;
  plan_hint: boolean;
  summarize_session: boolean;
  tutor_options?: TutorTurnOptions;
}

const SUMMARY_TRIGGER = "\u751f\u6210\u5b66\u4e60\u603b\u7ed3";

const searchStatus: Record<ReplySearchReport["status"], string> = {
  found: "已联网搜索（Magpie）",
  empty: "联网搜索未找到可引用结果（Magpie）",
  failed: "联网搜索失败（Magpie）",
  cached: "使用了 Magpie 的缓存搜索结果（未重新联网）",
};

function stopReplyMessage(message: Message): Message {
  return { ...message, process: "stopped" };
}

function ReplyStatus({ message, compactSources }: { message: Message; compactSources: boolean }) {
  const observed = message.webSearch && searchStatus[message.webSearch.status];
  const running = message.process === "running" && !message.content && !observed;
  const outcome = message.process === "stopped" ? "已停止生成"
    : message.process === "error" ? "回复未完成" : "";
  const line = [outcome, observed].filter(Boolean).join(" · ") || (running ? "正在生成回复…" : "");
  if (!line) return null;
  return (
    <div className="chat-reply-status" role="status" data-state={message.process || "complete"}>
      {running && <Loader2 size={13} className="chat-reply-spinner" aria-hidden="true" />}
      <span>{line}</span>
      {!compactSources && message.webSearch && message.webSearch.source_count > 0 &&
        <span className="chat-reply-source-count">· {message.webSearch.source_count} 条来源</span>}
    </div>
  );
}

function formatTime(date = new Date()) {
  return date.toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function normalizeReplyMetrics(value: unknown): ReplyMetrics | undefined {
  if (!value || typeof value !== "object") return undefined;
  const raw = value as Record<string, unknown>;
  const numberValue = (key: string) => {
    const parsed = Number(raw[key]);
    return Number.isFinite(parsed) ? Math.max(0, Math.round(parsed)) : 0;
  };
  const count = (key: string) => typeof raw[key] === "number" && Number.isFinite(raw[key]) && raw[key] >= 0 ? Math.round(raw[key]) : null;
  const tokenCount = (key: string) => raw.usage_reported_calls == null && raw[key] === 0 && numberValue("llm_calls") > 0 ? null : count(key);
  return {
    elapsed_ms: numberValue("elapsed_ms"),
    first_visible_ms: count("first_visible_ms"),
    first_visible_mode: raw.first_visible_mode === "model_stream" || raw.first_visible_mode === "buffered" ? raw.first_visible_mode : null,
    input_tokens: tokenCount("input_tokens"),
    output_tokens: tokenCount("output_tokens"),
    total_tokens: tokenCount("total_tokens"),
    llm_calls: numberValue("llm_calls"),
    usage_reported_calls: count("usage_reported_calls"),
    cache_read_input_tokens: count("cache_read_input_tokens"),
    cache_write_input_tokens: count("cache_write_input_tokens"),
    other_input_tokens: count("other_input_tokens"),
  };
}

function formatElapsed(elapsedMs: number) {
  if (elapsedMs < 1000) return `${elapsedMs} ms`;
  const seconds = elapsedMs / 1000;
  return `${seconds < 10 ? seconds.toFixed(1) : seconds.toFixed(0)} 秒`;
}

function formatTokens(tokens: number | null) {
  return tokens == null ? "未报告" : tokens.toLocaleString("zh-CN");
}

function makeMessage(role: Message["role"], content: string): Message {
  return {
    id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    role,
    content,
    timestamp: formatTime(),
  };
}

function createChatSessionId(taskId: string): string {
  const now = new Date();
  const pad = (value: number) => String(value).padStart(2, "0");
  const date = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}`;
  const time = `${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  return `${taskId}__${date}__${time}`;
}

export function TutorSession({ readOnly = false }: { readOnly?: boolean }) {
  const { taskId, goalId } = useParams<{ taskId: string; goalId: string }>();
  // 同一路由切换目标时，卸载旧会话并中止其在途请求，隔离输入框、草案及笔记状态。
  return <TutorConversation key={goalId || taskId} readOnly={readOnly} />;
}

function TutorConversation({ readOnly }: { readOnly: boolean }) {
  const composerHintId = useId();
  const { taskId, goalId } = useParams<{ taskId: string; goalId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const modeParams = new URLSearchParams(location.search);
  const knowledgeMode = !!goalId && !readOnly && modeParams.get("knowledge") === "1";
  const branchParam = modeParams.get("branch");
  const branchThread = !!goalId && !readOnly && !knowledgeMode && branchParam !== null;
  const explicitSession = !branchThread && !knowledgeMode && goalId ? modeParams.get("session") : null;
  const threadKey = branchThread ? `branch:${branchParam}` : `main:${explicitSession || "latest"}`;
  const knowledgeScope: KnowledgeScope = {
    question_id: modeParams.get("question_id") || undefined,
    snapshot_id: modeParams.get("snapshot_id") || undefined,
    dimension: modeParams.get("dimension") || undefined,
    source_file: modeParams.get("source_file") || modeParams.get("source") || undefined,
  };
  const knowledge = useTutorKnowledge(knowledgeMode, goalId || "");
  const queryClient = useQueryClient();
  const routeTaskId = goalId || taskId;
  const rawTaskId = routeTaskId ? (routeTaskId.startsWith("task_") ? routeTaskId.slice(5) : routeTaskId) : "";
  const currentTaskId = goalId
    ? goalId
    : taskId
      ? (taskId.startsWith("task_") ? taskId : `task_${taskId}`)
      : "task_default";
  const { data: goal } = useGoal(currentTaskId === "task_default" ? undefined : currentTaskId);
  const context = useOutletContext<OutletContext>();
  const [messages, setMessages] = useState<Message[]>([]);
  // Do not reach past the previous reply to an older measured one; an
  // unsupported, interrupted or old turn is explicitly unknown.
  const previousUsage = [...messages].reverse().find(
    (message) => message.role === "assistant" && message.process !== "running",
  )?.contextUsage;
  const [inputText, setInputText] = useState("");
  const [branch, setBranch] = useState<Branch>();
  const [forkAnchor, setForkAnchor] = useState<ForkAnchor>();
  const [searchPublic, setSearchPublic] = useState(false);
  const pendingBranchOperation = useRef<{ key: string; id: string } | undefined>(undefined);
  const branchDrafts = useRef(new Map<string, string>());
  const [branchesAvailable, setBranchesAvailable] = useState(false);
  const searchAllowed = branch && !branch.archived && (!branch.next_is_first || branch.mode === "rebuild");
  const fixedRetryDraft = !!branch?.next_is_first && branch.mode === "retry";
  function updateInputDraft(value: string) {
    branchDrafts.current.set(threadKey, value);
    setInputText(value);
  }
  const [isSending, setIsSending] = useState(false);
  const turnControl = useTutorTurnOptions(!readOnly && !knowledgeMode);
  const [isSummarizing, setIsSummarizing] = useState(false);
  const [isLoadingHistory, setIsLoadingHistory] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const speech = useTutorSpeech(currentTaskId, activeSessionId);
  const [confirmingPlanId, setConfirmingPlanId] = useState<string | null>(null);
  const [taskTitleDisplay, setTaskTitleDisplay] = useState("学习任务");
  const [isStopping, setIsStopping] = useState(false);
  const [showAcceptNoteButton, setShowAcceptNoteButton] = useState(false);
  const [isAcceptingNote, setIsAcceptingNote] = useState(false);
  const [latestSummary, setLatestSummary] = useState("");
  const [draftTask, setDraftTask] = useState<{ id: string; title: string; icon: string } | null>(() =>
    loadDraftTask()
  );
  const [planStatus, setPlanStatus] = useState<string | null>(null);
  const activeAssistantIdRef = useRef<string | null>(null);
  const activeSessionIdRef = useRef<string | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const isComposingRef = useRef(false);
  const compositionEndedAtRef = useRef(0);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const voice = useTutorDictation(activeSessionId, (text) => {
    setInputText((draft) => draft + (draft && !/\s$/.test(draft) ? " " : "") + text);
    inputRef.current?.focus();
  });
  const [isGeneratingGoalPlan, setIsGeneratingGoalPlan] = useState(false);
  const feedRef = useRef<HTMLDivElement>(null);
  const followReply = useRef(true);

  // 计划任务可以带入问题，但由用户决定是否发送。
  useEffect(() => {
    const prompt = location.state?.prompt;
    if (knowledgeMode) {
      const query = new URLSearchParams(location.search).get("q");
      if (query) knowledge.setDraft(query.slice(0, 4000));
      else if (knowledgeScope.question_id) knowledge.setDraft((current) => current || "请讲解这道题。");
      return;
    }
    if (branchThread || readOnly || typeof prompt !== "string" || !prompt.trim()) return;
    setInputText(prompt);
    inputRef.current?.focus();
  }, [location.key, location.state, readOnly, knowledgeMode, branchThread]);

  useLayoutEffect(() => {
    const feed = feedRef.current;
    if (feed && followReply.current && !readOnly) feed.scrollTop = feed.scrollHeight;
  }, [messages, readOnly, showAcceptNoteButton, knowledgeMode, knowledge.replies, knowledge.stage]);

  useEffect(() => {
    activeSessionIdRef.current = activeSessionId;
  }, [activeSessionId]);

  useEffect(() => () => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
  }, []);

  const updateAssistantMessage = (
    assistantId: string,
    updater: (message: Message) => Message,
  ) => {
    setMessages((prev) =>
      prev.map((message) =>
        message.id === assistantId ? updater(message) : message
      )
    );
  };

  function openThread(kind: "branch" | "session", id: string) {
    if (isSending || isGeneratingGoalPlan || voice.busy) return;
    branchDrafts.current.set(threadKey, inputText);
    if (!branchThread && activeSessionIdRef.current) {
      branchDrafts.current.set(`main:${activeSessionIdRef.current}`, inputText);
    }
    speech.stop();
    setForkAnchor(undefined);
    navigate({ pathname: location.pathname, search: "?" + new URLSearchParams({ [kind]: id }).toString() });
  }

  const acceptSessionId = (sessionId: string, assistantId: string) => {
    if (sessionId === activeSessionIdRef.current) return;
    // 普通提问跨日时后端会另开会话。保留本轮提问和回复，使屏幕与总结范围一致。
    setMessages((previous) => {
      const replyIndex = previous.findIndex((item) => item.id === assistantId);
      if (replyIndex < 2) return previous;
      return [
        makeMessage("divider", "已开启新会话，之前的对话可在历史记录中查看"),
        ...previous.slice(replyIndex - 1),
      ];
    });
    setShowAcceptNoteButton(false);
    setLatestSummary("");
    activeSessionIdRef.current = sessionId;
    setActiveSessionId(sessionId);
  };

  const readStreamResponse = async (
    response: Response,
    assistantId: string,
    signal: AbortSignal,
  ): Promise<{ replyText?: string; isConcluded?: boolean; planProposal?: TaskPlan | null; planStatus?: string | null; suggestedReplies?: string[]; metrics?: ReplyMetrics; userSavedId?: string; assistantSavedId?: string; branchRevision?: string }> => {
    const reader = response.body?.getReader();
    if (!reader) {
      throw new Error("流式响应不可读");
    }

    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let replyText = "";
    let finalConcluded = false;
    let finalPlan: TaskPlan | null = null;
    let finalPlanStatus: string | null | undefined;
    let finalSuggestedReplies: string[] | undefined;
    let finalMetrics: ReplyMetrics | undefined;
    let userSavedId: string | undefined;
    let assistantSavedId: string | undefined;
    let branchRevision: string | undefined;
    let interrupted = false;
    let receivedDone = false;

    while (true) {
      if (signal.aborted) {
        await reader.cancel().catch(() => undefined);
        throw new DOMException("The operation was aborted", "AbortError");
      }
      const { value, done } = await reader.read();
      if (signal.aborted) {
        await reader.cancel().catch(() => undefined);
        throw new DOMException("The operation was aborted", "AbortError");
      }
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let idx = buffer.indexOf("\n");
      while (idx >= 0) {
        const line = buffer.slice(0, idx).trim();
        buffer = buffer.slice(idx + 1);
        if (line) {
          const evt = JSON.parse(line) as StreamEvent;
          if (evt.event === "start") {
            if (evt.data?.session_id) {
              acceptSessionId(String(evt.data.session_id), assistantId);
            }
          } else if (evt.event === "action" && evt.data?.action === "web_search") {
            const webSearch = observedWebSearch(evt.data.report);
            if (webSearch) updateAssistantMessage(assistantId, (message) => ({ ...message, webSearch }));
          } else if (evt.event === "delta") {
            const delta = String(evt.data?.text ?? "");
            if (delta) {
              replyText += delta;
              updateAssistantMessage(assistantId, (message) => ({
                ...message,
                content: message.content + delta,
              }));
            }
          } else if (evt.event === "interrupted") {
            interrupted = true;
            updateAssistantMessage(assistantId, stopReplyMessage);
          } else if (evt.event === "done") {
            receivedDone = true;
            userSavedId = evt.data?.user_message_id;
            assistantSavedId = evt.data?.assistant_message_id;
            branchRevision = evt.data?.branch_revision;
            if (evt.data?.session_id) {
              acceptSessionId(String(evt.data.session_id), assistantId);
            }
            finalConcluded = Boolean(evt.data?.is_concluded);
            if (evt.data?.plan_proposal) {
              finalPlan = evt.data.plan_proposal as TaskPlan;
            }
            if (typeof evt.data?.plan_status !== "undefined") {
              finalPlanStatus = evt.data.plan_status as string | null;
            }
            if (Array.isArray(evt.data?.suggested_replies)) {
              finalSuggestedReplies = evt.data.suggested_replies.map((item: any) => String(item));
            }
            finalMetrics = normalizeReplyMetrics(evt.data?.metrics);
            updateAssistantMessage(assistantId, (message) => ({
              ...message,
              metrics: finalMetrics ?? message.metrics,
              speechId: evt.data?.speech_id,
              process: "complete",
              webSearch: observedWebSearch(evt.data?.web_search) ?? message.webSearch,
              contextUsage: readTutorContextUsage(evt.data?.context_usage),
            }));
          } else if (evt.event === "error") {
            const err = evt.data?.message || "流式响应失败";
            throw new Error(String(err));
          }
        }
        idx = buffer.indexOf("\n");
      }
    }

    // 如果被中断，不要返回正常的完成状态
    if (interrupted) {
      return { isConcluded: false, planProposal: null };
    }
    if (!receivedDone) {
      throw new Error("流式响应提前结束");
    }

    return { replyText, isConcluded: finalConcluded, planProposal: finalPlan, planStatus: finalPlanStatus, suggestedReplies: finalSuggestedReplies, metrics: finalMetrics, userSavedId, assistantSavedId, branchRevision };
  };

  const sendPlainMessage = async (
    payload: ChatPayload,
    assistantId: string,
    signal: AbortSignal,
  ) => {
    const response = await fetch(`${API_BASE_URL}/chat`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
      signal,
    });

    const data = await response.json();
    if (!response.ok) {
      const detail = data?.detail || `请求失败（${response.status}）`;
      throw new Error(detail);
    }

    const replyText = data?.reply || "抱歉，我暂时没有生成有效回复。";

    if (data?.session_id) {
      acceptSessionId(data.session_id, assistantId);
    }
    if (typeof data?.plan_status !== "undefined") {
      setPlanStatus(data.plan_status ?? null);
    }
    const suggestedReplies = Array.isArray(data?.suggested_replies)
      ? data.suggested_replies.map((item: any) => String(item))
      : undefined;
    const metrics = normalizeReplyMetrics(data?.metrics);
    updateAssistantMessage(assistantId, (message) => ({
      ...message,
      content: replyText,
      speechId: data?.speech_id,
      planProposal: data?.plan_proposal
        ? data.plan_proposal as TaskPlan
        : message.planProposal,
      suggestedReplies: suggestedReplies ?? message.suggestedReplies,
      metrics: metrics ?? message.metrics,
      process: "complete",
      webSearch: observedWebSearch(data?.web_search),
      contextUsage: readTutorContextUsage(data?.context_usage),
    }));

    if ((data?.is_concluded || payload.summarize_session) && data?.reply) {
      setLatestSummary(replyText);
      setShowAcceptNoteButton(true);
    }
    return replyText;
  };

  // Provide default values if context is undefined
  const setIsPanelOpen = context?.setIsPanelOpen ?? (() => {});

  const isDraftTask = Boolean(draftTask && currentTaskId === draftTask.id);
  const isPlanActive = Boolean(
    planStatus && ["await_confirm", "await_plan_confirm", "await_exit_confirm", "collecting"].includes(planStatus)
  );
  const isPlanPaused = planStatus === "paused";
  const currentDate = new Date().toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "long",
    day: "numeric",
    weekday: "long",
  });
  useEffect(() => {
    if (goalId) rememberActiveGoal(goalId);
  }, [goalId]);
  useEffect(() => {
    let cancelled = false;
    const fallbackTitle = knowledgeMode ? "AI 导师" : taskId ? "学习任务" : "欢迎使用 InterviewTutor";
    if (knowledgeMode && !goal) {
      setTaskTitleDisplay(fallbackTitle);
      return;
    }

    if (goal) {
      setTaskTitleDisplay(goal.title);
      return () => {
        cancelled = true;
      };
    }

    if (isDraftTask) {
      setTaskTitleDisplay(draftTask?.title || "新的学习");
      return () => {
        cancelled = true;
      };
    }

    const loadTaskTitle = async () => {
      try {
        const response = await fetch(`${API_BASE_URL}/notes/task?task_id=${currentTaskId}`);
        if (!response.ok) {
          throw new Error("failed");
        }
        const data = await response.json();
        const resolved = data?.taskTitle || fallbackTitle;
        if (!cancelled) {
          setTaskTitleDisplay(resolved);
        }
      } catch {
        if (!cancelled) {
          setTaskTitleDisplay(fallbackTitle);
        }
      }
    };

    void loadTaskTitle();
    return () => {
      cancelled = true;
    };
  }, [currentTaskId, rawTaskId, taskId, goal, knowledgeMode]);
  useEffect(() => {
    if (knowledgeMode) { setIsLoadingHistory(false); return; }
    let isCancelled = false;
    const controller = new AbortController();

    const loadHistory = async () => {
      setIsLoadingHistory(true);
      setErrorText(null);
      setSearchPublic(false);
      setBranch(undefined);
      setPlanStatus(null);
      setShowAcceptNoteButton(false);
      setLatestSummary("");
      setMessages([]);
      activeSessionIdRef.current = null;
      setActiveSessionId(null);
      if (branchThread || explicitSession) setInputText(branchDrafts.current.get(threadKey) || "");
      pendingBranchOperation.current = undefined;

      if (isDraftTask) {
        setActiveSessionId(null);
        setPlanStatus(null);
        setMessages([]);
        setIsLoadingHistory(false);
        return;
      }

      try {
        if (branchThread) {
          if (!isBranchId(branchParam)) throw new Error("分支链接无效。");
          const result = await branchFetch<Branch>(branchPath(currentTaskId, branchParam), { signal: controller.signal });
          if (result.task_id !== currentTaskId || result.branch_id !== branchParam) throw new Error("分支不属于当前目标。");
          if (isCancelled) return;
          setBranch(result);
          const persisted = branchDrafts.current.get(threadKey) ?? result.draft;
          setInputText(result.next_is_first && result.mode === "retry" ? result.draft : persisted);
          activeSessionIdRef.current = result.branch_id;
          setActiveSessionId(result.branch_id);
          setMessages(result.messages.map((item) => ({
            id: item.message_id, savedId: item.message_id, role: item.role, content: item.content,
            timestamp: item.timestamp ? item.timestamp.slice(11, 16) : formatTime(),
            metrics: normalizeReplyMetrics(item.metrics),
            contextUsage: item.role === "assistant" ? readTutorContextUsage(item.context_usage) : undefined,
            webSearch: item.role === "assistant" ? observedWebSearch(item.web_search) : undefined,
          })));
          return;
        }

        const sessionsResp = await fetch(`${API_BASE_URL}/history/tasks/${encodeURIComponent(currentTaskId)}/sessions`,
          { signal: controller.signal });
        if (!sessionsResp.ok) {
          throw new Error(`读取任务会话失败（${sessionsResp.status}）`);
        }

        const sessionsData: TaskSessionsResponse = await sessionsResp.json();
        const latestSession = explicitSession ? sessionsData.sessions?.find((session) => session.session_id === explicitSession)
          : sessionsData.sessions?.[0];
        if (explicitSession && !latestSession) throw new Error("没有找到当前目标中的来源会话。");

        if (!latestSession) {
          if (!isCancelled) {
            setActiveSessionId(null);
            setMessages([]);
          }
          return;
        }

        const messageResp = await fetch(`${API_BASE_URL}/history/sessions/${encodeURIComponent(latestSession.session_id)}/messages`,
          { signal: controller.signal });
        if (!messageResp.ok) {
          throw new Error(`读取会话消息失败（${messageResp.status}）`);
        }

        const messageData: SessionMessagesResponse = await messageResp.json();
        if (
          messageData.session_id !== latestSession.session_id ||
          (messageData.task_id && messageData.task_id !== currentTaskId)
        ) {
          throw new Error("会话不属于当前任务，请重新加载");
        }
        const historyMessages: Message[] = (messageData.messages || []).map((item) => ({
          id: item.message_id || `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
          role: item.role,
          content: item.content,
          speechId: item.speech_id,
          timestamp: item.timestamp ? item.timestamp.slice(11, 16) : formatTime(),
          metrics: normalizeReplyMetrics(item.metrics),
          webSearch: item.role === "assistant" ? observedWebSearch(item.web_search) : undefined,
          loadedHistory: true,
          contextUsage: item.role === "assistant" ? readTutorContextUsage(item.context_usage) : undefined,
          savedId: item.message_id,
        }));

        let draftPlan: TaskPlan | null = null;
        try {
          const planResp = await fetch(`${API_BASE_URL}/notes/task?task_id=${encodeURIComponent(currentTaskId)}`,
            { signal: controller.signal });
          if (planResp.ok && !isCancelled) {
            const planData = await planResp.json();
            if (planData?.draft_plan && typeof planData.draft_plan === "object") {
              draftPlan = planData.draft_plan as TaskPlan;
            }
            if (typeof planData?._plan_session?.status !== "undefined") {
              setPlanStatus(planData._plan_session.status as string);
            } else {
              setPlanStatus(null);
            }
          }
        } catch {
          draftPlan = null;
          if (!isCancelled) setPlanStatus(null);
        }

        if (!readOnly && draftPlan && historyMessages.length > 0) {
          const revIdx = [...historyMessages].reverse().findIndex((msg) => msg.role === "assistant");
          if (revIdx >= 0) {
            const idx = historyMessages.length - 1 - revIdx;
            if (!historyMessages[idx].planProposal) {
              historyMessages[idx] = { ...historyMessages[idx], planProposal: draftPlan };
            }
          } else {
            const draftMsg = makeMessage("assistant", "学习计划已加载，继续调整即可。");
            draftMsg.planProposal = draftPlan;
            historyMessages.push(draftMsg);
          }
        } else if (!readOnly && draftPlan && historyMessages.length === 0) {
          const draftMsg = makeMessage("assistant", "学习计划已加载，继续调整即可。");
          draftMsg.planProposal = draftPlan;
          historyMessages.push(draftMsg);
        }


        if (!isCancelled) {
          setActiveSessionId(messageData.session_id);
          setMessages(
            historyMessages.length > 0
              ? historyMessages
              : []
          );
        }
      } catch (error) {
        if (!isCancelled) {
          const message = error instanceof Error ? error.message : "读取历史失败";
          setErrorText(message);
          setActiveSessionId(null);
          setMessages([]);
        }
      } finally {
        if (!isCancelled) {
          setIsLoadingHistory(false);
        }
      }
    };

    void loadHistory();
    return () => {
      isCancelled = true;
      controller.abort();
      abortControllerRef.current?.abort();
      abortControllerRef.current = null;
      activeAssistantIdRef.current = null;
      setIsSending(false);
    };
  }, [currentTaskId, readOnly, knowledgeMode, branchThread, branchParam, explicitSession, threadKey]);

  useEffect(() => {
    return () => {
      const draft = loadDraftTask();
      if (draft && draft.id === currentTaskId) {
        clearDraftTask();
      }
    };
  }, [currentTaskId]);

  const ensureDraftTaskCreated = async () => {
    const draft = loadDraftTask();
    if (!draft || draft.id !== currentTaskId) return;
    try {
      const response = await fetch(`${API_BASE_URL}/tasks`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          task_id: draft.id,
          title: draft.title || "新的学习",
          icon: draft.icon || "✨",
          status: "active",
        }),
      });
      if (response.ok) {
        clearDraftTask();
        setDraftTask(null);
        await queryClient.invalidateQueries({ queryKey: goalKeys.tasks });
      }
    } catch {
      // ignore creation failures
    }
  };

  function editKnowledgeMode(next: boolean, clear = false) {
    const search = new URLSearchParams(location.search);
    if (next) search.set("knowledge", "1"); else search.delete("knowledge");
    if (!next || clear) {
      for (const key of ["q", "question_id", "snapshot_id", "dimension", "source", "source_file"]) search.delete(key);
    }
    if (next) speech.stop();
    navigate({ pathname: location.pathname, search: search.toString() ? "?" + search : "", hash: location.hash },
      { replace: true, state: next ? location.state : null });
    inputRef.current?.focus();
  }
  const sendCurrent = () => {
    if (knowledgeMode) {
      followReply.current = true;
      void knowledge.send(knowledgeScope);
    } else void sendMessage();
  };

  async function addSavedForkAnchors(sessionId: string, user: Message, assistantId: string, reply?: string) {
    if (!goalId || !sessionId || !reply) return;
    try {
      const history = await branchFetch<SessionMessagesResponse>(`${API_BASE_URL}/history/sessions/${encodeURIComponent(sessionId)}/messages`);
      if (activeSessionIdRef.current !== sessionId || history.session_id !== sessionId || history.task_id !== currentTaskId) return;
      const [storedUser, storedReply] = history.messages.slice(-2);
      if (storedUser?.role !== "user" || storedReply?.role !== "assistant" ||
        storedUser.content !== user.content || storedReply.content !== reply) return;
      setMessages((rows) => rows.map((row) =>
        row.id === user.id ? { ...row, savedId: storedUser.message_id } :
        row.id === assistantId ? { ...row, savedId: storedReply.message_id } : row));
    } catch { /* Stable rows remain available after a history refresh. */ }
  }

  const sendMessage = async (text?: string) => {
    if (voice.busy) return;
    const activeBranch = branchThread ? branch : undefined;
    const messageText = activeBranch && fixedRetryDraft ? activeBranch.draft : text !== undefined ? text : inputText.trim();
    if (branchThread && (!activeBranch || activeBranch.archived || text !== undefined)) return;
    if (knowledgeMode || readOnly || !messageText.trim() || isSending || isGeneratingGoalPlan || isLoadingHistory) return;
    followReply.current = true;

    if (isDraftTask) {
      await ensureDraftTaskCreated();
    }

    const assistantId = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const userMessage = makeMessage("user", messageText);
    activeAssistantIdRef.current = assistantId;
    const requestSessionId = activeSessionIdRef.current || activeSessionId || createChatSessionId(currentTaskId);
    activeSessionIdRef.current = requestSessionId;
    setActiveSessionId(requestSessionId);

    setErrorText(null);
    setMessages((prev) => [
      ...prev,
      userMessage,
      {
        id: assistantId,
        role: "assistant",
        content: "",
        timestamp: formatTime(),
        process: "running",
      },
    ]);
    updateInputDraft("");
    setIsSending(true);

    // 创建 AbortController 用于取消请求
    const controller = new AbortController();
    abortControllerRef.current = controller;

    const payload: ChatPayload = {
      task_id: currentTaskId,
      session_id: requestSessionId,
      tutor_options: messageText === SUMMARY_TRIGGER ? undefined : turnControl.request,
      message: messageText,
      topic: taskTitleDisplay,
      plan_hint: false,
      summarize_session: messageText === SUMMARY_TRIGGER,
    };
    if (payload.summarize_session) {
      setShowAcceptNoteButton(false);
      setLatestSummary("");
    }

    const selectedSearch = !!(activeBranch && searchAllowed && searchPublic);
    let branchOperationId: string | undefined;
    if (activeBranch) {
      const key = JSON.stringify([activeBranch.branch_id, messageText, selectedSearch, turnControl.request]);
      if (pendingBranchOperation.current?.key !== key) pendingBranchOperation.current = { key, id: newBranchOperation() };
      branchOperationId = pendingBranchOperation.current.id;
    }
    try {
      if (!activeBranch && !ENABLE_STREAMING) {
        const reply = await sendPlainMessage(payload, assistantId, controller.signal);
        void addSavedForkAnchors(activeSessionIdRef.current || requestSessionId, userMessage, assistantId, reply);
        return;
      }

      const streamUrl = activeBranch ? `${API_BASE_URL}/chat/branches/${encodeURIComponent(activeBranch.branch_id)}/stream` :
        `${API_BASE_URL}/chat/stream`;
      const streamBody = activeBranch ? {
        task_id: currentTaskId, revision: activeBranch.revision, message: messageText,
        operation_id: branchOperationId, tutor_options: turnControl.request, search_public: selectedSearch,
      } : payload;
      const response = await fetch(streamUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(streamBody),
        signal: controller.signal,
      });

      // 只在服务端明确不支持流式接口时降级。断流或网络错误时，该轮可能已经保存。
      if (!activeBranch && [404, 405, 501].includes(response.status)) {
        const reply = await sendPlainMessage(payload, assistantId, controller.signal);
        void addSavedForkAnchors(activeSessionIdRef.current || requestSessionId, userMessage, assistantId, reply);
        return;
      }
      if (!response.ok) {
        const data = await response.json().catch(() => null);
        if (response.status === 409 && payload.tutor_options) {
          turnControl.refresh(true);
          setMessages((previous) => previous.filter((m) => m.id !== assistantId && m.id !== userMessage.id));
          setInputText((current) => current || messageText);
          setErrorText(typeof data?.detail === "string" ? data.detail : "本轮选项变更，请重新选择。");
          return;
        }
        throw new Error(typeof data?.detail === "string" ? data.detail : `请求失败（${response.status}）`);
      }

      const streamResult = await readStreamResponse(response, assistantId, controller.signal);
      if (activeBranch) {
        if (!streamResult.branchRevision || !streamResult.userSavedId || !streamResult.assistantSavedId) {
          throw new Error("没有确认保存分支，请重试或重新打开分支查看。");
        }
        const { branchRevision, userSavedId, assistantSavedId } = streamResult;
        setBranch((current) => current?.branch_id === activeBranch.branch_id
          ? { ...current, revision: branchRevision, draft: "", next_is_first: false } : current);
        setMessages((rows) => rows.map((row) => row.id === userMessage.id ? { ...row, savedId: userSavedId } :
          row.id === assistantId ? { ...row, savedId: assistantSavedId } : row));
        pendingBranchOperation.current = undefined;
        setSearchPublic(false);
      } else {
        void addSavedForkAnchors(activeSessionIdRef.current || requestSessionId, userMessage, assistantId, streamResult.replyText);
      }
      if (typeof streamResult.planStatus !== "undefined") {
        setPlanStatus(streamResult.planStatus ?? null);
      }
      updateAssistantMessage(assistantId, (message) => ({
        ...message,
        planProposal: streamResult.planProposal ?? message.planProposal,
        suggestedReplies:
          streamResult.suggestedReplies && streamResult.suggestedReplies.length > 0
            ? streamResult.suggestedReplies
            : message.suggestedReplies,
        metrics: streamResult.metrics ?? message.metrics,
      }));
      if ((streamResult.isConcluded || payload.summarize_session) && streamResult.replyText) {
        setLatestSummary(streamResult.replyText);
        setShowAcceptNoteButton(true);
      }
    } catch (error) {
      if (activeBranch) {
        if (activeSessionIdRef.current === activeBranch.branch_id) {
          setMessages((rows) => rows.filter((row) => row.id !== userMessage.id && row.id !== assistantId));
          updateInputDraft(messageText);
          if (!controller.signal.aborted) setErrorText(error instanceof Error ? error.message : "分支中断，请重试。");
        }
        return;
      }
      if (controller.signal.aborted) {
        updateAssistantMessage(assistantId, stopReplyMessage);
        return;
      }
      setErrorText(error instanceof Error ? error.message : "网络异常，请检查连接。");
      updateAssistantMessage(assistantId, (message) => ({
        ...message,
        content: message.content || "未收到回复，请先查看历史记录，确认是否需要重新发送。",
        process: "error",
      }));
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
      if (activeAssistantIdRef.current === assistantId) {
        setIsSending(false);
        if (messageText === SUMMARY_TRIGGER) setIsSummarizing(false);
        activeAssistantIdRef.current = null;
      }

      if (!activeBranch) await queryClient.invalidateQueries({ queryKey: goalKeys.timeline(currentTaskId) });
    }
  };

  useEffect(() => {
    const handleRequestPlan = (event: Event) => {
      const detail = (event as CustomEvent).detail as { taskId?: string } | undefined;
      if (detail?.taskId && detail.taskId !== currentTaskId) {
        return;
      }
      if (isSending || branchThread) return;
      void sendMessage("帮我生成一份学习计划。");
    };
    window.addEventListener(EVENT_REQUEST_PLAN, handleRequestPlan);
    return () => {
      window.removeEventListener(EVENT_REQUEST_PLAN, handleRequestPlan);
    };
  }, [currentTaskId, isSending, isGeneratingGoalPlan, isLoadingHistory, knowledgeMode, branchThread]);
  const handleStopGeneration = async () => {
    if (isStopping) return;
    const controller = abortControllerRef.current;
    if (!controller && !isSending) return;

    setIsStopping(true);

    const assistantId = activeAssistantIdRef.current;
    if (assistantId) {
      updateAssistantMessage(assistantId, stopReplyMessage);
      activeAssistantIdRef.current = null;
    }

    controller?.abort();
    abortControllerRef.current = null;
    setIsSummarizing(false);

    const sessionId = activeSessionIdRef.current || activeSessionId;
    if (sessionId && !branchThread) {
      const interruptController = new AbortController();
      const timeoutId = window.setTimeout(() => interruptController.abort(), 1500);
      try {
        await fetch(`${API_BASE_URL}/chat/interrupt`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            session_id: sessionId,
          }),
          signal: interruptController.signal,
        });
      } catch (error) {
        if (!(error instanceof DOMException && error.name === "AbortError")) {
          console.error("中断请求失败:", error);
        }
      } finally {
        window.clearTimeout(timeoutId);
      }
    }

    setIsStopping(false);
    setIsSending(false);
    window.requestAnimationFrame(() => inputRef.current?.focus());
  };

  const handleEndSession = async () => {
    if (isSummarizing || !activeSessionId) return;
    setMessages((prev) => [...prev, makeMessage("divider", SUMMARY_TRIGGER)]);

    setIsSummarizing(true);
    setShowAcceptNoteButton(false); // 重置按钮状态
    await sendMessage(SUMMARY_TRIGGER);
  };

  const handleAcceptNoteUpdate = async () => {
    setIsAcceptingNote(true);
    setShowAcceptNoteButton(false);
    try {
      if (!latestSummary.trim()) {
        throw new Error("Summary content is empty");
      }
      const taskSummaryResp = await fetch(`${API_BASE_URL}/notes/task`, {
        method: "PUT",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          task_id: currentTaskId,
          content: latestSummary,
        }),
      });

      if (!taskSummaryResp.ok) {
        throw new Error(`Failed to update task note: ${taskSummaryResp.status}`);
      }

      await queryClient.invalidateQueries({ queryKey: goalKeys.plan(currentTaskId) });

      if (planStatus && ["await_confirm", "await_plan_confirm", "await_exit_confirm", "collecting", "paused"].includes(planStatus)) {
        await applyPlanSessionAction("exit");
        setPlanStatus(null);
      }

      // 显示成功提示
      const successMessage: Message = {
        id: `${Date.now()}-note-accepted`,
        role: "assistant",
        content: "✅ 已将任务学习总结更新到任务笔记。点击「任务笔记」查看。",
        timestamp: formatTime(),
      };
      setMessages((prev) => [...prev, successMessage]);
    } catch (error) {
      const message = error instanceof Error ? error.message : "更新失败";
      const errorMessage: Message = {
        id: `${Date.now()}-note-error`,
        role: "assistant",
        content: `❌ 更新笔记失败：${message}`,
        timestamp: formatTime(),
      };
      setMessages((prev) => [...prev, errorMessage]);
      setShowAcceptNoteButton(true);
    } finally {
      setIsAcceptingNote(false);
    }
  };

  const confirmPlanUpdate = async (messageId: string, plan: TaskPlan) => {
    setConfirmingPlanId(messageId);
    setMessages((prev) =>
      prev.map((m) => (m.id === messageId ? { ...m, planError: undefined } : m))
    );
    try {
      // 确认学习计划（后端会自动更新任务笔记）
      const response = await fetch(`${API_BASE_URL}/agent/task-plan/confirm`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          task_id: currentTaskId,
          plan,
        }),
      });
      if (!response.ok) {
        throw new Error(`请求失败（${response.status}）`);
      }

      setMessages((prev) =>
        prev.map((m) =>
          m.id === messageId ? { ...m, planConfirmed: true } : m
        )
      );

      await Promise.all([
        queryClient.invalidateQueries({ queryKey: goalKeys.plan(currentTaskId) }),
        queryClient.invalidateQueries({ queryKey: goalKeys.timeline(currentTaskId) }),
      ]);
    } catch (error) {
      const message = error instanceof Error ? error.message : "更新失败";
      setMessages((prev) =>
        prev.map((m) =>
          m.id === messageId ? { ...m, planError: message } : m
        )
      );
    } finally {
      setConfirmingPlanId(null);
    }
  };

  const applyPlanSessionAction = async (action: "resume" | "exit") => {
    try {
      const response = await fetch(`${API_BASE_URL}/agent/task-plan/session`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          task_id: currentTaskId,
          action,
        }),
      });
      if (response.ok) {
        const data = await response.json();
        const status = typeof data?.status === "string" ? data.status : null;
        setPlanStatus(status === "idle" ? null : status);
      }
    } catch {
      // ignore; keep local state unchanged
    }
  };

  const handleResumePlan = async () => {
    setPlanStatus("collecting");
    await applyPlanSessionAction("resume");
    setMessages((prev) => [
      ...prev,
      makeMessage("assistant", "好的，我们继续调整学习计划。请告诉我你想修改哪些内容。"),
    ]);
  };

  const handleExitPlan = async () => {
    setPlanStatus(null);
    await applyPlanSessionAction("exit");
    setMessages((prev) => [
      ...prev,
      makeMessage("assistant", "好的，已结束学习计划规划。如需再规划，随时告诉我。"),
    ]);
  };

  const handleGenerateGoalPlan = async () => {
    if (!goalId || isGeneratingGoalPlan) return;
    setIsGeneratingGoalPlan(true);
    setErrorText(null);
    try {
      const result = await apiSend<{ proposal: TaskPlan }>("/agent/task-plan/propose", "POST", {
        task_id: currentTaskId,
        source: "goal_setup",
      });
      const planMessage = makeMessage(
        "assistant",
        "我已根据岗位、公司、面试日期和当前水平生成一版计划草案。确认后才会写入正式计划。",
      );
      planMessage.planProposal = result.proposal;
      setMessages((prev) => [...prev, planMessage]);
      await queryClient.invalidateQueries({ queryKey: goalKeys.plan(currentTaskId) });
      setIsPanelOpen(true);
    } catch (caught) {
      setErrorText(caught instanceof Error ? caught.message : "生成计划草案失败");
    } finally {
      setIsGeneratingGoalPlan(false);
    }
  };

  return (
    <div className="goal-chat">
      <div className="chat-frame chat-heading">
        <div className="min-w-0">
          <h1>{goal?.target_role || taskTitleDisplay}</h1>
          <div className="chat-subtitle">
            {readOnly && <span className="text-amber-600 dark:text-amber-400">只读</span>}
            {goal?.target_companies?.map((company) => (
              <span key={company}><Building2 size={15} />{company}</span>
            ))}
            {goal?.interview_date && <span><CalendarDays size={15} />{goal.interview_date}</span>}
            {!goal?.target_companies?.length && !goal?.interview_date && <span>{currentDate}</span>}
          </div>
        </div>
        {!readOnly && !knowledgeMode && !branchThread && (
          <div className="chat-actions">
            <Link to={`/goals/${currentTaskId}/notes`} aria-label="任务笔记" title="任务笔记">
              <BookOpen size={16} /><span>任务笔记</span>
            </Link>
            <button
              onClick={handleEndSession}
              disabled={!activeSessionId || isSummarizing || isSending || isLoadingHistory || isGeneratingGoalPlan}
              aria-label="总结本次学习"
              title="总结本次学习"
            >
              {isSummarizing ? <Loader2 size={16} className="animate-spin" /> : <CheckCircle size={16} />}
              <span>总结本次学习</span>
            </button>
          </div>
        )}
      </div>

      <div
        className="chat-feed"
        ref={feedRef}
        onScroll={(event) => {
          const feed = event.currentTarget;
          followReply.current = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 56;
        }}
      >
        <div className="chat-frame">
          {goalId && !readOnly && !knowledgeMode && <TutorBranchBar branch={branch} taskId={currentTaskId}
            busy={isSending || isGeneratingGoalPlan || voice.busy}
            onOpen={(id) => openThread("branch", id)} onOriginal={(id) => openThread("session", id)}
            onUpdate={setBranch} onAvailability={setBranchesAvailable} />}
          {branchThread && !branch && errorText && <button type="button"
            className="tutor-branch-exit" onClick={() => navigate({ pathname: location.pathname, search: "" })}>返回导师会话</button>}
          {knowledgeMode ? (
            <TutorKnowledgeFeed goalId={goalId!} replies={knowledge.replies} stage={knowledge.stage} error={knowledge.error} />
          ) : <>
          {!isLoadingHistory && !errorText && messages.length === 0 && !readOnly && !branchThread && (
            <section className="chat-welcome">
              <div className="chat-emblem"><Sparkles size={24} /></div>
              <h2>今天想怎么准备面试？</h2>
              <p>选择一项训练，或告诉我你在准备中遇到的具体问题。</p>
              <button onClick={() => void handleGenerateGoalPlan()} disabled={isGeneratingGoalPlan}>
                {isGeneratingGoalPlan ? <Loader2 className="animate-spin" /> : <CalendarDays />}
                {isGeneratingGoalPlan ? "正在生成计划草案…" : "生成学习计划"}
                <ChevronRight />
              </button>
              <button onClick={() => navigate(`/goals/${currentTaskId}/diagnostic`)}>
                <Brain />开始能力诊断<ChevronRight />
              </button>
              <button onClick={() => inputRef.current?.focus()}>
                <MessageCircleQuestion />直接向教练提问<ChevronRight />
              </button>
            </section>
          )}
          {!isLoadingHistory && !errorText && messages.length === 0 && readOnly && <div className="flex min-h-[50vh] items-center justify-center text-sm text-gray-400">该历史学习没有可展示的对话记录。</div>}

          <div className="chat-thread">
            {isLoadingHistory && (
              <div className="space-y-4">
                <div className="flex justify-end">
                  <div className="h-10 w-2/5 animate-pulse rounded-2xl bg-gray-200" />
                </div>
                <div className="flex justify-start">
                  <div className="h-24 w-3/5 animate-pulse rounded-2xl bg-gray-200" />
                </div>
                <div className="flex justify-start">
                  <div className="h-16 w-1/2 animate-pulse rounded-2xl bg-gray-200" />
                </div>
              </div>
            )}

            {errorText && (
              <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
                {errorText}
              </div>
            )}

            {branch && !isLoadingHistory && !messages.length && <p className="tutor-branch-empty">
              这是独立分支。发送一条消息后，就从此处开始。
            </p>}
            {messages.map((message, messageIndex) => {
            const isLastAssistant =
              message.role === "assistant" &&
              messageIndex === messages.length - 1;
            // 渲染分割线
            if (message.role === "divider") {
              return (
                <div
                  key={message.id}
                  className="flex justify-center items-center py-4"
                >
                  <div className="flex items-center gap-4 w-full max-w-2xl">
                    <div className="flex-1 h-px bg-gradient-to-r from-transparent via-gray-300 to-transparent"></div>
                    <span className="text-gray-400 text-sm font-medium whitespace-nowrap">
                      {message.content}
                    </span>
                    <div className="flex-1 h-px bg-gradient-to-r from-transparent via-gray-300 to-transparent"></div>
                  </div>
                </div>
              );
            }

            const replyView = message.role !== "assistant" ? { body: "", sources: [] }
              : message.process === "running"
                ? { body: pendingReplyBody(message.content, message.webSearch), sources: [] }
                : replySourceView(message.content, message.webSearch, message.loadedHistory);
            return (
              <div
                key={message.id}
                className={`chat-message-row flex ${
                  message.role === "user" ? "justify-end" : "justify-start"
                }`}
              >
                <div
                  className={message.role === "user" ? "chat-bubble" : "chat-reply"}
                >
                  {/* Message Content with Markdown Support */}
                  {message.role === "user" ? (
                    <p className="whitespace-pre-wrap">{message.content}</p>
                  ) : (
                    <div className="relative">
                      <div className="chat-author"><Sparkles size={17} />AI 导师</div>
                      <ReplyStatus message={message} compactSources={replyView.sources.length > 0} />
                      <TutorReplySources {...replyView} textOnlySources={branchThread} />
                      {isLastAssistant && isSending && message.content && (
                        <span
                          className="inline-block w-[2px] h-[1.1em] ml-1 rounded-full bg-blue-400 align-text-bottom"
                          style={{ animation: "cursor-breathe 1.1s ease-in-out infinite" }}
                          aria-hidden="true"
                        />
                      )}
                    </div>
                  )}

                  {/* Timestamp */}
                  <div className="chat-message-meta">
                    <span>{message.timestamp}</span>
                    {branchesAvailable && !readOnly && goalId && message.savedId && activeSessionId &&
                      <TutorMessageForkActions role={message.role}
                        disabled={isSending || isGeneratingGoalPlan || isLoadingHistory || voice.busy}
                        open={(mode) => setForkAnchor({ source_id: activeSessionId, anchor_id: message.savedId!, mode })} />}
                    {message.role === "assistant" && message.speechId && activeSessionId && !voice.busy &&
                      (!message.process || message.process === "complete") && (
                        <TutorSpeechButton player={speech} id={message.id} speechId={message.speechId} />
                      )}
                    {message.role === "assistant" && message.metrics && (
                      <details className="relative">
                        <summary className="chat-reply-metrics-toggle">回复详情 · {formatElapsed(message.metrics.elapsed_ms)}</summary>
                        <div className="chat-reply-metrics">
                          <div>服务端首段：{message.metrics.first_visible_ms == null ? "未测量" : `${formatElapsed(message.metrics.first_visible_ms)}（${message.metrics.first_visible_mode === "buffered" ? "缓冲后发送" : "流式正文"}）`}</div>
                          <div>Token {formatTokens(message.metrics.total_tokens)}（输入 {formatTokens(message.metrics.input_tokens)} / 输出 {formatTokens(message.metrics.output_tokens)}）</div>
                          <div>{message.metrics.llm_calls} 次已观测模型调用{message.metrics.usage_reported_calls != null && ` · ${message.metrics.usage_reported_calls} 次完整上报用量`}</div>
                          {message.metrics.llm_calls > 0 && <div>缓存读 {formatTokens(message.metrics.cache_read_input_tokens)} / 缓存写 {formatTokens(message.metrics.cache_write_input_tokens)} / 其他输入 {formatTokens(message.metrics.other_input_tokens)}</div>}
                        </div>
                      </details>
                    )}
                  </div>

                  {message.role === "assistant" &&
                    !readOnly &&
                    message.suggestedReplies &&
                    message.suggestedReplies.length > 0 && (
                      <div className="mt-3 flex flex-wrap gap-2">
                        {message.suggestedReplies.map((item, idx) => (
                          <button
                            key={`${message.id}-suggest-${idx}`}
                            onClick={() => void sendMessage(item)}
                            disabled={isSending}
                            className="rounded-full border border-gray-200 dark:border-gray-600 bg-gray-50 dark:bg-gray-700 px-3 py-1 text-xs text-gray-700 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-600 disabled:opacity-50"
                          >
                            {item}
                          </button>
                        ))}
                      </div>
                    )}

                  {message.role === "assistant" && !readOnly && message.planProposal && (
                    <div className="mt-3 border-t border-gray-200 dark:border-gray-700 pt-3">
                      <div className="text-xs font-semibold text-gray-500 dark:text-gray-400 mb-2">详细学习计划（确认后更新）</div>
                      <div className="space-y-2 text-sm text-gray-700 dark:text-gray-300">
                        <div className="font-medium text-gray-900 dark:text-gray-100">
                          {message.planProposal.taskTitle || "学习计划"}
                        </div>
                        {message.planProposal.overallSummary && (
                          <div className="text-xs text-gray-600 dark:text-gray-400">
                            {message.planProposal.overallSummary}
                          </div>
                        )}
                        <div className="text-xs text-gray-500 dark:text-gray-400">
                          {(message.planProposal.totalDays ?? 0) > 0 && (
                            <span>{message.planProposal.totalDays} 天</span>
                          )}
                          {(message.planProposal.totalHours ?? 0) > 0 && (
                            <span> · {message.planProposal.totalHours} 小时</span>
                          )}
                        </div>
                        {normalizePlanSteps(message.planProposal).length > 0 && (
                          <ul className="text-xs text-gray-700 dark:text-gray-300 space-y-1">
                            {normalizePlanSteps(message.planProposal).map((step, idx) => (
                              <li key={idx}>• {step}</li>
                            ))}
                          </ul>
                        )}
                      </div>
                      <div className="mt-3 flex items-center gap-3">
                        <button
                          onClick={() =>
                            void confirmPlanUpdate(message.id, message.planProposal as TaskPlan)
                          }
                          disabled={message.planConfirmed || confirmingPlanId === message.id}
                          className="px-3 py-1.5 text-xs font-medium bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50"
                        >
                          {confirmingPlanId === message.id ? "更新中..." : "确认更新学习计划"}
                        </button>
                        {message.planConfirmed && (
                          <span className="text-xs text-emerald-600">已更新</span>
                        )}
                        {message.planError && (
                          <span className="text-xs text-red-600">{message.planError}</span>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            );
          })}

          {/* 接受笔记更新按钮 */}
          {showAcceptNoteButton && !readOnly && (
            <div className="flex justify-center py-4">
              <button
                onClick={handleAcceptNoteUpdate}
                disabled={isAcceptingNote}
                className="flex items-center gap-2 rounded-xl bg-[#3168f6] px-5 py-3 text-sm text-white hover:bg-blue-700 disabled:opacity-50"
              >
                <CheckCircle className="w-5 h-5" />
                <span className="font-medium">{isAcceptingNote ? "更新中..." : "接受笔记更新"}</span>
              </button>
            </div>
          )}
          </div>
          </>}
        </div>
      </div>

      {forkAnchor && <TutorForkDialog taskId={currentTaskId} anchor={forkAnchor} close={() => setForkAnchor(undefined)}
        onCreated={(value) => openThread("branch", value.branch_id)} />}
      {/* Chat Input Footer */}
      {!readOnly && <div
        data-testid="workspace-chat-footer"
        className="workspace-bottom-dock chat-dock"
      >
        <div className="chat-frame">
          {!knowledgeMode && !branchThread && (isPlanActive || isPlanPaused) && (
            <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-gray-600 dark:text-gray-400">
              <span>
                {isPlanPaused ? "计划已挂起，可继续调整或结束计划。" : "当前处于计划调整中，可随时结束计划。"}
              </span>
              {isPlanPaused && (
                <button
                  onClick={() => void handleResumePlan()}
                  disabled={isSending}
                  className="px-2.5 py-1 rounded-full bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  继续调整
                </button>
              )}
              <button
                onClick={() => void handleExitPlan()}
                disabled={isSending}
                className="px-2.5 py-1 rounded-full border border-gray-300 dark:border-gray-600 text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700 disabled:opacity-50"
              >
                结束计划
              </button>
            </div>
          )}
          {!knowledgeMode && !branchThread && <DictationControls voice={voice} />}
          {branch?.archived && <p className="tutor-fork-muted">这个分支已归档。恢复后才能继续发送。</p>}
          {searchAllowed && <label className="tutor-branch-composer-option">
            <input type="checkbox" checked={searchPublic} disabled={isSending}
              onChange={(event) => setSearchPublic(event.target.checked)} />
            仅本条联网 · 只发送以「联网搜索：」开头的公开关键词，不发送分支正文
          </label>}
          {knowledgeMode && <div className="chat-knowledge-scope" aria-label="题库模式范围">
            <p>只用题库原文和本次问题，不附带聊天历史、记忆或简历。讲解不写入导师历史。</p>
            {knowledgeScope.question_id && <p className="font-medium text-slate-700 dark:text-slate-200">
              {location.state?.knowledgeQuestionId === knowledgeScope.question_id && typeof location.state?.knowledgeTitle === "string"
                ? `指定题目：${location.state.knowledgeTitle}` : "已锁定原题；不会换题。"}
            </p>}
            {!knowledgeScope.question_id && knowledge.catalog?.focused_evidence && (
              <label className="chat-knowledge-depth">
                <input type="checkbox" checked={knowledge.focused} disabled={knowledge.busy}
                  onChange={(event) => knowledge.setFocused(event.target.checked)} />
                深查题库 <small>有缺口才补查一次</small>
              </label>
            )}
            {(knowledgeScope.question_id || knowledgeScope.source_file || knowledgeScope.dimension || knowledgeScope.snapshot_id) && (
              <button type="button" className="secondary" disabled={knowledge.busy} onClick={() => editKnowledgeMode(true, true)}>
                清除{knowledgeScope.question_id ? "指定题目" : "题库筛选"}
              </button>
            )}
          </div>}
          <div className="chat-composer" role="group" aria-label="导师输入区">
            <textarea
              ref={inputRef}
              placeholder={knowledgeMode ? "问一个题库里的知识点…" : searchPublic ?
                "联网搜索：公开关键词" : branchThread ? "只在这个分支提问…" : "输入你的问题或想法..."}
              rows={3}
              maxLength={knowledgeMode ? 4000 : branchThread ? 12000 : undefined}
              readOnly={fixedRetryDraft}
              value={knowledgeMode ? knowledge.draft : inputText}
              onChange={(event) => knowledgeMode ? knowledge.setDraft(event.target.value) : updateInputDraft(event.target.value)}
              onCompositionStart={() => {
                isComposingRef.current = true;
              }}
              onCompositionEnd={() => {
                isComposingRef.current = false;
                compositionEndedAtRef.current = Date.now();
              }}
              onKeyDown={(event) => {
                if (event.key !== "Enter" || event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) return;
                const nativeEvent = event.nativeEvent;
                const isImeSelecting = isComposingRef.current
                  || nativeEvent.isComposing
                  || nativeEvent.keyCode === 229
                  || Date.now() - compositionEndedAtRef.current < 150;
                if (isImeSelecting) return;
                event.preventDefault();
                if (!event.repeat) sendCurrent();
              }}
              disabled={knowledgeMode ? knowledge.busy : isSending || isGeneratingGoalPlan ||
                (branchThread && (!branch || branch.archived || isLoadingHistory))}
              aria-label={knowledgeMode ? "向面试题库提问" : "向 AI 导师提问"}
              aria-describedby={composerHintId}
            />
            <span className="sr-only" id={composerHintId}>Enter 发送；Shift + Enter 换行。</span>
            <div className="chat-compose-bar" role="group" aria-label="消息工具">
              {!knowledgeMode && !branchThread && goalId && goal?.kind === "interview_goal" && (
                <TutorPrepButton goalId={goalId} disabled={isSending || isGeneratingGoalPlan || voice.busy} />
              )}
              {goalId && !branchThread && <button type="button" className="chat-knowledge-toggle"
                aria-pressed={knowledgeMode} aria-label="只查题库"
                disabled={isSending || knowledge.busy || isGeneratingGoalPlan || voice.busy}
                title={knowledgeMode ? "关闭题库模式，返回普通导师" : "只查题库，不使用历史或材料"}
                onClick={() => editKnowledgeMode(!knowledgeMode)}>
                <BookOpen size={14} aria-hidden="true" />{knowledgeMode ? "只查题库 · 开" : "查题库"}
              </button>}
              <div className="chat-compose-actions">
                {knowledgeMode ? <KnowledgeModelPicker knowledge={knowledge} /> : <>
                <TutorTurnMenu usage={previousUsage} control={turnControl} disabled={isSending || isGeneratingGoalPlan || voice.busy} />
                {!branchThread && !isSending && !voice.busy && (
                  <button
                    type="button"
                    className="chat-mic"
                    disabled={isLoadingHistory || isGeneratingGoalPlan}
                    aria-label="开始语音输入"
                    title="录音后可选择经 Magpie 发给 WorkBuddy 转文字"
                    onClick={() => { speech.stop(); void voice.start(); }}
                  >
                    <Mic size={16} aria-hidden="true" />
                  </button>
                )}
                </>}
                {(knowledgeMode ? knowledge.busy : isSending) ? (
                  <button
                    type="button"
                    onClick={knowledgeMode ? knowledge.stop : handleStopGeneration}
                    disabled={!knowledgeMode && isStopping}
                    className="chat-send chat-stop"
                    aria-label={isStopping ? "正在停止生成" : "停止生成"}
                    title="停止生成"
                  >
                    {isStopping ? <Loader2 size={16} className="animate-spin" aria-hidden="true" />
                      : <Square size={13} fill="currentColor" aria-hidden="true" />}
                  </button>
                ) : (
                  <button
                    type="button"
                    className="chat-send"
                    onClick={sendCurrent}
                    disabled={knowledgeMode ? knowledge.busy || !knowledge.draft.trim() :
                      voice.busy || isSending || isLoadingHistory || isGeneratingGoalPlan || !inputText.trim() ||
                      (branchThread && (!branch || branch.archived))}
                    aria-label="发送消息"
                    title="发送消息（Enter）"
                  >
                    <ArrowUp size={17} strokeWidth={2.5} aria-hidden="true" />
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      </div>}
    </div>
  );
}
