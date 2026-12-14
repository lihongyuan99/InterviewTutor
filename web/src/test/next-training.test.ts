import { describe, expect, it } from "vitest";
import { nextTrainingAction } from "../lib/nextTraining";
import type { GoalProgress } from "../lib/goals";

const blank: GoalProgress = {
  goal_id: "g1", review_queue: [], review_due_count: 0, total_attempted: 0, average_mastery: 0,
  dimension_stats: [], wrong_questions: [], weak_dimensions: [],
};
const recent = { question_id: "q-recent", question: "怎么量化？", last_level: 1, missing_points: ["量化收益"] };
const legacy = { question_id: "q-legacy", question: "旧题", last_level: null, missing_points: ["历史记录"] };

describe("今日下一步", () => {
  it("首访无需资料，已练过且无缺口则继续答一道", () => {
    expect(nextTrainingAction("g1", blank)).toMatchObject({ label: "开始第一道题", href: "/goals/g1/practice?quick=1" });
    expect(nextTrainingAction("g1", { ...blank, total_attempted: 1, wrong_questions: [legacy] }).label).toBe("再练一道题");
  });
  it("先继续真实未完的指定题，再复习到期，最后才补最近观察到的缺口", () => {
    const progress = { ...blank, total_attempted: 2, review_due_count: 27, wrong_questions: [legacy, recent] };
    const resume = { path: "/goals/g1/practice?question_id=saved", mode: "practice" as const, round: 1,
      finished: false, changed: "1" };
    expect(nextTrainingAction("g1", progress, resume)).toMatchObject({ href: resume.path, label: "继续专项练习" });
    expect(nextTrainingAction("g1", progress)).toMatchObject({ href: "/goals/g1/review", reason: expect.stringContaining("27") });
    expect(nextTrainingAction("g1", { ...progress, review_due_count: 0 })).toMatchObject({
      href: "/goals/g1/practice?question_id=q-recent",
      state: { question: "怎么量化？", focus: "量化收益" },
    });
  });
});
