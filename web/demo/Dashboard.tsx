import { MetricCards, SkillRadar } from "../src/shared/Charts";
import { Link } from "react-router";
import {
  ArrowRight,
  BookOpen,
  Building2,
  CalendarDays,
  Check,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  ClipboardCheck,
  Clock3,
  FileText,
  History,
  ListChecks,
  MessagesSquare,
  Sparkles,
  Target,
  Video,
  type LucideIcon,
} from "lucide-react";
import { day, recentActivity, retentionPractice, scoreOf, stats, tasks } from "./model";
import { guides } from "./questions";
import { More, useWorkspace, type Task } from "./workspace";

function Goal() {
  const { data, open, run } = useWorkspace();
  const { goal, session } = data;
  const days = (Date.parse(goal.date) - Date.parse(day())) / 86400000;
  return (
    <section className="hero">
      <button className="goal-label" onClick={() => open("goal")}>
        <Target size={17} />
        当前面试目标
        <ChevronDown size={15} />
      </button>
      <h1>{goal.role}</h1>
      <div className="goal-details">
        <span>
          <Building2 />
          {goal.company}
        </span>
        <i />
        <span>
          <CalendarDays />
          {days > 0 ? (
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
      <div className="hero-actions">
        {session ? (
          <Link className="primary" to="/session">
            <ArrowRight />
            继续{session.mode === "mock" ? "模拟面试" : "训练"}
          </Link>
        ) : (
          <button className="primary" onClick={() => run(tasks(data)[2])}>
            <Video />
            开始模拟面试
          </button>
        )}
        <Link to="/tutor" className="secondary">
          <Sparkles />
          咨询 AI 导师
        </Link>
      </div>
    </section>
  );
}

function Metrics() {
  const { data, bank } = useWorkspace();
  const activity = recentActivity(data, bank);
  return (
    <MetricCards
      values={stats(data, bank)}
      renderChart={(index, color) => {
        if (!data.reports.length) return null;
        const points = activity.flatMap((entry, i) => {
          const value = entry.metrics[index];
          return value === null ? [] : [[2 + i * 15.8, value]];
        });
        if (points.length < 2) return null;
        const high = Math.max(1, ...points.map(([, y]) => y));
        const low = Math.min(...points.map(([, y]) => y));
        const curve = points.map(([x, y], i) =>
          (i ? "L" : "M") + x.toFixed(1) + " " + (32 - 27 * (y - low) / Math.max(1, high - low)).toFixed(1)).join(" ");
        return (
          <svg className="spark" viewBox="0 0 100 45" aria-hidden>
            <defs>
              <linearGradient id={color} x1="0" y1="0" x2="0" y2="1">
                <stop stopColor="currentColor" stopOpacity=".22" />
                <stop offset="1" stopColor="currentColor" stopOpacity="0" />
              </linearGradient>
            </defs>
            <path d={curve + " L" + points[points.length - 1][0] + " 44 H" + points[0][0] + " Z"} fill={"url(#" + color + ")"} />
            <path d={curve} fill="none" stroke="currentColor" strokeLinecap="round" strokeWidth="2.4" />
          </svg>
        );
      }}
    />
  );
}

const taskStyle: Record<string, [LucideIcon, string, string]> = {
  learn: [BookOpen, "blue", "学习"],
  rag: [ListChecks, "purple", "刷题"],
  mock: [MessagesSquare, "green", "面试"],
  review: [History, "orange", "复习"],
  project: [FileText, "purple", "深挖"],
  tools: [ClipboardCheck, "green", "刷题"],
  agents: [BookOpen, "blue", "学习"],
  evaluate: [ClipboardCheck, "green", "刷题"],
};

function TaskRow({ task, next }: { task: Task; next: boolean }) {
  const { data, run } = useWorkspace();
  const [Icon, color, verb] = taskStyle[task.key];
  const done = data.completed.includes(task.key);
  const resume = data.session?.task === task.key;
  return (
    <button className="task" onClick={() => run(task)}>
      <span className={"tile " + color}>
        <Icon size={21} />
      </span>
      <span className="task-copy">
        <strong>{task.title}</strong>
        <span>
          {task.type}
          <i />
          <Clock3 size={13} />
          {task.mins} 分钟
        </span>
      </span>
      {done && !resume ? (
        <span className="done">
          <CircleCheck size={16} />
          已完成
        </span>
      ) : (
        <span className={next ? "primary" : "secondary"}>
          {resume ? "继续" : "开始"}
          {verb}
        </span>
      )}
    </button>
  );
}

function TaskList({ extra = false, compact = false }) {
  const { data } = useWorkspace();
  const list = extra ? tasks(data).slice(4) : tasks(data).slice(0, 4);
  const next = list.find((t) => !data.completed.includes(t.key));
  const completed = list.filter((t) => data.completed.includes(t.key)).length;
  return (
    <section className="card task-list">
      <div className="section-title">
        <h2>{extra ? "拓展训练" : "今日计划"}</h2>
        <span className="task-count">
          {completed} / {list.length}
        </span>
        {compact && <More to="/plan">全部计划</More>}
      </div>
      {list.map((task) => (
        <TaskRow key={task.key} task={task} next={task === next} />
      ))}
    </section>
  );
}

function Radar({ compact = false }: { compact?: boolean }) {
  const { data, bank } = useWorkspace();
  const { skills } = stats(data, bank);
  if (!skills.some((skill) => skill.count)) {
    return <section className="card radar stack">
      <div className="section-title"><h2>能力雷达</h2></div>
      <p>还没有可计算的答题记录。完成一次练习后，这里会显示练过的维度。</p>
      <Link to="/practice" className="secondary">开始练习 <ArrowRight size={15} /></Link>
    </section>;
  }
  return <SkillRadar skills={skills} report={compact ? "/progress" : undefined} />;
}

function HistoryList({ compact = false }: { compact?: boolean }) {
  const { data } = useWorkspace();
  if (!data.reports.length) return null;
  return (
    <section className="card">
      <div className="section-title">
        <h2>训练记录</h2>
        {compact && <More to="/progress">查看全部</More>}
      </div>
      {(compact ? data.reports.slice(0, 4) : data.reports).map((r) => (
        <Link key={r.time} to={"/report/" + r.time} className="task">
          <span className="tile blue">
            <ClipboardCheck size={20} />
          </span>
          <span className="task-copy">
            <strong>{r.title}</strong>
            <span>{r.example && "示例记录 · "}{new Date(r.time).toLocaleString("zh-CN")}</span>
          </span>
          <b>{scoreOf(r)} 分</b>
          <ChevronRight size={16} />
        </Link>
      ))}
    </section>
  );
}

export function Dashboard() {
  return (
    <div className="dashboard">
      <Goal />
      <Metrics />
      <div className="split">
        <TaskList compact />
        <Radar compact />
      </div>
      <HistoryList compact />
    </div>
  );
}

export function Plan() {
  const { data, open } = useWorkspace();
  return (
    <div className="dashboard">
      <div className="page-intro">
        <div>
          <h1>{data.goal.role}</h1>
          <p>
            {data.goal.company} · 面试日期 {data.goal.date}
          </p>
        </div>
        <button className="secondary" onClick={() => open("goal")}>
          <Target />
          编辑目标
        </button>
      </div>
      <TaskList />
      <TaskList extra />
    </div>
  );
}

function ActivityCalendar() {
  const { data, bank } = useWorkspace();
  const activity = recentActivity(data, bank);
  return <section className="card demo-activity">
    <div className="section-title"><h2>近 7 天训练</h2></div>
    <div className="demo-activity-grid">
      {activity.map(({ date, count, mostRecentReport }) => {
        const label = date.slice(5).replace("-", "/");
        return mostRecentReport ? <Link key={date} to={"/report/" + mostRecentReport} aria-label={label + "完成" + count + "题，查看当天最近报告"}>
          <b>{count} 题</b><span>{label}</span>
        </Link> : <div key={date}><b>—</b><span>{label}</span></div>;
      })}
    </div>
    <p className="muted">按本地日期统计已完成的答题次数，同一道题的回练按另一次答题计。</p>
  </section>;
}

function NextReview() {
  const { data, bank, start } = useWorkspace();
  const found = retentionPractice(data);
  if (!found) return null;
  const { answer, report } = found;
  const question = bank[answer.id];
  return <section className="card stack demo-next-review">
    <div className="section-title"><h2>下一步：补一道错题</h2></div>
    <div>
      <strong>{question.title}</strong>
      <p className="muted">最近一次低分作答：{answer.score} 分 · {question.dimension_label}</p>
      <p>{guides[answer.id]?.tip || "先独立复述思路，再用原题解析核对遗漏的条件和取舍。"}</p>
    </div>
    <div className="actions">
      <Link to={"/report/" + report.time} className="secondary">查看这场报告</Link>
      <button type="button" className="primary"
        onClick={() => start({ title: "补练 · " + question.dimension_label, ids: [answer.id], mode: "review" })}>
        回练这道原题 <ArrowRight size={15} />
      </button>
    </div>
  </section>;
}

export function Progress() {
  const { data, bank } = useWorkspace();
  const { skills } = stats(data, bank);
  return (
    <div className="dashboard">
      <div className="page-intro">
        <div>
          <h1>学习报告</h1>
          <p>各维度只使用本场景最近 5 次作答；没有记录的维度标为待练习。</p>
        </div>
      </div>
      <Metrics />
      <ActivityCalendar />
      <NextReview />
      <div className="split">
        <section className="card">
          <div className="section-title">
            <h2>优先补强方向</h2>
            <More to="/review">错题复习</More>
          </div>
          {skills
            .sort((a, b) => Number(!a.count) - Number(!b.count) || a.value - b.value)
            .map((s) => (
              <Link className="skill" key={s.label} to={"/bank?dim=" + s.dimension}>
                {s.label}
                <span>
                  <i style={{ width: s.value + "%" }} />
                </span>
                <b>{s.count ? s.value + "%" : "待练习"}</b>
                <ChevronRight size={15} />
              </Link>
            ))}
        </section>
        <Radar />
      </div>
      <HistoryList />
      {!data.reports.length && (
        <Link to="/mock" className="notice">
          <Check />
          完成模拟面试，即可在这里查看逐题反馈。
          <ArrowRight />
        </Link>
      )}
    </div>
  );
}
