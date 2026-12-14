import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Outlet, Route, Routes, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Dashboard } from "../app/components/Dashboard";
import { QuestionBank } from "../app/components/QuestionBank";
import { TaskNotePage } from "../app/components/TaskNotePage";
import { GoalLanding } from "../app/components/GoalRouteHelpers";
import { apiGet, apiSend } from "../lib/api";

vi.mock("../lib/api", () => ({ apiGet: vi.fn(), apiSend: vi.fn() }));

function Destination() {
  const { pathname, search, state } = useLocation();
  return <output>{[pathname + search, state?.prompt, state?.question].filter(Boolean).join(" ")}</output>;
}

function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/" element={<GoalLanding />} />
          <Route path="/goals/new" element={<Destination />} />
          <Route path="/goals/:goalId" element={<Outlet context={{ manageGoals: vi.fn() }} />}>
            <Route path="notes" element={<TaskNotePage />} />
            <Route path="workspace" element={<Dashboard />} />
            <Route path="bank" element={<QuestionBank />} />
            <Route path="saved" element={<QuestionBank saved />} />
            <Route path="tutor" element={<Destination />} />
            <Route path="practice" element={<Destination />} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const question = {
  id: "rag-召回-42",
  title: "如何实现混合检索？",
  dimension: "rag",
  dimension_label: "RAG 检索",
  source: "专题面试",
  tags: ["双路召回"],
};
const catalog = {
  snapshot_id: "release-1",
  questions: [question, { ...question, id: "rag-2", title: "如何重排？", tags: ["排序"] }],
};

describe("面试目标工作台与题库", () => {
  afterEach(() => {
    vi.resetAllMocks();
    vi.useRealTimers();
  });

  it("读取目标失败时允许重试，空目标跳转保留设置入口", async () => {
    const user = userEvent.setup();
    vi.mocked(apiGet).mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce({ tasks: [] });
    renderAt("/?settings=open");
    await user.click(await screen.findByRole("button", { name: "重新加载" }));
    expect(await screen.findByRole("status")).toHaveTextContent("/goals/new?settings=open");
  });

  it("预览并保存当前目标的 Markdown 笔记", async () => {
    const user = userEvent.setup();
    const note = { content: "旧内容", plan: ["检索评估"] };
    vi.mocked(apiGet).mockImplementation(async (path) => (path.startsWith("/tasks/") ? { title: "目标 A" } : note));
    vi.mocked(apiSend).mockResolvedValue({ ...note, content: "## 今日复盘" });
    renderAt("/goals/g7/notes");
    const editor = await screen.findByRole("textbox", { name: "学习笔记" });
    expect(editor).toHaveValue("旧内容");
    await user.clear(editor);
    await user.type(editor, "## 今日复盘");
    await user.click(screen.getByRole("button", { name: "预览" }));
    expect(screen.getByRole("heading", { name: "今日复盘" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "保存笔记" }));
    expect(apiSend).toHaveBeenCalledWith("/notes/task", "PUT", { task_id: "g7", content: "## 今日复盘" });
    await waitFor(() => expect(screen.getByRole("button", { name: "保存笔记" })).toBeDisabled());
    expect(screen.getByText("检索评估")).toBeInTheDocument();
  });

  it("根据当前目标汇总连续学习天数和已完成的模拟面试，保存计划并带着主题进入导师页", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 5, 8, 10));
    const user = userEvent.setup();
    const routes: Record<string, unknown> = {
      "/tasks/g7": { id: "g7", target_role: "推荐系统工程师", target_companies: ["海星科技"] },
      "/interview/progress?goal_id=g7": {
        total_attempted: 17,
        average_mastery: 0.625,
        study_days: ["2026-06-08", "2026-06-07", "2026-06-03"],
      },
      "/history/tasks/g7/timeline": {
        timeline: [
          { date: "2026-06-06", message_count: 2 },
          { date: "2026-06-04", message_count: 0 },
        ],
      },
      "/interview/reports?goal_id=g7": {
        reports: [
          { mode: "mock", completed: true, created_at: "2026-06-05T10:00:00" },
          { mode: "mock", completed: false, created_at: "2026-06-07T10:00:00" },
          { mode: "diagnostic", completed: true, created_at: "2026-06-08T10:00:00" },
        ],
      },
      "/notes/task?task_id=g7": { plan: ["召回方法", "重排指标"], planChecklist: { 0: true } },
    };
    vi.mocked(apiGet).mockImplementation(async (path) => routes[path]);
    vi.mocked(apiSend).mockImplementation(async () => {
      routes["/notes/task?task_id=g7"] = { plan: ["召回方法", "重排指标"], planChecklist: { 0: true, 1: true } };
      return {};
    });
    renderAt("/goals/g7/workspace");
    expect(await screen.findByRole("heading", { name: "推荐系统工程师" })).toBeInTheDocument();
    const stats = screen.getByRole("region", { name: "学习统计" });
    await waitFor(() => {
      for (const value of ["17题", "1次", "63%", "4天"]) expect(stats).toHaveTextContent(value);
    });
    await user.click(screen.getByRole("button", { name: "第 2 步，标为已完成" }));
    expect(apiSend).toHaveBeenCalledWith("/notes/task/plan-checklist", "PUT", {
      task_id: "g7",
      checklist: { 0: true, 1: true },
    });
    expect(await screen.findByText("2 / 2")).toBeInTheDocument();
    await user.click(screen.getAllByRole("link", { name: "回顾要点" })[1]);
    expect(screen.getByRole("status")).toHaveTextContent(/\/goals\/g7\/tutor .*重排指标/);
  });

  it("按关键词过滤题目，刷新后仅在收藏它的目标中展示", async () => {
    const user = userEvent.setup();
    vi.mocked(apiGet).mockResolvedValue(catalog);
    const bank = renderAt("/goals/g7/bank");
    expect(await screen.findByText("如何重排？")).toBeInTheDocument();
    await user.type(screen.getByRole("textbox", { name: "搜索关键词" }), "rag 召回");
    expect(screen.queryByText("如何重排？")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "收藏题目" }));
    expect(await screen.findByRole("button", { name: "取消收藏" })).toHaveAttribute("aria-pressed", "true");
    bank.unmount();
    const saved = renderAt("/goals/g7/saved");
    expect(await screen.findByText(question.title)).toBeInTheDocument();
    expect(screen.queryByText("如何重排？")).not.toBeInTheDocument();
    saved.unmount();
    renderAt("/goals/g8/saved");
    expect(await screen.findByText("当前目标暂无收藏")).toBeInTheDocument();
  });

  it("按目录快照加载答案，进入指定题目的专项练习", async () => {
    const user = userEvent.setup();
    vi.mocked(apiGet)
      .mockResolvedValueOnce(catalog)
      .mockResolvedValueOnce({ expert_answer: "结合关键词与向量检索", followups: [] });
    renderAt("/goals/g7/bank");
    await user.click(await screen.findByText(question.title));
    expect(await screen.findByText("结合关键词与向量检索")).toBeInTheDocument();
    const id = encodeURIComponent(question.id);
    expect(apiGet).toHaveBeenCalledWith("/knowledge/questions");
    expect(apiGet).toHaveBeenCalledWith("/knowledge/question?question_id=" + id + "&snapshot_id=release-1");
    await user.click(screen.getByRole("link", { name: "练习此题" }));
    expect(screen.getByRole("status")).toHaveTextContent(
      "/goals/g7/practice?question_id=" + id + "&snapshot_id=release-1 " + question.title,
    );
  });
});
