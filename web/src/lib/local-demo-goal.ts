import fixture from "./local-demo-goal.json";

export const isLocalDemoGoal = (goalId?: string) => goalId === fixture.goalId;

export function interviewScope(goalId?: string) {
  return isLocalDemoGoal(goalId) ? { user_id: fixture.userId } : {};
}

export function interviewGoalQuery(goalId?: string) {
  return new URLSearchParams({ goal_id: goalId ?? "", ...interviewScope(goalId) }).toString();
}

export function readGoalFavorites(goalId: string, stored: string | null): string[] {
  if (stored === null) return isLocalDemoGoal(goalId) ? [...fixture.favorites] : [];
  try {
    const items: unknown = JSON.parse(stored);
    return Array.isArray(items) ? items.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}
