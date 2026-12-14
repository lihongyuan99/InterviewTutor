import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowRight,
  BookOpen,
  Check,
  ChevronRight,
  CircleCheck,
  FileText,
  Lightbulb,
  MessagesSquare,
  Search,
  Send,
  Sparkles,
} from "lucide-react";
import { search, type Question } from "./questions";
import { tasks } from "./model";
import { Modal, Save, useWorkspace } from "./workspace";

export function Markdown({ text }: { text: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        disallowedElements={["img"]}
        components={{
          table: (props) => (
            <div className="table-scroll">
              <table>{props.children}</table>
            </div>
          ),
          pre: ({ node, children }) => {
            const code = node?.children[0];
            if (code?.type === "element" && String(code.properties.className).includes("language-mermaid")) {
              return (
                <details>
                  <summary>查看 Mermaid 图表源码</summary>
                  <pre>{children}</pre>
                </details>
              );
            }
            return <pre>{children}</pre>;
          },
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}

function Results({ questions }: { questions: Question[] }) {
  const { inspect } = useWorkspace();
  if (!questions.length) return <div className="empty">没有匹配的题目，试试其他关键词或维度。</div>;
  return (
    <div className="results">
      {questions.map((q) => (
        <div key={q.id}>
          <button onClick={() => inspect(q.id)}>
            <span>
              <strong>{q.title}</strong>
              <small>
                {q.dimension_label} · {q.source}
              </small>
            </span>
            <ChevronRight size={16} />
          </button>
          <Save id={q.id} />
        </div>
      ))}
    </div>
  );
}

export function SearchBox() {
  const { bank, inspect } = useWorkspace();
  const [query, setQuery] = useState("");
  const rows = search(bank, query).slice(0, 8);
  return (
    <div className="stack">
      <label className="query">
        <Search size={18} />
        <input
          autoFocus
          aria-label="搜索关键词"
          value={query}
          placeholder="试试 RAG、向量检索、ReAct…"
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.nativeEvent.isComposing && rows.length) inspect(rows[0].id);
          }}
        />
      </label>
      <Results questions={rows} />
    </div>
  );
}

export function Library({ view }: { view: string }) {
  const { bank, data, run } = useWorkspace();
  const [params] = useSearchParams();
  const [query, setQuery] = useState("");
  const [dim, setDim] = useState(params.get("dim") || "");
  const [limit, setLimit] = useState(12);
  const review = view === "review";
  const subset = review ? data.mistakes : view === "saved" ? data.favorites : null;
  const title = review ? "错题复习" : subset ? "我的收藏" : "知识题库";
  const pool = subset ? subset.map((id) => bank[id]) : Object.values(bank);
  const dimensions = new Map(pool.map((q) => [q.dimension, q.dimension_label]));
  const filter = dimensions.has(dim) ? dim : "";
  const rows = search(bank, query, filter).filter((q) => !subset || subset.includes(q.id));
  return (
    <div className="dashboard">
      <div className="page-intro">
        <div>
          <h1>{title}</h1>
          <p>
            {review
              ? "训练得分低于 75 分的题目会保留在这里，复习达标后自动移出。"
              : subset
              ? "随时回顾收藏的面试问题和参考答案。"
              : "收录 " + pool.length + " 道面试题，覆盖 " + dimensions.size + " 个知识维度。"}
          </p>
        </div>
        {review && subset.length > 0 && (
          <button className="primary" onClick={() => run(tasks(data)[3])}>
            开始复习 · {subset.length} 题<ArrowRight />
          </button>
        )}
      </div>
      <section className="card">
        {!pool.length ? (
          <div className="empty">
            {review ? "所有错题都已掌握" : "还没有收藏题目"}
            <Link to="/bank" className="primary">
              去逛逛题库
            </Link>
          </div>
        ) : (
          <>
            <div className="filters">
              <label className="query">
                <Search size={18} />
                <input
                  aria-label="搜索关键词"
                  placeholder="搜索题目、知识点或来源"
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    setLimit(12);
                  }}
                />
              </label>
              <select
                value={filter}
                aria-label="知识维度"
                onChange={(e) => {
                  setDim(e.target.value);
                  setLimit(12);
                }}
              >
                <option value="">全部维度</option>
                {[...dimensions].map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
              <span className="muted">共 {rows.length} 题</span>
            </div>
            <Results questions={rows.slice(0, limit)} />
            {rows.length > limit && (
              <button className="secondary load-more" onClick={() => setLimit((n) => n + 12)}>
                加载更多
              </button>
            )}
          </>
        )}
      </section>
    </div>
  );
}

export function Detail({ id, close, task }: { id: string; close: () => void; task?: string }) {
  const { data, bank, update, start } = useWorkspace();
  const q = bank[id];
  return (
    <Modal title="题目详情" close={close} wide>
      <div className="stack">
        <div className="question-meta">
          <span className="tag">{q.dimension_label}</span>
          <Save id={id} />
        </div>
        <h2>{q.title}</h2>
        <p className="muted">题库来源 · {q.source}</p>
        <h3>参考答案</h3>
        <Markdown text={q.expert_answer} />
        <details>
          <summary>答题差距分析</summary>
          <Markdown text={q.gap_analysis} />
        </details>
        {q.followups.length > 0 && (
          <details>
            <summary>面试官可能追问</summary>
            <ol>
              {q.followups.map((t) => (
                <li key={t}>{t}</li>
              ))}
            </ol>
          </details>
        )}
        <div className="actions sticky-actions">
          {task && !data.completed.includes(task) && (
            <button
              className="secondary"
              onClick={() => {
                update({ completed: [...data.completed, task] });
                close();
              }}
            >
              <Check />
              标记已学
            </button>
          )}
          <button
            className="primary"
            onClick={() => start({ ids: [id], title: q.dimension_label + " · 单题练习", mode: "practice", task })}
          >
            练习此题
            <ArrowRight />
          </button>
        </div>
      </div>
    </Modal>
  );
}

export function Tutor() {
  const { bank, data, update, inspect } = useWorkspace();
  const [input, setInput] = useState("");
  const latest = useRef<HTMLDivElement>(null);
  const suggested = ["d077c252", "bd026eb2", "7b6bd3a9"];
  const last = data.chats[data.chats.length - 1];
  useEffect(() => {
    latest.current?.scrollIntoView({ block: "start" });
  }, [last]);
  function ask(value: string) {
    const query = value.trim();
    if (!query) return;
    const ids = search(bank, query)
      .slice(0, 3)
      .map((q) => q.id);
    update({ chats: [...data.chats.slice(-9), { query, ids }] });
    setInput("");
  }
  return (
    <div className="tutor">
      <div className="page-intro">
        <div>
          <h1>AI 导师</h1>
          <p>演示模式 · 根据关键词在 {Object.keys(bank).length} 道题中检索，直接展示题库原文。</p>
        </div>
      </div>
      {!last && (
        <section className="card tutor-welcome">
          <span className="tile blue">
            <Sparkles />
          </span>
          <h2>今天想弄懂哪个问题？</h2>
          <p>输入关键词，或从这些常见面试题开始。</p>
          {suggested.map((id) => (
            <button key={id} onClick={() => ask(bank[id].title)}>
              <BookOpen />
              {bank[id].title}
              <ChevronRight />
            </button>
          ))}
        </section>
      )}
      {data.chats.map((chat, i) => {
        const top = bank[chat.ids[0]];
        return (
          <div className="turn" key={i + chat.query} ref={chat === last ? latest : undefined}>
            <div className="bubble">{chat.query}</div>
            <section className="card stack">
              <span className="eyebrow">
                <Sparkles />
                {top ? "题库解答 · " + top.dimension_label : "暂未找到匹配的题目"}
              </span>
              {!top ? (
                <p>试试更具体的关键词，例如「RAG 召回」或「工具调用」。</p>
              ) : (
                <>
                  <h2>{top.title}</h2>
                  <Markdown text={top.expert_answer} />
                  <button className="text-link" onClick={() => inspect(top.id)}>
                    <BookOpen />
                    查看来源与解析 · {top.source}
                    <ChevronRight />
                  </button>
                  {chat.ids.length > 1 && (
                    <details>
                      <summary>相关问题</summary>
                      <Results questions={chat.ids.slice(1).map((id) => bank[id])} />
                    </details>
                  )}
                </>
              )}
            </section>
          </div>
        );
      })}
      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault();
          ask(input);
        }}
      >
        <input
          aria-label="向导师提问"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          maxLength={200}
          placeholder="输入你的面试问题…"
        />
        <button className="primary" disabled={!input.trim()} aria-label="发送问题">
          <Send />
        </button>
      </form>
    </div>
  );
}

export function Resume() {
  const { bank, data, run, inspect } = useWorkspace();
  const project = tasks(data)[4];
  return (
    <div className="dashboard">
      <div className="page-intro">
        <div>
          <h1>简历分析</h1>
          <p>示例简历 · 以下为预设的项目分析和面试追问。</p>
        </div>
        <button className="primary" onClick={() => run(project)}>
          <MessagesSquare />
          开始项目深挖
        </button>
      </div>
      <div className="split">
        <section className="card stack roomy">
          <span className="eyebrow">
            <FileText />
            项目经历
          </span>
          <h2>企业知识库问答助手</h2>
          <p>
            负责内部客服场景的知识检索与多轮对话模块。使用 LangGraph
            编排检索、工具调用和人工转接流程，接入公司产品文档及历史工单。
          </p>
          <div className="points">
            {["Python", "LangGraph", "RAG", "Milvus"].map((t) => (
              <span key={t} className="tag">
                {t}
              </span>
            ))}
          </div>
          <h3>项目亮点</h3>
          <p>
            针对产品型号和错误码检索不准的问题，引入 BM25
            与向量双路召回，并通过重排减少无关内容。增加对话摘要，降低多轮问答成本。
          </p>
          <div className="notice">
            <Lightbulb />
            补充评测集大小、改造前后的召回率和每轮 Token 消耗。面试时准备一个失败案例，解释为什么最终选择双路召回。
          </div>
        </section>
        <section className="card stack roomy">
          <h2>岗位匹配分析</h2>
          <div className="text-row">
            <CircleCheck />有 Agent 编排与检索实践
          </div>
          <div className="text-row">
            <CircleCheck />
            能解释上下文窗口与成本取舍
          </div>
          <div className="text-row warn">
            <Lightbulb />
            缺少线上效果和评测依据
          </div>
          <h3>建议准备的追问</h3>
          {project.ids.map((id) => (
            <button key={id} className="text-link" onClick={() => inspect(id)}>
              {bank[id].title}
              <ChevronRight />
            </button>
          ))}
        </section>
      </div>
    </div>
  );
}
