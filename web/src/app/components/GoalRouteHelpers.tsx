import { Navigate, useLocation, useParams, useSearchParams } from "react-router";
import { LAST_ACTIVE_GOAL_KEY, selectDefaultInterviewGoal, useGoal, useTasks } from "../../lib/goals";

function LoadingRoute() {
  return <div className="flex h-full items-center justify-center text-sm text-gray-500">正在加载目标…</div>;
}

export function GoalLanding() {
  const { data: tasks, isLoading, isError, refetch } = useTasks();
  const [search] = useSearchParams();
  if (isLoading) return <LoadingRoute />;
  if (isError && !tasks)
    return (
      <div className="workspace-message">
        无法读取面试目标，请检查后端服务是否已启动。
        <button className="secondary" onClick={() => refetch()}>
          重新加载
        </button>
      </div>
    );
  const goal = selectDefaultInterviewGoal(tasks ?? [], localStorage.getItem(LAST_ACTIVE_GOAL_KEY));
  const path = goal ? `/goals/${goal.id}/workspace` : "/goals/new";
  return <Navigate to={search.get("settings") === "open" ? path + "?settings=open" : path} replace />;
}

export function LegacyTaskRedirect() {
  const { taskId } = useParams();
  const { data, isLoading } = useGoal(taskId);
  if (isLoading) return <LoadingRoute />;
  if (!data) return <Navigate to="/goals/new" replace />;
  return (
    <Navigate
      to={data.kind === "interview_goal" ? `/goals/${data.id}/workspace` : `/history/tasks/${data.id}`}
      replace
    />
  );
}

export function LegacyInterviewRedirect({ section }: { section: "practice" | "learn" | "progress" }) {
  const { data: tasks, isLoading } = useTasks();
  const { search, hash, state } = useLocation();
  if (isLoading) return <LoadingRoute />;
  const goal = selectDefaultInterviewGoal(tasks ?? [], localStorage.getItem(LAST_ACTIVE_GOAL_KEY));
  return <Navigate to={goal ? { pathname: `/goals/${goal.id}/${section}`, search, hash } : "/goals/new"} state={state} replace />;
}
