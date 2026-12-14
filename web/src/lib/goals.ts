import { useQuery } from "@tanstack/react-query";
import { apiGet } from "./api";
import { interviewGoalQuery, isLocalDemoGoal } from "./local-demo-goal";
import type { TaskPlan } from "./plan";
import { getTask, listTasks, type GoalTask } from "./tasks-api";

export type { GoalTask } from "./tasks-api";
export type TaskKind = NonNullable<GoalTask["kind"]>;
export type ExperienceLevel = NonNullable<GoalTask["experience_level"]>;

export interface GoalProgress {
  goal_id: string | null;
  review_queue: Array<Record<string, any>>;
  review_due_count?: number;
  evidence_count?: number;
  total_attempted: number;
  study_days?: string[];
  daily_questions?: Record<string, number>;
  average_mastery: number;
  dimension_stats: Array<{
    dimension: string;
    dimension_label: string;
    count: number;
    avg_mastery: number;
    avg_level: number;
    avg_latest_level?: number | null;
    evidence?: "gap" | "rated" | "limited";
  }>;
  wrong_questions: Array<Record<string, any>>;
  weak_dimensions: Array<{
    dimension: string;
    dimension_label: string;
    count: number;
    avg_mastery: number;
    avg_level: number;
    avg_latest_level?: number | null;
    evidence?: "gap" | "rated" | "limited";
  }>;
}

export interface TimelineItem {
  id: string;
  date: string;
  display_date: string;
  key_learnings: string[];
  review_areas: string[];
  session_count: number;
  message_count: number;
  last_updated: string;
}

export interface InterviewReport {
  report_id: string;
  session_id: string;
  goal_id: string | null;
  mode: "diagnostic" | "mock";
  completed: boolean;
  question_count: number;
  answered_count: number;
  overall_level: number;
  scores: Record<string, number>;
  strengths: string[];
  missing_points: string[];
  study_recommendations: string[];
  plan_adjustment_points: string[];
  question_results?: Array<{
    question_id: string;
    question: string;
    answer: string;
    overall_level: number;
    scores: Record<string, number>;
    strengths: string[];
    missing_points: string[];
  }>;
  created_at: string;
}

export type GoalPlan = TaskPlan & {
  task_id?: string;
  content?: string;
  userNotes?: string;
  planChecklist?: Record<string, boolean>;
  draft_plan?: TaskPlan | null;
  updated_at?: string;
};

export const goalKeys = {
  tasks: ["tasks"] as const,
  goal: (id: string) => ["goal", id] as const,
  plan: (id: string) => ["plan", id] as const,
  timeline: (id: string) => ["timeline", id] as const,
  progress: (id: string) => ["progress", id] as const,
  reports: (id: string) => ["reports", id] as const,
};

export function useTasks() {
  return useQuery({
    queryKey: goalKeys.tasks,
    queryFn: listTasks,
    staleTime: 10_000,
  });
}

export function useGoal(goalId?: string) {
  return useQuery({
    queryKey: goalKeys.goal(goalId || "missing"),
    queryFn: () => getTask(goalId || ""),
    enabled: Boolean(goalId),
    staleTime: 10_000,
  });
}

export function useGoalPlan(goalId?: string) {
  return useQuery({
    queryKey: goalKeys.plan(goalId || "missing"),
    queryFn: () => apiGet<GoalPlan>(`/notes/task?task_id=${encodeURIComponent(goalId || "")}`),
    enabled: Boolean(goalId),
    staleTime: 5_000,
  });
}

export function useGoalTimeline(goalId?: string) {
  return useQuery({
    queryKey: goalKeys.timeline(goalId || "missing"),
    queryFn: async () => (
      await apiGet<{ timeline: TimelineItem[] }>(
        `/history/tasks/${encodeURIComponent(goalId || "")}/timeline`,
      )
    ).timeline,
    enabled: Boolean(goalId),
    staleTime: 5_000,
  });
}

export function useGoalProgress(goalId?: string) {
  return useQuery({
    queryKey: goalKeys.progress(goalId || "missing"),
    queryFn: () => apiGet<GoalProgress>(
      `/interview/progress?${interviewGoalQuery(goalId)}`,
    ),
    enabled: Boolean(goalId),
    staleTime: 5_000,
  });
}

export function useGoalReports(goalId?: string) {
  return useQuery({
    queryKey: goalKeys.reports(goalId || "missing"),
    queryFn: async () => (
      await apiGet<{ reports: InterviewReport[] }>(
        `/interview/reports?${interviewGoalQuery(goalId)}`,
      )
    ).reports,
    enabled: Boolean(goalId),
    staleTime: 5_000,
  });
}

export const LAST_ACTIVE_GOAL_KEY = "interviewtutor.lastActiveGoalId";

export function selectDefaultInterviewGoal(tasks: readonly GoalTask[], remembered: string | null) {
  const active = tasks.filter((item) => item.kind === "interview_goal" && item.status === "active" && !isLocalDemoGoal(item.id));
  return active.find((item) => item.id === remembered) ?? active[0];
}

export function rememberActiveGoal(goalId: string) {
  if (isLocalDemoGoal(goalId)) return;
  localStorage.setItem(LAST_ACTIVE_GOAL_KEY, goalId);
}
