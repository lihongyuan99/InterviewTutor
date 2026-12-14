import { lazy, Suspense, useState } from "react";
import { skipToken, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router";
import { ArrowRight, Bookmark, ChevronRight, Search } from "lucide-react";
import { apiGet } from "../../lib/api";
import { notifyError } from "../../lib/toast";
import { readGoalFavorites } from "../../lib/local-demo-goal";
import { WorkDialog } from "./WorkDialog";
import { knowledgePath, knowledgePracticePath } from "../../lib/knowledge-route";

const MarkdownPreview = lazy(async () => ({ default: (await import("./MarkdownPreview")).MarkdownPreview }));

type Question = {
  id: string;
  title: string;
  dimension: string;
  dimension_label: string;
  source: string;
  tags: string[];
};
type Detail = { question: string; expert_answer: string; gap_analysis: string; followups: string[] };
type Catalog = { snapshot_id: string; questions: Question[] };

function sourceName(source: string) {
  return source?.replace(/\[([^\]]+)\]\(https?:\/\/[^)]+\)/g, "$1").trim() || "面试题库";
}

function useFavorites(goalId: string) {
  const client = useQueryClient();
  const key = "interviewtutor.favorites." + goalId;
  const { data: ids } = useQuery<string[]>({
    queryKey: [key],
    queryFn: skipToken,
    initialData: () => {
      try {
        return readGoalFavorites(goalId, localStorage.getItem(key));
      } catch {
        /* In private mode keep bookmarks in the current session. */
        return readGoalFavorites(goalId, null);
      }
    },
  });
  function toggle(id: string) {
    const next = ids.includes(id) ? ids.filter((item) => item !== id) : [id, ...ids];
    client.setQueryData([key], next);
    try {
      localStorage.setItem(key, JSON.stringify(next));
    } catch {
      notifyError("浏览器无法保存收藏，当前收藏仅在本次会话中生效。");
    }
  }
  return { ids, toggle };
}

export function FavoriteButton({ id, goalId }: { id: string; goalId: string }) {
  const { ids, toggle } = useFavorites(goalId);
  const active = ids.includes(id);
  return (
    <button
      className={"icon-btn bookmark" + (active ? " selected" : "")}
      title={active ? "取消收藏" : "收藏题目"}
      aria-pressed={active}
      onClick={() => toggle(id)}
    >
      <Bookmark size={18} fill={active ? "currentColor" : "none"} />
    </button>
  );
}

function QuestionDetail({
  goalId,
  item,
  snapshot,
  close,
  onNavigate = close,
}: {
  goalId: string;
  item: Question;
  snapshot: string;
  close: () => void;
  onNavigate?: () => void;
}) {
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["knowledge", "question", snapshot, item.id],
    queryFn: () =>
      apiGet<Detail>("/knowledge/question?" + new URLSearchParams({ question_id: item.id, snapshot_id: snapshot })),
  });
  return (
    <WorkDialog title="题目详情" wide close={close}>
      <div className="grid min-w-0 gap-4 text-sm">
        <div className="flex items-center justify-between gap-4 text-slate-500 dark:text-slate-400">
          <span className="min-w-0 break-words">
            {item.dimension_label} · {sourceName(item.source)}
          </span>
          <FavoriteButton goalId={goalId} id={item.id} />
        </div>
        <h2 className="text-xl font-semibold">{item.title}</h2>
        {isPending && <p>正在读取参考答案…</p>}
        {isError && (
          <button className="secondary" onClick={() => refetch()}>
            题目暂时不可用，点击重试
          </button>
        )}
        {data && (
          <Suspense fallback={<p>正在加载题目解析…</p>}>
            <h3 className="font-semibold text-blue-600 dark:text-blue-300">参考答案</h3>
            <MarkdownPreview content={data.expert_answer} />
            {data.gap_analysis && (
              <details>
                <summary className="cursor-pointer pb-3 font-semibold">答题差距分析</summary>
                <MarkdownPreview content={data.gap_analysis} />
              </details>
            )}
            {!!data.followups.length && (
              <details>
                <summary className="cursor-pointer pb-3 font-semibold">面试官可能追问</summary>
                <ol className="list-decimal space-y-2 pl-5">
                  {data.followups.map((text, i) => (
                    <li key={i}>{text}</li>
                  ))}
                </ol>
              </details>
            )}
          </Suspense>
        )}
        <div className="sticky -bottom-5 -mb-5 flex flex-wrap justify-end gap-2 border-t bg-white py-4 dark:bg-slate-900">
          <Link
            className="secondary"
            to={knowledgePath(goalId, { question_id: item.id, snapshot_id: snapshot })}
            state={{ knowledgeQuestionId: item.id, knowledgeTitle: item.title }}
            onClick={onNavigate}
          >
            让导师讲这题
          </Link>
          <Link
            className="primary"
            to={knowledgePracticePath(goalId, item.id, snapshot)}
            state={{ question: item.title }}
            onClick={onNavigate}
          >
            练习此题
            <ArrowRight />
          </Link>
        </div>
      </div>
    </WorkDialog>
  );
}

export function QuestionBank({
  saved = false,
  quick = false,
  onNavigate,
}: {
  saved?: boolean;
  quick?: boolean;
  onNavigate?: () => void;
}) {
  const { goalId = "" } = useParams();
  const { data, isError, isPending, refetch } = useQuery({
    queryKey: ["knowledge", "questions"],
    queryFn: () => apiGet<Catalog>("/knowledge/questions"),
  });
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState("");
  const [limit, setLimit] = useState(12);
  const [current, inspect] = useState<Question>();
  const { ids } = useFavorites(goalId);
  const all = data?.questions ?? [];
  const pool = saved ? all.filter((q) => ids.includes(q.id)) : all;
  const dimensions = new Map(pool.map((q) => [q.dimension, q.dimension_label]));
  const filter = dimensions.has(selected) ? selected : "";
  const tokens = query.toLowerCase().split(/\s+/).filter(Boolean);
  const results = pool.filter((q) => {
    if (filter && q.dimension !== filter) return false;
    const text = [q.title, q.source, q.dimension_label, ...q.tags].join(" ").toLowerCase();
    return tokens.every((t) => text.includes(t));
  });
  const list = (
    <div className="question-list">
      <div className="flex flex-wrap items-center gap-3 border-b border-slate-100 pb-4 dark:border-slate-800">
        <label className="relative min-w-[12rem] flex-1">
          <Search size={17} className="absolute top-1/2 left-3 -translate-y-1/2 text-slate-400" />
          <input
            data-initial-focus={quick || undefined}
            className="workspace-input pl-10"
            placeholder="搜索题目、知识点或来源"
            aria-label="搜索关键词"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setLimit(12);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.nativeEvent.isComposing && results.length) {
                e.preventDefault();
                inspect(results[0]);
              }
            }}
          />
        </label>
        {!quick && (
          <select
            className="workspace-input w-auto max-w-full"
            aria-label="知识维度"
            value={filter}
            onChange={(event) => {
              setSelected(event.target.value);
              setLimit(12);
            }}
          >
            <option value="">全部维度</option>
            {[...dimensions].map(([key, name]) => (
              <option value={key} key={key}>
                {name}
              </option>
            ))}
          </select>
        )}
        <span className="text-xs text-slate-500 dark:text-slate-400">共 {results.length} 题</span>
      </div>
      {isPending ? (
        <p className="workspace-message">正在加载题库…</p>
      ) : isError ? (
        <button onClick={() => refetch()} className="secondary mt-4">
          题库加载失败，点击重试
        </button>
      ) : !results.length ? (
        <div className="workspace-message">
          {saved && !pool.length ? "当前目标暂无收藏" : "没有匹配的题目，请尝试其他关键词。"}
          {saved && (
            <Link to={`/goals/${goalId}/bank`} className="primary">
              浏览题库
            </Link>
          )}
        </div>
      ) : (
        results.slice(0, limit).map((item) => (
          <div
            key={item.id}
            className="flex items-center gap-2 border-b border-slate-100 last:border-none dark:border-slate-800"
          >
            <button
              className="group flex min-w-0 flex-1 items-center gap-2 py-4 text-left"
              onClick={() => inspect(item)}
            >
              <ChevronRight size={16} className="shrink-0 text-slate-400" />
              <span className="min-w-0">
                <strong className="block text-[15px] font-semibold group-hover:text-blue-600">{item.title}</strong>
                <span className="mt-1 block truncate text-xs text-slate-500 dark:text-slate-400">
                  {item.dimension_label} · {sourceName(item.source)}
                </span>
              </span>
            </button>
            <FavoriteButton id={item.id} goalId={goalId} />
          </div>
        ))
      )}
      {results.length > limit && (
        <div className="mt-4 flex justify-center">
          <button className="secondary" onClick={() => setLimit((n) => n + 12)}>
            加载更多
          </button>
        </div>
      )}
      {current && data && (
        <QuestionDetail
          item={current}
          goalId={goalId}
          snapshot={data.snapshot_id}
          onNavigate={onNavigate}
          close={() => inspect(undefined)}
        />
      )}
    </div>
  );
  if (quick) return list;
  return (
    <div className="h-full overflow-y-auto">
      <div className="dashboard workbench-content">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1>{saved ? "我的收藏" : "知识题库"}</h1>
          <Link to={`/goals/${goalId}/${saved ? "bank" : "saved"}`} className="secondary">
            {saved ? "浏览题库" : "我的收藏"}
            <ChevronRight />
          </Link>
        </div>
        <section className="card">{list}</section>
      </div>
    </div>
  );
}
