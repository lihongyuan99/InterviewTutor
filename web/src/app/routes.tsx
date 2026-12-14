import { createBrowserRouter, Navigate } from "react-router";
import { RootLayout } from "./components/RootLayout";
import { Dashboard, PlanPage } from "./components/Dashboard";
import { QuestionBank } from "./components/QuestionBank";
import { GoalCreatePage } from "./components/GoalCreatePage";
import { GoalLanding, LegacyInterviewRedirect, LegacyTaskRedirect } from "./components/GoalRouteHelpers";
import type { GoalTrainingMode } from "./components/GoalTrainingPage";

function training(mode: GoalTrainingMode) {
  return async () => {
    const { GoalTrainingPage } = await import("./components/GoalTrainingPage");
    return { element: <GoalTrainingPage initialMode={mode} /> };
  };
}

export const router = createBrowserRouter([
  {
    path: "/",
    element: <RootLayout />,
    hydrateFallbackElement: (
      <div className="workspace-message" role="status">
        正在加载工作台…
      </div>
    ),
    children: [
      { index: true, element: <GoalLanding /> },
      { path: "goals/new", element: <GoalCreatePage /> },
      { path: "goals/:goalId/workspace", element: <Dashboard /> },
      {
        path: "goals/:goalId/tutor",
        lazy: async () => ({ Component: (await import("./components/TutorSession")).TutorSession }),
      },
      { path: "goals/:goalId/plan", element: <PlanPage /> },
      { path: "goals/:goalId/bank", element: <QuestionBank /> },
      { path: "goals/:goalId/saved", element: <QuestionBank saved /> },
      {
        path: "goals/:goalId/resume",
        lazy: async () => ({ Component: (await import("./components/ResumePage")).ResumePage }),
      },
      {
        path: "goals/:goalId/learn",
        lazy: async () => ({ Component: (await import("./components/LearnPage")).LearnPage }),
      },
      { path: "goals/:goalId/practice", lazy: training("practice") },
      { path: "goals/:goalId/diagnostic", lazy: training("diagnostic") },
      { path: "goals/:goalId/mock", lazy: training("mock") },
      { path: "goals/:goalId/review", lazy: training("review") },
      {
        path: "goals/:goalId/progress",
        lazy: async () => ({ Component: (await import("./components/ProgressPage")).ProgressPage }),
      },
      {
        path: "goals/:goalId/notes",
        lazy: async () => ({ Component: (await import("./components/TaskNotePage")).TaskNotePage }),
      },
      {
        path: "history/tasks/:taskId",
        lazy: async () => {
          const { TutorSession } = await import("./components/TutorSession");
          return { element: <TutorSession readOnly /> };
        },
      },
      { path: "task/:taskId", element: <LegacyTaskRedirect /> },
      { path: "interview", element: <LegacyInterviewRedirect section="practice" /> },
      { path: "interview/progress", element: <LegacyInterviewRedirect section="progress" /> },
      { path: "interview/learn", element: <LegacyInterviewRedirect section="learn" /> },
      {
        path: "history/:date",
        lazy: async () => ({ Component: (await import("./components/ChatHistoryPage")).ChatHistoryPage }),
      },
      {
        path: "daily-note/:date",
        lazy: async () => ({ Component: (await import("./components/DailyNotePage")).DailyNotePage }),
      },
      { path: "task-note/:taskId", element: <LegacyTaskRedirect /> },
    ],
  },
  { path: "/settings", element: <Navigate to="/?settings=open" replace /> },
]);
