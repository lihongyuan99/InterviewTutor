import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { API_BASE_URL, apiFetch, apiGet } from "../../lib/api";
import { EVENT_LLM_SETTINGS_UPDATED } from "../../lib/events";
import { MarkdownPreview } from "./MarkdownPreview";
import { WorkDialog } from "./WorkDialog";
import { knowledgePracticePath, type KnowledgeScope } from "../../lib/knowledge-route";

export type KnowledgeCitation = {
  question_id: string;
  question: string;
  dimension_label: string;
  source_file: string;
  snapshot_id: string;
};
type KnowledgeReply = { key: string; query: string; answer: string; citations: KnowledgeCitation[]; note?: string };

type Catalog = {
  revision: string;
  default_model: string;
  exact_questions: boolean;
  focused_evidence?: boolean;
  models: { id: string; name: string }[];
};

function validCitation(value: unknown): value is KnowledgeCitation {
  const c = value as KnowledgeCitation;
  return c && [c.question_id, c.question, c.dimension_label, c.source_file, c.snapshot_id]
    .every((field) => typeof field === "string") && !!(c.question_id && c.source_file && c.snapshot_id);
}

export async function readKnowledgeAnswer(
  response: Response,
  onEvent: (kind: "stage" | "token" | "notice", text: string) => void,
) {
  if (!response.body || !response.headers.get("Content-Type")?.includes("text/event-stream")) {
    throw new Error("本机服务暂未支持题库讲解，请刷新后重试。");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "", complete = false;

  try {
    for (;;) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const events = buffer.split(/\r?\n\r?\n/);
      buffer = events.pop() || "";
      for (const event of events) {
        const data = event.split(/\r?\n/).filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trimStart()).join("\n");
        if (!data) continue;
        const item = JSON.parse(data);
        if (item.type === "error") throw new Error(item.message || "题库讲解未完成。");
        if (item.type === "done") {
          complete = true;
          return { answer: String(item.answer || ""), citations: Array.isArray(item.citations) ? item.citations.filter(validCitation) : [] };
        }
        if (item.type === "notice" && typeof item.message === "string") onEvent("notice", item.message);
        if (item.type === "token" && typeof item.content === "string") onEvent("token", item.content);
        if (item.type === "stage" && typeof item.stage === "string") onEvent("stage", item.stage);
      }
      if (done) throw new Error("题库讲解未完整返回，可重试；不会转发给普通导师。");
    }
  } finally {
    if (!complete) void reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

export function useTutorKnowledge(enabled: boolean, goalId: string) {
  const [draft, setDraft] = useState("");
  const [replies, setReplies] = useState<KnowledgeReply[]>([]);
  const [error, setError] = useState("");
  const [stage, setStage] = useState("");
  const [catalog, setCatalog] = useState<Catalog>();
  const [modelId, setModelId] = useState("");
  const [focused, setFocused] = useState(false);
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  const activeQuery = useRef<{ key: string; query: string } | undefined>(undefined);
  const optionsRequest = useRef<AbortController | null>(null);

  function refreshModels() {
    optionsRequest.current?.abort();
    const controller = new AbortController();
    optionsRequest.current = controller;
    setCatalog(undefined);
    setModelId("");
    void apiGet<Catalog>("/interview/ask/options", { signal: controller.signal })
      .then((next) => {
        if (!controller.signal.aborted && typeof next?.revision === "string" && Array.isArray(next.models)) setCatalog(next);
      }).catch(() => { /* if unavailable, never pretend exact questions are supported */ });
  }
  function stop() {
    request.current?.abort();
    request.current = null;
    const stopped = activeQuery.current;
    if (stopped) {
      setDraft((current) => current || stopped.query);
      setReplies((items) => items.map((item) => item.key === stopped.key ? { ...item, note: "已停止生成。" } : item));
      activeQuery.current = undefined;
    }
    setBusy(false);
    setStage("");
  }
  useEffect(() => {
    if (!enabled) return;
    refreshModels();
    window.addEventListener(EVENT_LLM_SETTINGS_UPDATED, refreshModels);
    return () => {
      optionsRequest.current?.abort();
      request.current?.abort();
      request.current = null;
      window.removeEventListener(EVENT_LLM_SETTINGS_UPDATED, refreshModels);
    };
  }, [enabled, goalId]);

  useEffect(() => {
    if (!enabled) { setBusy(false); setStage(""); setFocused(false); }
  }, [enabled]);

  async function send(scope: KnowledgeScope) {
    const query = draft.trim();
    if (!enabled || request.current || !query) return;
    if (scope.question_id && !catalog?.exact_questions) {
      setError("本机服务还未确认支持按原题讲解。请稍后重试，或清除指定题后提问。");
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setStage("正在查找题库原文…");
    setError("");
    const key = crypto.randomUUID();
    activeQuery.current = { key, query };
    setReplies((items) => [...items, { key, query, answer: "", citations: [] }]);
    setDraft("");
    const update = (patch: Partial<KnowledgeReply>) =>
      setReplies((items) => items.map((item) => item.key === key ? { ...item, ...patch } : item));
    try {
      let partial = "";
      const response = await apiFetch("/interview/ask/stream", {
        method: "POST", headers: { "Content-Type": "application/json" }, signal: controller.signal,
        body: JSON.stringify({
          ...scope, query, goal_id: goalId,
          evidence_mode: focused && catalog?.focused_evidence && !scope.question_id ? "focused" : undefined,
          model_selection: modelId && catalog ? { model_id: modelId, revision: catalog.revision } : undefined,
        }),
      });
      const result = await readKnowledgeAnswer(response, (kind, text) => {
        if (controller.signal.aborted) return;
        if (kind === "stage") setStage(text === "generating" ? "正在根据题库原文讲解…" :
          text === "coverage" ? "正在检查题库原文是否覆盖各个方面…" : "正在查找题库原文…");
        if (kind === "notice") update({ note: text });
        if (kind === "token") { partial += text; update({ answer: partial }); }
      });
      if (!controller.signal.aborted) update(result);
    } catch (failure) {
      if (!controller.signal.aborted) {
        setReplies((items) => items.filter((item) => item.key !== key || !!item.answer));
        setDraft((current) => current || query);
        setError(failure instanceof Error ? failure.message : "题库讲解未完成。");
        if (modelId) refreshModels();
      }
    } finally {
      if (request.current === controller) {
        request.current = null;
        activeQuery.current = undefined;
        setBusy(false);
        setStage("");
      }
    }
  }

  return { draft, setDraft, error, stage, replies, send, stop, busy, catalog, modelId, setModelId, focused, setFocused };
}

export function KnowledgeModelPicker({ knowledge }: { knowledge: ReturnType<typeof useTutorKnowledge> }) {
  const { catalog, modelId, setModelId, busy } = knowledge;
  if (!catalog?.models.some((model) => model.id !== catalog.default_model)) return null;
  const defaultName = catalog.models.find((m) => m.id === catalog.default_model)?.name || "默认模型";
  return <select className="chat-knowledge-model" aria-label="题库讲解模型，仅当前页面" disabled={busy}
    value={modelId} onChange={(event) => setModelId(event.target.value)}>
    <option value="">{defaultName}（默认）</option>
    {catalog.models.filter((m) => m.id !== catalog.default_model).map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
  </select>;
}

function KnowledgeSource({ citation, close }: { citation: KnowledgeCitation; close: () => void }) {
  const search = new URLSearchParams({
    source_file: citation.source_file, question: citation.question, snapshot_id: citation.snapshot_id,
  });
  const { data, isPending, isError } = useQuery({
    queryKey: ["knowledge", "source", citation.snapshot_id, citation.source_file, citation.question_id],
    queryFn: ({ signal }) => apiGet<{ content: string }>("/interview/source?" + search, { signal }),
    retry: false,
  });
  return <WorkDialog title="题库原文" wide close={close}>
    <h3 className="mb-3 text-lg font-semibold">{citation.question}</h3>
    {isPending && <p role="status">正在打开同版本原文…</p>}
    {isError && <p role="alert">无法打开这份原文。题库版本可能已退役，请返回题库重选。</p>}
    {data && <MarkdownPreview sourceOnly content={data.content.split(/^#{2,3}\s+Q[：:]\s*/m).find((section) =>
      section.trimStart().split("\n", 1)[0].trim() === citation.question.trim()) || data.content} />}
  </WorkDialog>;
}

export function TutorKnowledgeFeed({
  replies, error, stage, goalId,
}: Pick<ReturnType<typeof useTutorKnowledge>, "replies" | "error" | "stage"> & { goalId: string }) {
  const [activeSource, setActiveSource] = useState<KnowledgeCitation>();
  return <div className="space-y-5">
    {replies.length === 0 && <section className="chat-knowledge-empty">
      <h2>向面试题库提问</h2>
      <p>导师会根据找得到的题库原文讲解，找不到就直说。</p>
      <Link to={`/goals/${encodeURIComponent(goalId)}/bank`} className="secondary">去题库选题</Link>
    </section>}
    {replies.map((item) => <div key={item.key} className="space-y-3">
      <div className="flex justify-end"><p className="chat-bubble whitespace-pre-wrap">{item.query}</p></div>
      {(item.answer || item.note) && <article className="chat-reply">
        <p className="chat-author">题库讲解</p>
        {item.note && <p className="text-xs text-slate-500 dark:text-slate-300">{item.note}</p>}
        {item.answer && <MarkdownPreview sourceOnly content={item.answer} />}
        {item.citations.length > 0 && <section aria-label="提供给导师的题库来源" className="chat-knowledge-sources">
          <p className="text-xs">题库来源 · 讲解可能未用到每条</p>
          <ol>
            {item.citations.map((citation, i) => <li key={`${citation.snapshot_id}-${citation.question_id}-${i}`}>
              <div><strong>[{i + 1}]</strong> {citation.question}<small>{citation.dimension_label}</small></div>
              <div className="chat-knowledge-source-actions">
                <button type="button" className="secondary" onClick={() => setActiveSource(citation)}>看原文</button>
                <Link className="secondary" to={knowledgePracticePath(goalId, citation.question_id, citation.snapshot_id)}>练这题</Link>
              </div>
            </li>)}
          </ol>
        </section>}
      </article>}
    </div>)}
    {stage && <p role="status" className="text-sm text-slate-500 dark:text-slate-300">{stage}</p>}
    {error && <p role="alert" className="rounded-lg border border-red-300 p-3 text-sm text-red-700 dark:text-red-300">{error}</p>}
    {activeSource && <KnowledgeSource citation={activeSource} close={() => setActiveSource(undefined)} />}
  </div>;
}
