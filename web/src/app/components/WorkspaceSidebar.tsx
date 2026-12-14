import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  Bookmark,
  Brain,
  CalendarDays,
  ChartNoAxesColumn,
  ChevronDown,
  ChevronRight,
  ClipboardPenLine,
  FileText,
  History,
  LayoutDashboard,
  Library,
  MessagesSquare,
  MoreHorizontal,
  Plus,
  RotateCcw,
  Settings,
  Sparkles,
  Target,
  Trash2,
  X,
} from "lucide-react";
import logo from "../../../demo/assets/logo.svg";
import { deleteTask, updateTask, updateTaskStatus } from "../../lib/tasks-api";
import { goalKeys, rememberActiveGoal, useTasks, type GoalTask } from "../../lib/goals";
import { notifyError } from "../../lib/toast";
import { WorkDialog } from "./WorkDialog";

export const sections = [
  {
    group: "",
    links: [
      ["workspace", "工作台", LayoutDashboard],
      ["tutor", "AI 导师", Sparkles],
      ["plan", "学习计划", CalendarDays],
    ],
  },
  {
    group: "面试训练",
    links: [
      ["resume", "简历分析", FileText],
      ["practice", "专项刷题", ClipboardPenLine],
      ["diagnostic", "能力诊断", Brain],
      ["mock", "模拟面试", MessagesSquare],
      ["review", "错题复习", History],
    ],
  },
  {
    group: "学习资源",
    links: [
      ["bank", "知识题库", Library],
      ["saved", "我的收藏", Bookmark],
      ["progress", "学习报告", ChartNoAxesColumn],
    ],
  },
] as const;

export function WorkspaceSidebar({
  onOpenSettings,
  onManage,
  mobileOpen,
  onMobileOpenChange,
  active,
  reviewCount,
}: {
  onOpenSettings: () => void;
  onManage?: () => void;
  mobileOpen: boolean;
  onMobileOpenChange: (open: boolean) => void;
  active?: string;
  reviewCount?: number;
}) {
  const { goalId } = useParams();
  const close = () => onMobileOpenChange(false);
  return (
    <aside className="sidebar">
      <Link className="brand" to="/" onClick={close}>
        <img src={logo} alt="" />
        <span>InterviewTutor</span>
      </Link>
      <button className="icon-btn mobile close-menu" aria-label="关闭导航" onClick={close}>
        <X size={19} />
      </button>
      <nav>
        {goalId ? (
          sections.map(({ group, links }) => (
            <div key={group} className="nav-group">
              {group && <div className="nav-label">{group}</div>}
              {links.map(([key, label, Icon]) => (
                <Link
                  key={key}
                  to={`/goals/${goalId}/${key}`}
                  onClick={close}
                  title={label}
                  aria-label={label}
                  aria-current={active === key ? "page" : undefined}
                >
                  <Icon size={19} />
                  <span>{label}</span>
                  {key === "review" && !!reviewCount && <b>{reviewCount}</b>}
                </Link>
              ))}
            </div>
          ))
        ) : (
          <GoalManager close={close} />
        )}
      </nav>
      <div className="nav-footer workspace-bottom-dock" data-testid="workspace-sidebar-footer">
        {goalId && (
          <button
            title="管理目标"
            onClick={() => {
              close();
              onManage?.();
            }}
          >
            <Target size={19} />
            <span>管理目标</span>
          </button>
        )}
        <button
          title="偏好设置"
          onClick={() => {
            close();
            onOpenSettings();
          }}
        >
          <Settings size={19} />
          <span>偏好设置</span>
        </button>
      </div>
    </aside>
  );
}

export function GoalManager({ close }: { close: () => void }) {
  const { goalId } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { data: tasks = [] } = useTasks();
  const [archivedOpen, setArchivedOpen] = useState(false);
  const [menuId, setMenuId] = useState<string | null>(null);
  const [editing, setEditing] = useState<GoalTask | null>(null);
  const [editRole, setEditRole] = useState("");
  const [editCompanies, setEditCompanies] = useState("");
  const [date, setDate] = useState("");
  const [saving, setSaving] = useState(false);

  const goals = useMemo(
    () => tasks.filter((item) => item.kind === "interview_goal" && item.status === "active"),
    [tasks],
  );
  const archivedGoals = useMemo(
    () => tasks.filter((item) => item.kind === "interview_goal" && item.status === "archived"),
    [tasks],
  );

  const invalidate = async (id?: string) => {
    await queryClient.invalidateQueries({ queryKey: goalKeys.tasks });
    if (id) await queryClient.invalidateQueries({ queryKey: goalKeys.goal(id) });
  };

  const openEdit = (goal: GoalTask) => {
    setMenuId(null);
    setEditing(goal);
    setDate(goal.interview_date || "");
    setEditRole(goal.target_role || "");
    setEditCompanies(goal.target_companies?.join("、") ?? "");
  };

  const saveEdit = async () => {
    if (!editing || !editRole.trim()) return;
    setSaving(true);
    try {
      await updateTask(editing.id, {
        target_role: editRole.trim(),
        interview_date: date || null,
        target_companies: editCompanies
          .split(/[，,、]/)
          .map((item) => item.trim())
          .filter(Boolean),
      });
      await invalidate(editing.id);
      setEditing(null);
    } catch (error) {
      notifyError(error instanceof Error ? error.message : "更新目标失败");
    } finally {
      setSaving(false);
    }
  };

  const archiveGoal = async (goal: GoalTask) => {
    setMenuId(null);
    try {
      await updateTaskStatus(goal.id, { status: "archived" });
      await invalidate(goal.id);
      if (goal.id === goalId) navigate("/", { replace: true });
    } catch (error) {
      notifyError(error instanceof Error ? error.message : "归档失败");
    }
  };

  const restoreGoal = async (goal: GoalTask) => {
    setMenuId(null);
    try {
      await updateTaskStatus(goal.id, { status: "active" });
      await invalidate(goal.id);
      rememberActiveGoal(goal.id);
      navigate(`/goals/${goal.id}/workspace`);
      closeMobile();
    } catch (error) {
      notifyError(error instanceof Error ? error.message : "恢复失败");
    }
  };

  const deleteGoal = async (goal: GoalTask) => {
    setMenuId(null);
    if (!window.confirm(`确定删除“${goal.title}”吗？该操作不可撤销。`)) return;
    try {
      await deleteTask(goal.id);
      await invalidate(goal.id);
      if (goal.id === goalId) navigate("/", { replace: true });
    } catch (error) {
      notifyError(error instanceof Error ? error.message : "删除失败");
    }
  };

  const closeMobile = close;

  return (
    <>
      <Link to="/goals/new" className="primary mb-5 w-full" onClick={close}>
        <Plus size={16} />
        新建面试目标
      </Link>
      <div className="px-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-gray-400">最近目标</div>
      <div className="space-y-0.5">
        {goals.map((goal) => {
          const active = goal.id === goalId;
          return (
            <div key={goal.id} className="group relative">
              <Link
                to={`/goals/${goal.id}/workspace`}
                onClick={() => {
                  rememberActiveGoal(goal.id);
                  closeMobile();
                }}
                className={`flex items-center gap-2 rounded-lg py-2 pl-2.5 pr-8 text-sm ${
                  active
                    ? "bg-indigo-50 text-indigo-800 dark:bg-indigo-950/40 dark:text-indigo-200"
                    : "text-gray-600 hover:bg-white/70 dark:text-gray-300 dark:hover:bg-gray-900"
                }`}
              >
                <Target className={`h-4 w-4 shrink-0 ${active ? "text-indigo-600" : "text-gray-400"}`} />
                <span className="truncate">{goal.title}</span>
              </Link>
              <button
                onClick={() => setMenuId(menuId === goal.id ? null : goal.id)}
                className="absolute right-1.5 top-1.5 rounded-md p-1 text-gray-400 opacity-70 hover:bg-gray-200 hover:text-gray-700 hover:opacity-100 focus:opacity-100 dark:hover:bg-gray-700"
                aria-label={`管理 ${goal.title}`}
              >
                <MoreHorizontal className="h-4 w-4" />
              </button>
              {menuId === goal.id && (
                <div className="relative ml-auto z-20 w-36 overflow-hidden rounded-xl border border-gray-200 bg-white py-1 shadow-xl dark:border-gray-700 dark:bg-gray-800">
                  <button
                    onClick={() => openEdit(goal)}
                    className="w-full px-3 py-2 text-left text-xs text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700"
                  >
                    编辑目标
                  </button>
                  <button
                    onClick={() => void archiveGoal(goal)}
                    className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700"
                  >
                    <Archive className="h-3.5 w-3.5" />
                    归档
                  </button>
                  <button
                    onClick={() => void deleteGoal(goal)}
                    className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/30"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    删除
                  </button>
                </div>
              )}
            </div>
          );
        })}
        {goals.length === 0 && <div className="px-2.5 py-3 text-xs text-gray-400">还没有面试目标</div>}
      </div>

      <div className="mt-4 border-t border-gray-200 pt-3 dark:border-gray-800">
        <button
          onClick={() => setArchivedOpen(!archivedOpen)}
          className="flex w-full items-center gap-2 rounded-lg px-2 py-2 text-xs font-medium text-gray-500 hover:bg-white/70 dark:hover:bg-gray-900"
        >
          <Archive className="h-4 w-4" /> 已归档目标
          <span className="ml-auto text-[10px] text-gray-400">{archivedGoals.length}</span>
          {archivedOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        </button>
        {archivedOpen && (
          <div className="mt-1 space-y-0.5">
            {archivedGoals.map((goal) => (
              <div key={goal.id} className="group relative">
                <Link
                  to={`/goals/${goal.id}/workspace`}
                  onClick={closeMobile}
                  className="flex items-center gap-2 rounded-lg py-2 pl-2.5 pr-8 text-xs text-gray-500 hover:bg-white/70 dark:text-gray-400 dark:hover:bg-gray-900"
                >
                  <span className="truncate">
                    {goal.icon} {goal.title}
                  </span>
                </Link>
                <button
                  onClick={() => setMenuId(menuId === goal.id ? null : goal.id)}
                  className="absolute right-1.5 top-1.5 rounded-md p-1 text-gray-400 opacity-70 hover:bg-gray-200 hover:text-gray-700 hover:opacity-100 focus:opacity-100 dark:hover:bg-gray-700"
                  aria-label={`管理已归档目标 ${goal.title}`}
                >
                  <MoreHorizontal className="h-3.5 w-3.5" />
                </button>
                {menuId === goal.id && (
                  <div className="relative ml-auto z-20 w-36 overflow-hidden rounded-xl border border-gray-200 bg-white py-1 shadow-xl dark:border-gray-700 dark:bg-gray-800">
                    <button
                      onClick={() => void restoreGoal(goal)}
                      className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700"
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      恢复目标
                    </button>
                    <button
                      onClick={() => void deleteGoal(goal)}
                      className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/30"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      删除
                    </button>
                  </div>
                )}
              </div>
            ))}
            {archivedGoals.length === 0 && <div className="px-2.5 py-2 text-xs text-gray-400">暂无已归档目标</div>}
          </div>
        )}
      </div>
      {editing && (
        <WorkDialog title="编辑面试目标" close={() => setEditing(null)}>
          <form
            className="grid gap-4 text-sm"
            onSubmit={(e) => {
              e.preventDefault();
              void saveEdit();
            }}
          >
            <label>
              目标岗位
              <input
                className="workspace-input mt-2"
                required
                value={editRole}
                onChange={(e) => setEditRole(e.target.value)}
              />
            </label>
            <label>
              目标公司
              <input
                className="workspace-input mt-2"
                placeholder="多家公司用逗号分隔"
                value={editCompanies}
                onChange={(e) => setEditCompanies(e.target.value)}
              />
            </label>
            <label>
              面试日期
              <input
                className="workspace-input mt-2"
                type="date"
                value={date}
                onChange={(e) => setDate(e.target.value)}
              />
            </label>
            <div className="flex justify-end gap-3">
              <button type="button" className="secondary" onClick={() => setEditing(null)}>
                取消
              </button>
              <button disabled={saving || !editRole.trim()} className="primary">
                {saving ? "保存中…" : "保存修改"}
              </button>
            </div>
          </form>
        </WorkDialog>
      )}
    </>
  );
}
