import { startTransition, useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router";
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  ChevronRight,
  CircleCheck,
  ClipboardList,
  Lightbulb,
  MessagesSquare,
  PenLine,
  RotateCcw,
  Send,
  Sparkles,
  Video,
  X,
} from "lucide-react";
import { evaluate, guides, type Question } from "./questions";
import { type Answer, type Mode, finish, scoreOf, tasks } from "./model";
import { Modal, Save, useWorkspace } from "./workspace";
import { Markdown } from "./Learning";

const modes: Record<Mode, string> = {
  mock: "模拟面试",
  practice: "专项刷题",
  review: "错题复习",
  project: "简历深挖",
};

export function Setup({ mock = false }: { mock?: boolean }) {
  const { data, run, bank, start } = useWorkspace();
  const [dimension, setDimension] = useState("architecture");
  const [count, setCount] = useState(3);
  const dimensions = new Map(Object.values(bank).map((q) => [q.dimension, q.dimension_label]));
  const available = Object.values(bank).filter((q) => q.dimension === dimension);
  const sizes = [1, 3, 5].filter((n) => n <= available.length);
  const size = Math.min(count, sizes[sizes.length - 1]);
  const task = tasks(data)[mock ? 2 : 1];
  function practice() {
    const pool = [...available];
    const ids = Array.from({ length: size }, () => pool.splice(Math.floor(Math.random() * pool.length), 1)[0].id);
    start({ mode: "practice", title: dimensions.get(dimension) + " · 随机练习", ids });
  }
  return (
    <div className="dashboard">
      <div className="page-intro">
        <div>
          <h1>{mock ? "模拟面试" : "专项刷题"}</h1>
          <p>
            {mock ? "从架构选型到线上评估，完成一轮文字技术面试。" : "集中练习一个知识点，答题后对照参考答案复盘。"}
          </p>
        </div>
      </div>
      {data.session && (
        <Link to="/session" className="notice">
          <RotateCcw />
          继续上次训练 · {data.session.title}
          <ArrowRight />
        </Link>
      )}
      <div className="split">
        <section className="card roomy stack">
          <span className="eyebrow">
            {mock ? <Video /> : <ClipboardList />}今日推荐 · {task.ids.length} 题
          </span>
          <h2>{task.title}</h2>
          <p>{mock ? data.goal.role : "从离线建库、混合召回到生成质量排查"}</p>
          <div className="outline-list">
            {task.ids.map((id, i) => (
              <div key={id}>
                <span className="step">{i + 1}</span>
                {mock ? bank[id].dimension_label : bank[id].title}
              </div>
            ))}
          </div>
          <button className="primary" onClick={() => run(task)}>
            {mock ? "开始模拟面试" : "开始刷题"}
            <ArrowRight />
          </button>
        </section>
        {mock ? (
          <section className="card roomy stack">
            <span className="tile purple">
              <MessagesSquare />
            </span>
            <h2>想从项目经历开始？</h2>
            <p>结合示例简历，练习如何讲清技术选型、上下文管理和推理成本。</p>
            <Link to="/resume" className="secondary">
              查看简历分析
              <ChevronRight />
            </Link>
            <p className="muted">演示版采用本地关键词匹配。每道精选题提供一份可编辑的示例回答。</p>
          </section>
        ) : (
          <section className="card roomy stack">
            <h2>自选练习</h2>
            <label>
              知识维度
              <select value={dimension} onChange={(e) => setDimension(e.target.value)}>
                {[...dimensions].map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              随机抽题
              <select value={size} onChange={(e) => setCount(Number(e.target.value))}>
                {sizes.map((n) => (
                  <option key={n} value={n}>
                    {n} 题
                  </option>
                ))}
              </select>
            </label>
            <p className="muted">非精选题采用对照参考答案自评的方式。</p>
            <button className="secondary" onClick={practice}>
              随机练习
              <ArrowRight />
            </button>
          </section>
        )}
      </div>
    </div>
  );
}

function Feedback({ answer }: { answer: Answer }) {
  const guide = guides[answer.id];
  if (!guide)
    return (
      <p>
        本题自评 {answer.score} 分。{answer.score < 75 ? "已列入复习范围。" : "已掌握。"}
      </p>
    );
  const { matches } = evaluate(answer.id, answer.text);
  return (
    <div className="assessment">
      <h3>
        要点覆盖 <b>{answer.score} 分</b>
      </h3>
      <div className="points">
        {guide.points.map(([point], i) => (
          <span key={point} className={matches[i] ? "hit" : "miss"}>
            {matches[i] ? <Check /> : <X />}
            {point}
          </span>
        ))}
      </div>
      <p>
        <b>{answer.score === 100 ? "进阶追问" : "回答建议"}</b>　{guide.tip}
      </p>
    </div>
  );
}

function Compare({ question }: { question: Question }) {
  return (
    <div className="reference">
      <h3>参考答案</h3>
      <Markdown text={question.expert_answer} />
      <details>
        <summary>查看答题差距分析</summary>
        <Markdown text={question.gap_analysis} />
      </details>
      <p className="muted">题库来源 · {question.source}</p>
    </div>
  );
}

export function Training() {
  const { bank, data, update } = useWorkspace();
  const session = data.session!;
  const { ids, mode, index, draft, answers, title } = session;
  const id = ids[index];
  const question = bank[id];
  const guide = guides[id];
  const sample = (mode === "review" && guide?.reviewSample) || guide?.sample;
  const current = answers[index];
  const [comparing, setComparing] = useState(false);
  const [discard, setDiscard] = useState(false);
  const navigate = useNavigate();
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [index, current]);
  function submit(score: number) {
    update({ session: { ...session, answers: [...answers, { id, text: draft.trim(), score }] } });
    setComparing(false);
  }
  function next() {
    if (index === ids.length - 1) {
      const updated = finish(data, session);
      // Clear the session in the same transition as the router, so the empty
      // session redirect cannot race the new report.
      startTransition(() => {
        update(updated);
        navigate("/report/" + updated.reports[0].time, { replace: true });
      });
    } else update({ session: { ...session, index: index + 1, draft: "" } });
  }
  return (
    <div className="dashboard">
      <div className="page-intro">
        <div>
          <h1>{title}</h1>
          <p>
            {modes[mode]} · {data.goal.role}
          </p>
        </div>
        <Link className="secondary" to="/">
          <ArrowLeft />
          保存并退出
        </Link>
      </div>
      <div className="training-layout">
        <section key={id} className="card roomy stack">
          <div className="question-meta">
            <span className="tag">
              第 {index + 1} / {ids.length} 题
            </span>
            {question.dimension_label}
            <Save id={id} />
          </div>
          <h2>{question.title}</h2>
          {!current && !comparing && (
            <>
              <textarea
                rows={7}
                maxLength={2000}
                value={draft}
                aria-label="你的回答"
                placeholder="说说你的思路，可以结合实际项目中的取舍与结果…"
                onChange={(e) => update({ session: { ...session, draft: e.target.value } })}
              />
              <div className="answer-controls">
                {guide && (
                  <button
                    className="text-link"
                    disabled={!!draft.trim()}
                    onClick={() => update({ session: { ...session, draft: sample } })}
                  >
                    <Sparkles />
                    填入示例回答
                  </button>
                )}
                <span className="muted">{draft.length} / 2000</span>
                <button
                  className="primary"
                  disabled={!draft.trim()}
                  onClick={() => (guide ? submit(evaluate(id, draft).score) : setComparing(true))}
                >
                  <Send />
                  {guide ? "提交回答" : "对照自评"}
                </button>
              </div>
              <div className="notice">
                <Lightbulb />
                {guide
                  ? "演示版按四项关键词匹配评分，示例回答可自由修改。"
                  : "这道题采用自评。回答后可对照专家答案判断掌握情况。"}
              </div>
            </>
          )}
          {(comparing || current) && (
            <div className="my-answer">
              <b>你的回答</b>
              <p>{draft}</p>
            </div>
          )}
          {comparing && (
            <>
              <Compare question={question} />
              <div className="actions">
                <button className="text-link" onClick={() => setComparing(false)}>
                  修改回答
                </button>
                <button className="secondary" onClick={() => submit(50)}>
                  需复习 · 50 分
                </button>
                <button className="primary" onClick={() => submit(100)}>
                  已掌握 · 100 分
                </button>
              </div>
            </>
          )}
          {current && (
            <>
              <Feedback answer={current} />
              <div className="actions">
                <button
                  className="text-link"
                  onClick={() => update({ session: { ...session, answers: answers.slice(0, -1) } })}
                >
                  <PenLine />
                  修改回答
                </button>
                <button className="primary" onClick={next}>
                  {index === ids.length - 1 ? "完成并查看报告" : "下一题"}
                  <ArrowRight />
                </button>
              </div>
              <details>
                <summary>查看参考答案与解析</summary>
                <Compare question={question} />
              </details>
            </>
          )}
        </section>
        <section className="card stack">
          <h2>训练进度</h2>
          <div className="outline-list">
            {ids.map((key, i) => (
              <div key={key} className={index === i ? "active-step" : ""}>
                {answers[i] ? <CircleCheck size={25} color="#15aa80" /> : <span className="step">{i + 1}</span>}
                {bank[key].dimension_label}
                {answers[i] && <b>{answers[i].score} 分</b>}
              </div>
            ))}
          </div>
          <p className="muted">完成整场训练后，低于 75 分的题目会自动加入错题复习。</p>
          <button className="secondary" onClick={() => setDiscard(true)}>
            放弃本场训练
          </button>
        </section>
      </div>
      {discard && (
        <Modal title="放弃本场训练？" close={() => setDiscard(false)}>
          <p>本场回答将被清除，不计入学习报告。</p>
          <div className="actions">
            <button className="secondary" onClick={() => setDiscard(false)}>
              继续作答
            </button>
            <button
              className="primary"
              onClick={() => {
                update({ session: undefined });
                navigate("/", { replace: true });
              }}
            >
              放弃训练
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}

export function ReportPage() {
  const { data, bank, inspect, start } = useWorkspace();
  const { time } = useParams();
  const report = data.reports.find((r) => r.time === Number(time));
  if (!report) return <Navigate to="/progress" replace />;
  const { title, answers, mode } = report;
  const weak = answers.filter((a) => a.score < 75);
  return (
    <div className="dashboard">
      <div className="page-intro">
        <div>
          <h1>{modes[mode]}报告</h1>
          <p>
            {report.example && "示例记录 · "}{title} · {new Date(report.time).toLocaleString("zh-CN")}
          </p>
        </div>
        <Link to="/progress" className="secondary">
          学习报告
          <ChevronRight />
        </Link>
      </div>
      <section className="card summary-card">
        <div className="score">
          <strong>{scoreOf(report)}</strong>分
        </div>
        <div>
          <h2>
            完成 {answers.length} 道题，{weak.length ? weak.length + " 道待巩固" : "本场全部达标"}
          </h2>
          <p>
            {weak.length
              ? "建议先复习" + weak.map((a) => bank[a.id].dimension_label).join("、") + "。"
              : "下一步可以挑战其他维度的题目。"}
          </p>
        </div>
        {weak.length ? (
          <button
            className="primary"
            onClick={() => start({ mode: "review", ids: weak.map((a) => a.id), title: "本场错题回顾" })}
          >
            复习本场错题
            <ArrowRight />
          </button>
        ) : (
          <Link className="primary" to="/practice">
            继续练习
            <ArrowRight />
          </Link>
        )}
      </section>
      {answers.map((answer, i) => (
        <section key={answer.id} className="card stack">
          <div className="question-meta">
            <span className="tag">第 {i + 1} 题</span>
            {bank[answer.id].dimension_label}
            <Save id={answer.id} />
          </div>
          <h2>{bank[answer.id].title}</h2>
          <details>
            <summary>我的回答</summary>
            <p className="preserve">{answer.text}</p>
          </details>
          <Feedback answer={answer} />
          <button className="text-link" onClick={() => inspect(answer.id)}>
            <BookOpen />
            查看题库解析
          </button>
        </section>
      ))}
    </div>
  );
}
