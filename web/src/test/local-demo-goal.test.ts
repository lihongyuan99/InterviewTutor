import { afterEach, expect, it } from "vitest";
import { type GoalTask, LAST_ACTIVE_GOAL_KEY, rememberActiveGoal, selectDefaultInterviewGoal } from "../lib/goals";
import fixture from "../lib/local-demo-goal.json";
import { interviewGoalQuery, interviewScope, readGoalFavorites } from "../lib/local-demo-goal";

const goal = (id: string): GoalTask => ({ id, title: "fixture", icon: "🧪", status: "active", kind: "interview_goal" });
afterEach(() => localStorage.removeItem(LAST_ACTIVE_GOAL_KEY));

it("keeps the demo out of default selection and does not overwrite the remembered real goal", () => {
  const current = goal("ordinary-current");
  const other = goal("ordinary-other");
  const demo = goal(fixture.goalId);
  rememberActiveGoal(current.id);
  rememberActiveGoal(demo.id);
  expect(localStorage.getItem(LAST_ACTIVE_GOAL_KEY)).toBe(current.id);
  expect(selectDefaultInterviewGoal([demo, other, current], current.id)).toBe(current);
  expect(selectDefaultInterviewGoal([demo, current, other], demo.id)).toBe(current);
  expect(selectDefaultInterviewGoal([demo], null)).toBeUndefined();
});

it("uses the isolated interview namespace only for the exact showcase goal", () => {
  expect(interviewScope(fixture.goalId)).toEqual({ user_id: fixture.userId });
  expect(interviewScope(fixture.goalId + "_other")).toEqual({});
  expect(new URLSearchParams(interviewGoalQuery(fixture.goalId)).get("user_id")).toBe(fixture.userId);
  expect(interviewGoalQuery("ordinary")).toBe("goal_id=ordinary");
});

it("uses six sample favorites only for an unset demo key, never a saved empty list", () => {
  expect(readGoalFavorites(fixture.goalId, null)).toHaveLength(6);
  expect(readGoalFavorites(fixture.goalId, "[]")).toEqual([]);
  expect(readGoalFavorites(fixture.goalId, '["visitor-choice",13]')).toEqual(["visitor-choice"]);
  expect(readGoalFavorites(fixture.goalId, "broken JSON")).toEqual([]);
  expect(readGoalFavorites("ordinary", null)).toEqual([]);
});
