import { useEffect, useState } from "react";
import {
  ArrowUpRight,
  Bell,
  BookOpen,
  Bookmark,
  CalendarDays,
  ChartNoAxesColumn,
  Check,
  ChevronDown,
  ClipboardPenLine,
  FileText,
  FlaskConical,
  Github,
  History,
  LayoutDashboard,
  Menu,
  MessagesSquare,
  PanelLeft,
  RotateCcw,
  Search,
  Settings,
  Sparkles,
  X,
} from "lucide-react";
import { Link, Navigate, Route, Routes, useLocation, useNavigate } from "react-router";
import logo from "./assets/logo.svg";
import avatar from "./assets/avatar.webp";
import { restore, restoreScene, sceneKey, seed, stateKey, day, type Demo, type DemoScene } from "./model";
import type { Bank } from "./questions";
import { Modal, Workspace, useWorkspace, type Panel, type Launch, type Task } from "./workspace";
import { Dashboard, Plan, Progress } from "./Dashboard";
import { Library, Detail, SearchBox, Tutor, Resume } from "./Learning";
import { Training, ReportPage, Setup } from "./Training";

const navigation = [
  {
    group: "",
    links: [
      ["/", "工作台", LayoutDashboard],
      ["/tutor", "AI 导师", Sparkles],
      ["/plan", "学习计划", CalendarDays],
    ],
  },
  {
    group: "面试训练",
    links: [
      ["/resume", "简历分析", FileText],
      ["/practice", "专项刷题", ClipboardPenLine],
      ["/mock", "模拟面试", MessagesSquare],
      ["/review", "错题复习", History],
    ],
  },
  {
    group: "学习资源",
    links: [
      ["/bank", "知识题库", BookOpen],
      ["/saved", "我的收藏", Bookmark],
      ["/progress", "学习报告", ChartNoAxesColumn],
    ],
  },
] as const;

function Shell({ children }: { children: React.ReactNode }) {
  const { data, open, update } = useWorkspace();
  const [collapsed, setCollapsed] = useState(false);
  const [mobile, setMobile] = useState(false);
  const { pathname } = useLocation();
  const active = pathname.startsWith("/report/")
    ? "/progress"
    : pathname === "/session"
    ? "/" + (data.session?.mode === "project" ? "resume" : data.session?.mode)
    : pathname;
  const label = navigation.flatMap((g) => [...g.links]).find((link) => active === link[0])?.[1];
  useEffect(() => {
    document.title = (label || "工作台") + " · InterviewTutor";
    setMobile(false);
    window.scrollTo(0, 0);
  }, [pathname, label]);
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setMobile(false);
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && !document.querySelector('[role="dialog"]')) {
        e.preventDefault();
        open("search");
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  return (
    <div className={"shell" + (collapsed ? " collapsed" : "") + (mobile ? " mobile-open" : "")}>
      {mobile && <button className="veil nav-veil" onClick={() => setMobile(false)} aria-label="收起菜单" />}
      <aside className="sidebar">
        <Link to="/" className="brand" onClick={() => setMobile(false)}>
          <img src={logo} alt="" />
          <span>InterviewTutor</span>
        </Link>
        <button className="icon-btn mobile close-menu" aria-label="关闭菜单" onClick={() => setMobile(false)}>
          <X />
        </button>
        <nav>
          {navigation.map(({ group, links }) => (
            <div key={group} className="nav-group">
              {group && <div className="nav-label">{group}</div>}
              {links.map(([to, text, Icon]) => (
                <Link
                  to={to}
                  title={text}
                  key={to}
                  aria-current={active === to ? "page" : undefined}
                  onClick={() => setMobile(false)}
                >
                  <Icon size={19} />
                  <span>{text}</span>
                  {to === "/review" && data.mistakes.length > 0 && <b>{data.mistakes.length}</b>}
                </Link>
              ))}
            </div>
          ))}
        </nav>
        <div className="nav-footer">
          <a
            href="https://github.com/lihongyuan99/InterviewTutor"
            target="_blank"
            rel="noreferrer"
            title="项目源码"
          >
            <Github size={19} />
            <span>项目源码</span>
            <ArrowUpRight size={15} />
          </a>
          <button
            title="偏好设置"
            onClick={() => {
              setMobile(false);
              open("account");
            }}
          >
            <Settings size={19} />
            <span>偏好设置</span>
          </button>
        </div>
      </aside>
      <div className="frame">
        <header className="top">
          <button
            className="icon-btn desktop"
            onClick={() => setCollapsed(!collapsed)}
            aria-label={collapsed ? "展开侧栏" : "收起侧栏"}
          >
            <PanelLeft size={19} />
          </button>
          <button className="icon-btn mobile" aria-label="打开菜单" onClick={() => setMobile(true)}>
            <Menu size={22} />
          </button>
          <div className="sep desktop" />
          <strong>{label}</strong>
          <button className="demo-label" onClick={() => open("about")}>
            <FlaskConical size={14} />
            演示模式
          </button>
          <button className="search-btn" onClick={() => open("search")} aria-label="搜索题库">
            <Search size={17} />
            <span>搜索题目、知识点</span>
            <kbd>⌘ K</kbd>
          </button>
          <button
            className="icon-btn bell"
            aria-label="消息通知"
            onClick={() => {
              update({ read: true });
              open("alerts");
            }}
          >
            <Bell size={20} />
            {!data.read && <i />}
          </button>
          <div className="sep" />
          <button className="profile" onClick={() => open("account")} aria-label="个人设置">
            <img src={avatar} alt="" />
            <span>{data.name}</span>
            <ChevronDown size={15} />
          </button>
        </header>
        <main className="workbench-content">{children}</main>
      </div>
    </div>
  );
}

function SettingsPanel({ panel, scene, selectScene }: { panel: Panel; scene: DemoScene; selectScene: (scene: DemoScene) => void }) {
  const { data, open, update } = useWorkspace();
  const [goal, setGoal] = useState(data.goal);
  const [name, setName] = useState(data.name);
  const navigate = useNavigate();
  const close = () => open(null);
  if (panel === "search")
    return (
      <Modal title="搜索题库" close={close} wide>
        <SearchBox />
      </Modal>
    );
  if (panel === "alerts")
    return (
      <Modal title="消息通知" close={close}>
        <div className="stack">
          {data.mistakes.length > 0 && (
            <Link className="notice" onClick={close} to="/review">
              <History />有 {data.mistakes.length} 道错题等你复习
            </Link>
          )}
          <Link className="notice" onClick={close} to="/plan">
            <CalendarDays />
            今日计划已更新，查看学习任务
          </Link>
          <Link className="notice" onClick={close} to="/progress">
            <ChartNoAxesColumn />
            查看最新能力雷达与学习建议
          </Link>
        </div>
      </Modal>
    );
  if (panel === "reset")
    return (
      <Modal title="重置演示进度？" close={close}>
        <p>这会清除当前场景的答题记录、收藏和设置，并恢复该场景的初始状态；另一个场景不受影响。</p>
        <div className="actions">
          <button className="secondary" onClick={close}>
            取消
          </button>
          <button
            className="primary"
            onClick={() => {
              update({ ...seed(scene), session: undefined });
              navigate("/");
              close();
            }}
          >
            确认重置
          </button>
        </div>
      </Modal>
    );
  if (panel === "about")
    return (
      <Modal title="关于演示模式" close={close}>
        <div className="stack">
          <p>这里的目标、简历和示例训练均为虚构。两个场景的练习进度分别保存在当前浏览器，切换不会清空记录。</p>
          <div className="scene-picker" role="group" aria-label="演示场景">
            <button className={scene === "examples" ? "primary" : "secondary"} aria-pressed={scene === "examples"} type="button"
              onClick={() => { close(); selectScene("examples"); navigate("/"); }}>带示例历史</button>
            <button className={scene === "blank" ? "primary" : "secondary"} aria-pressed={scene === "blank"} type="button"
              onClick={() => { close(); selectScene("blank"); navigate("/"); }}>从零体验</button>
          </div>
          <p className="muted">带示例历史可直接查看训练报告、最近七天记录并复习原题。从零体验不会预置训练或收藏。</p>
          <div>
            <h3>快速体验一次「发现缺口 → 回练」</h3>
            <ol>
              <li>开始技术一面，填入任意一份示例回答，完成三题。</li>
              <li>打开报告，找到第一题的缺失要点，再点「复习本场错题」。</li>
              <li>对照前后两次回答，看看补进哪条证据能改善结果。</li>
            </ol>
          </div>
          <p>AI 导师按关键词查找题库原文。精选题使用本地要点评分，其余题支持对照自评。这里不会调用大模型。</p>
          <details>
            <summary>完整项目如何实现面试训练？</summary>
            <p>
              FastAPI 管理目标与答题状态，LangGraph
              调度讲解、评审和追问。知识学习结合关键词和向量召回，训练会话则绑定题库快照，保证答题和复盘使用相同版本。
            </p>
            <a
              className="text-link"
              href="https://github.com/lihongyuan99/InterviewTutor#核心技术实现"
              target="_blank"
              rel="noreferrer"
            >
              查看架构与代码
              <ArrowUpRight />
            </a>
          </details>
          <a className="text-link" href="./NOTICE.txt" target="_blank" rel="noreferrer">
            题库来源与许可 · zero2Agent
            <ArrowUpRight />
          </a>
          <div className="actions">
            <button className="secondary" onClick={() => open("reset")}>
              <RotateCcw />
              重置演示
            </button>
            <button className="primary" onClick={() => { close(); navigate("/mock"); }}>
              去模拟面试
            </button>
          </div>
        </div>
      </Modal>
    );
  if (panel === "goal" || panel === "account")
    return (
      <Modal title={panel === "goal" ? "编辑面试目标" : "偏好设置"} close={close}>
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            update({ name: name.trim(), goal: { ...goal, role: goal.role.trim(), company: goal.company.trim() } });
            close();
          }}
        >
          {panel === "account" && (
            <label>
              显示名称
              <input required maxLength={8} value={name} onChange={(e) => setName(e.target.value)} />
            </label>
          )}
          <label>
            目标岗位
            <input
              required
              maxLength={26}
              value={goal.role}
              onChange={(e) => setGoal({ ...goal, role: e.target.value })}
            />
          </label>
          <label>
            目标公司
            <input
              required
              maxLength={16}
              value={goal.company}
              onChange={(e) => setGoal({ ...goal, company: e.target.value })}
            />
          </label>
          <label>
            面试日期
            <input
              required
              type="date"
              min={day()}
              value={goal.date}
              onChange={(e) => setGoal({ ...goal, date: e.target.value })}
            />
          </label>
          <p className="muted">修改目标会更新工作台和面试标题，保留现有训练进度与示例题单。</p>
          <div className="actions">
            {panel === "account" && (
              <button type="button" className="secondary" onClick={() => open("reset")}>
                <RotateCcw />
                重置演示
              </button>
            )}
            <button className="primary" disabled={!goal.company.trim() || !name.trim() || !goal.role.trim()}>
              保存修改
            </button>
          </div>
        </form>
      </Modal>
    );
  return null;
}

export function App({ bank }: { bank: Bank }) {
  const [scene, setScene] = useState(restoreScene);
  function selectScene(next: DemoScene) {
    try { localStorage.setItem(sceneKey, next); } catch { /* optional persistence */ }
    setScene(next);
  }
  return <DemoWorkspace key={scene} bank={bank} scene={scene} selectScene={selectScene} />;
}

function DemoWorkspace({ bank, scene, selectScene }: { bank: Bank; scene: DemoScene; selectScene: (scene: DemoScene) => void }) {
  const [data, setData] = useState(() => restore(bank, scene));
  const [volatile, setVolatile] = useState(false);
  const [panel, open] = useState<Panel>(null);
  const [detail, setDetail] = useState<{ id: string; task?: string }>();
  const [pending, setPending] = useState<Launch>();
  const navigate = useNavigate();
  const location = useLocation();
  useEffect(() => {
    try {
      localStorage.setItem(stateKey(scene), JSON.stringify(data));
    } catch {
      setVolatile(true);
    }
  }, [data, scene]);
  useEffect(() => {
    open(null);
    setDetail(undefined);
    setPending(undefined);
  }, [location]);
  const update = (changes: Partial<Demo>) => setData((prev) => ({ ...prev, ...changes }));
  const inspect = (id: string, task?: string) => {
    open(null);
    setDetail({ id, task });
  };
  function launch(entry: Launch) {
    update({ session: { ...entry, answers: [], index: 0, draft: "" } });
    setPending(undefined);
    navigate("/session");
  }
  function start(entry: Launch) {
    open(null);
    setDetail(undefined);
    if (!entry.ids.length) return navigate("/review");
    if (!data.session) return launch(entry);
    if (entry.mode === data.session.mode && entry.ids.join() === data.session.ids.join()) navigate("/session");
    else setPending(entry);
  }
  function run(task: Task) {
    if ("mode" in task) start({ ids: [...task.ids], title: task.title, mode: task.mode, task: task.key });
    else inspect(task.ids[0], task.key);
  }
  return (
    <Workspace.Provider value={{ bank, data, update, open, inspect, start, run }}>
      <Shell>
        {volatile && (
          <div role="status" className="notice">
            当前浏览器无法保存进度，刷新后将丢失本次更改。
          </div>
        )}
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/plan" element={<Plan />} />
          <Route path="/progress" element={<Progress />} />
          <Route path="/report/:time" element={<ReportPage />} />
          <Route path="/tutor" element={<Tutor />} />
          <Route path="/resume" element={<Resume />} />
          <Route path="/mock" element={<Setup mock />} />
          <Route path="/practice" element={<Setup />} />
          <Route
            path="/session"
            element={data.session ? <Training key={data.session.ids.join()} /> : <Navigate to="/" replace />}
          />
          {["bank", "saved", "review"].map((view) => (
            <Route key={view} path={"/" + view} element={<Library key={view} view={view} />} />
          ))}
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Shell>
      {panel && <SettingsPanel key={panel} panel={panel} scene={scene} selectScene={selectScene} />}
      {detail && <Detail {...detail} close={() => setDetail(undefined)} />}
      {pending && (
        <Modal title="有一场训练尚未完成" close={() => setPending(undefined)}>
          <p>
            继续「{data.session?.title}」，或放弃本场进度并开始「{pending.title}」。
          </p>
          <div className="actions">
            <button className="secondary" onClick={() => launch(pending)}>
              放弃并开始新训练
            </button>
            <button
              className="primary"
              onClick={() => {
                setPending(undefined);
                navigate("/session");
              }}
            >
              <Check />
              继续原训练
            </button>
          </div>
        </Modal>
      )}
    </Workspace.Provider>
  );
}
