import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GoalTrainingPage, type GoalTrainingMode } from "../app/components/GoalTrainingPage";
import { goalKeys } from "../lib/goals";

const goalId = "g1";
const questionId = "rag-检索如何实现-bd026eb2";
const session = {
  mode: "practice",
  goal_id: goalId,
  session_id: "s1",
  phase: "awaiting_answer",
  round: 1,
  attempt_id: "1".repeat(32),
  question_count: 1,
  question_id: questionId,
  question: "请具体说明召回过程",
};
const evaluation = {
  overall_level: 3,
  correctness: 4,
  depth: 3,
  tradeoff_reasoning: 2,
  engineering_evidence: 3,
  clarity: 4,
  strengths: ["提到了双路召回"],
  missing_points: ["缺少排序依据"],
  improvement_advice: ["介绍重排指标"],
};

function renderPage(mode: GoalTrainingMode, routes: Record<string, unknown>, search = "") {
  const post = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = new URL(url, "http://localhost").pathname.replace("/api/v1", "");
      if (init?.method === "POST") post(path, JSON.parse(String(init.body)));
      return Response.json(routes[path] || {});
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  client.setQueryData(goalKeys.goal(goalId), { id: goalId, title: "应用工程师" });
  client.setQueryData(goalKeys.progress(goalId), { review_queue: [], wrong_questions: [] });
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/goals/" + goalId + "/" + mode + search]}>
        <Routes>
          <Route path="/goals/:goalId/:mode" element={<GoalTrainingPage initialMode={mode} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...view, post };
}

describe("真实训练工作台", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    sessionStorage.clear();
  });

  it("指定题目练习不会接管普通刷题会话，并在真实评分后提供复盘和计划草案", async () => {
    const user = userEvent.setup();
    localStorage.setItem("interviewtutor.training.g1.practice", "another-round");
    const { post } = renderPage(
      "practice",
      {
        "/knowledge/question": { id: questionId, question: "RAG 如何检索？" },
        "/interview/start": session,
        "/interview/answer": { phase: "reviewing", evaluation, followup: "怎么验证重排效果？" },
        "/interview/review": { feedback: "对比排序前后命中率", expert_answer: "专家答案示例" },
      },
      "?question_id=" + encodeURIComponent(questionId),
    );
    expect(await screen.findByText("RAG 如何检索？")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "开始刷题" }));
    expect(post).toHaveBeenCalledWith(
      "/interview/start",
      expect.objectContaining({
        mode: "practice",
        goal_id: goalId,
        question_id: questionId,
        dimensions: [],
      }),
    );
    const box = await screen.findByRole("textbox", { name: "你的回答" });
    fireEvent.change(box, { target: { value: "双路召回" } });
    fireEvent.compositionStart(box);
    fireEvent.keyDown(box, { key: "Enter" });
    fireEvent.compositionEnd(box);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(post).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "提交回答" }));
    expect(await screen.findByText("怎么验证重排效果？")).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith("/interview/answer", {
      session_id: "s1", question_id: questionId, round: 1, attempt_id: session.attempt_id, answer: "双路召回",
    });
    await user.click(screen.getByRole("button", { name: "查看专家答案与复盘" }));
    expect(await screen.findByText("对比排序前后命中率")).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith("/interview/review", { session_id: "s1" });
    expect(post).toHaveBeenCalledWith("/agent/task-plan/propose", { task_id: goalId, source: "progress" });
    expect(await screen.findByRole("link", { name: "查看调整草案" })).toHaveAttribute("href", "/goals/g1/plan");
    expect(localStorage.getItem("interviewtutor.training.g1.practice")).toBe("another-round");
  });

  it("恢复当前模拟轮次的草稿，答题中不泄露得分，提前结束可查看未完成报告", async () => {
    const user = userEvent.setup();
    const mockSession = { ...session, mode: "mock", question_count: 3 };
    const first = renderPage("mock", { "/interview/start": mockSession });
    await user.click(await screen.findByRole("button", { name: "3 题" }));
    await user.click(screen.getByRole("button", { name: "开始模拟面试" }));
    expect(first.post).toHaveBeenCalledWith(
      "/interview/start",
      expect.objectContaining({ mode: "mock", question_count: 3 }),
    );
    const answer = await screen.findByRole("textbox", { name: "你的回答" });
    await user.type(answer, "原草稿");
    first.unmount();
    const { post } = renderPage("mock", {
      "/interview/session/s1": mockSession,
      "/interview/answer": { phase: "awaiting_answer", round: 2, question: "第二题", evaluation },
      "/interview/session/end": {
        phase: "completed",
        report: {
          mode: "mock",
          completed: false,
          overall_level: 3,
          answered_count: 1,
          question_count: 3,
          scores: {},
          strengths: [],
          missing_points: [],
        },
      },
    });
    expect(await screen.findByRole("textbox", { name: "你的回答" })).toHaveValue("原草稿");
    await user.click(screen.getByRole("button", { name: "提交回答" }));
    expect(await screen.findByText("第二题")).toBeInTheDocument();
    expect(screen.queryByText("L3")).not.toBeInTheDocument();
    expect(screen.queryByText("上一题简评")).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "你的回答" })).toHaveValue("");
    await user.click(screen.getByRole("button", { name: "提前结束" }));
    expect(await screen.findByText("已提前结束")).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith("/interview/session/end", { session_id: "s1" });
    expect(localStorage.getItem("interviewtutor.training.g1.mock")).toBeNull();
  });

  it("刷新后可以直接继续尚未完成的复盘", async () => {
    localStorage.setItem("interviewtutor.training.g1.review", "s1");
    renderPage("review", {
      "/interview/session/s1": {
        ...session,
        mode: "review",
        phase: "reviewing",
        evaluation,
        last_answer: "原先的回答",
      },
    });
    expect(await screen.findByText("原先的回答")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "查看专家答案与复盘" })).toBeInTheDocument();
  });
});
