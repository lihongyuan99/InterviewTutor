import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Outlet, Route, Routes } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { TutorSession } from "../app/components/TutorSession";
import { goalKeys, type GoalTask } from "../lib/goals";

const goal: GoalTask = {
  id: "fixture", title: "测试", icon: "🎯", status: "active", kind: "interview_goal",
  target_role: "工程测试", target_companies: [], interview_date: null, experience_level: null, resume_id: null,
};

afterEach(() => vi.unstubAllGlobals());
it("keeps standard as default, adds focused only on explicit opt-in and never pastes goal content", async () => {
  const payloads: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (req: RequestInfo | URL, opts: RequestInit = {}) => {
    const url = String(req);
    if (url.endsWith("/interview/ask/options"))
      return new Response(JSON.stringify({ revision: "a".repeat(32), default_model: "bare", exact_questions: true,
        focused_evidence: true, models: [{ id: "bare", name: "默认" }] }), { headers: { "Content-Type": "application/json" } });
    if (url.endsWith("/interview/ask/stream")) {
      const body = JSON.parse(String(opts.body));
      payloads.push(body);
      const answer = body.evidence_mode ? "有证据的部分" : "普通讲解";
      return new Response(`data: ${JSON.stringify({ type: "done", answer, citations: [] })}\n\n`,
        { headers: { "Content-Type": "text/event-stream" } });
    }
    return new Response("{}", { headers: { "Content-Type": "application/json" } });
  }));
  const client = new QueryClient();
  client.setQueryData(goalKeys.goal(goal.id), goal);
  render(<QueryClientProvider client={client}>
    <MemoryRouter initialEntries={["/goals/fixture/tutor?knowledge=1"]}>
      <Routes><Route element={<Outlet context={{ setIsPanelOpen: vi.fn() }} />}>
        <Route path="/goals/:goalId/tutor" element={<TutorSession />} />
      </Route></Routes>
    </MemoryRouter>
  </QueryClientProvider>);
  const optional = await screen.findByRole("checkbox", { name: /深查题库/ });
  expect(optional).not.toBeChecked();
  expect(payloads).toEqual([]);
  const input = screen.getByRole("textbox", { name: "向面试题库提问" });
  fireEvent.change(input, { target: { value: "GraphRAG" } });
  fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
  expect(await screen.findByText("普通讲解")).toBeVisible();
  expect(payloads[0]).toEqual({ goal_id: goal.id, query: "GraphRAG" });
  fireEvent.click(optional);
  fireEvent.change(input, { target: { value: "BM25 与 GraphRAG 怎么选？" } });
  fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
  expect(await screen.findByText("有证据的部分")).toBeVisible();
  expect(payloads[1]).toEqual({ goal_id: goal.id, query: "BM25 与 GraphRAG 怎么选？", evidence_mode: "focused" });
});
