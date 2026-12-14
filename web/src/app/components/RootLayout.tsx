import { useEffect, useState } from "react";
import { Link, Outlet, useLocation, useMatch, useSearchParams } from "react-router";
import { Bell, ChevronDown, Menu, Moon, PanelLeft, PanelRight, Search, Sun } from "lucide-react";
import avatar from "../../../demo/assets/avatar.webp";
import { WorkspaceSidebar, GoalManager, sections } from "./WorkspaceSidebar";
import { WorkspacePanel } from "./WorkspacePanel";
import { SettingsPage } from "./SettingsPage";
import { QuestionBank } from "./QuestionBank";
import { WorkDialog } from "./WorkDialog";
import { rememberActiveGoal, useGoal, useGoalPlan, useGoalProgress } from "../../lib/goals";
import { EVENT_OPEN_SETTINGS } from "../../lib/events";
import { useTheme } from "../../lib/useTheme";

export interface WorkspaceOutletContext {
  isPanelOpen: boolean;
  setIsPanelOpen: (open: boolean) => void;
  manageGoals: () => void;
}

export function RootLayout() {
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const { goalId, section } = useMatch("/goals/:goalId/:section")?.params ?? {};
  const { data: goal } = useGoal(goalId);
  const { data: plan } = useGoalPlan(goalId);
  const { data: progress } = useGoalProgress(goalId);
  const count = progress?.review_queue?.length || 0;
  const isHome = section === "workspace";
  const [panel, setPanel] = useState<"goals" | "search" | "alerts" | "settings" | null>(null);
  const [isPanelOpen, setPanelOpenState] = useState(false);
  const [mobile, setMobile] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const { theme, toggleTheme } = useTheme();
  const pageName =
    sections.flatMap((g) => [...g.links]).find(([key]) => key === section)?.[1] ??
    (section === "notes"
      ? "学习笔记"
      : location.pathname === "/goals/new"
      ? "新建面试目标"
      : goalId
      ? "工作台"
      : "InterviewTutor");
  const close = () => {
    setPanel(null);
    if (searchParams.get("settings") === "open") {
      const next = new URLSearchParams(searchParams);
      next.delete("settings");
      setSearchParams(next, { replace: true });
    }
  };
  const manageGoals = () => setPanel("goals");
  const panelKey = "interviewtutor.contextPanel." + goalId;

  useEffect(() => {
    setMobile(false);
    setPanel(new URLSearchParams(location.search).get("settings") === "open" ? "settings" : null);
    setPanelOpenState(Boolean(goalId && !isHome && localStorage.getItem(panelKey) === "open"));
    document.title = pageName + " · InterviewTutor";
  }, [location.pathname, location.search, pageName, goalId, isHome, panelKey]);

  useEffect(() => {
    if (goal?.status === "active") rememberActiveGoal(goal.id);
  }, [goal]);

  useEffect(() => {
    const openSettings = () => setPanel("settings");
    function keyboard(e: KeyboardEvent) {
      if (e.key === "Escape") setMobile(false);
      if (
        goalId &&
        !panel &&
        (e.metaKey || e.ctrlKey) &&
        e.key.toLowerCase() === "k" &&
        !document.querySelector('[role="dialog"]')
      ) {
        e.preventDefault();
        setPanel("search");
      }
    }
    window.addEventListener(EVENT_OPEN_SETTINGS, openSettings);
    window.addEventListener("keydown", keyboard);
    return () => {
      window.removeEventListener(EVENT_OPEN_SETTINGS, openSettings);
      window.removeEventListener("keydown", keyboard);
    };
  }, [goalId, panel]);

  function setIsPanelOpen(open: boolean) {
    setPanelOpenState(open);
    if (goalId && !isHome) localStorage.setItem(panelKey, open ? "open" : "closed");
  }

  return (
    <div
      className={"shell live" + (collapsed && goalId ? " collapsed" : "") + (mobile ? " mobile-open" : "")}
      data-context-panel={isPanelOpen ? "open" : "closed"}
    >
      <WorkspaceSidebar
        active={section}
        reviewCount={count}
        onManage={manageGoals}
        onOpenSettings={() => setPanel("settings")}
        mobileOpen={mobile}
        onMobileOpenChange={setMobile}
      />
      {mobile && <button className="nav-shade" aria-label="收起菜单" onClick={() => setMobile(false)} />}
      <div className="frame">
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="top">
            {goalId && (
              <>
                <button
                  className="icon-btn desktop"
                  aria-label={collapsed ? "展开侧栏" : "收起侧栏"}
                  onClick={() => setCollapsed(!collapsed)}
                >
                  <PanelLeft size={19} />
                </button>
                <div className="sep desktop" />
              </>
            )}
            <button className="icon-btn mobile" aria-label="打开导航" onClick={() => setMobile(true)}>
              <Menu size={21} />
            </button>
            <strong>{pageName}</strong>
            {goalId && !isHome && (
              <button className="goal-crumb desktop" onClick={manageGoals}>
                {goal?.title}
              </button>
            )}
            {goalId ? (
              <button className="search-btn" onClick={() => setPanel("search")} aria-label="搜索题库">
                <Search size={17} />
                <span>搜索题目、知识点</span>
                <kbd>⌘ K</kbd>
              </button>
            ) : (
              <div className="ml-auto" />
            )}
            {goalId && (
              <button className="icon-btn bell" aria-label="学习提醒" onClick={() => setPanel("alerts")}>
                <Bell size={19} />
                {(count > 0 || plan?.draft_plan) && <i />}
              </button>
            )}
            <button className="icon-btn" onClick={toggleTheme} title={theme === "light" ? "深色模式" : "浅色模式"}>
              {theme === "light" ? <Moon size={18} /> : <Sun size={18} />}
            </button>
            {goalId && (
              <button
                className="icon-btn"
                aria-label={isPanelOpen ? "收起目标面板" : "打开目标面板"}
                aria-expanded={isPanelOpen}
                onClick={() => setIsPanelOpen(!isPanelOpen)}
              >
                <PanelRight size={19} />
              </button>
            )}
            <div className="sep" />
            <button className="profile" onClick={manageGoals} aria-label="切换目标">
              <img src={avatar} alt="" />
              <span>我的目标</span>
              <ChevronDown size={15} />
            </button>
          </header>
          <main className="min-h-0 flex-1 overflow-hidden" key={goalId}>
            <Outlet context={{ isPanelOpen, setIsPanelOpen, manageGoals } satisfies WorkspaceOutletContext} />
          </main>
        </div>
        {goalId && isPanelOpen && (
          <>
            <button
              className="fixed inset-0 z-40 bg-black/30 xl:hidden"
              aria-label="收起面板"
              onClick={() => setIsPanelOpen(false)}
            />
            <WorkspacePanel key={goalId} goalId={goalId} open onClose={() => setIsPanelOpen(false)} />
          </>
        )}
      </div>
      {panel === "goals" && (
        <WorkDialog title="我的面试目标" close={close}>
          <GoalManager close={close} />
        </WorkDialog>
      )}
      {panel === "search" && goalId && (
        <WorkDialog title="搜索题库" close={close} wide>
          <QuestionBank quick onNavigate={close} />
        </WorkDialog>
      )}
      {panel === "alerts" && goalId && (
        <WorkDialog title="学习提醒" close={close}>
          <div className="grid gap-3 text-sm">
            {plan?.draft_plan && (
              <Link onClick={close} className="hint-link" to={`/goals/${goalId}/plan`}>
                有一份学习计划草案等待确认
              </Link>
            )}
            {count > 0 && (
              <Link onClick={close} className="hint-link" to={`/goals/${goalId}/review`}>
                有 {count} 道题已到复习时间
              </Link>
            )}
            {!count && !plan?.draft_plan && <p className="py-4 text-center text-slate-500">暂时没有待处理的提醒</p>}
          </div>
        </WorkDialog>
      )}
      <SettingsPage open={panel === "settings"} onOpenChange={(show) => (show ? setPanel("settings") : close())} />
    </div>
  );
}
