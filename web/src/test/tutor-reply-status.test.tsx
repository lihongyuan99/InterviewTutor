import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TutorSession } from "../app/components/TutorSession";
import { goalKeys } from "../lib/goals";

const metrics = { elapsed_ms: 1532, input_tokens: 27, output_tokens: 14, total_tokens: 41, llm_calls: 1 };

function start(events: object[]) {
  const goalId = "task_status_fixture";
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(goalKeys.goal(goalId), {
    id: goalId, title: "示例目标", kind: "interview_goal", target_companies: [],
  });
  const calls = vi.fn(async (request: string) => {
    if (request.endsWith("/chat/stream")) {
      return new Response(events.map((event) => JSON.stringify(event) + "\n").join(""), {
        headers: { "Content-Type": "application/x-ndjson" },
      });
    }
    if (request.endsWith("/sessions")) return Response.json({ sessions: [] });
    return Response.json({});
  });
  vi.stubGlobal("fetch", calls);
  render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[`/goals/${goalId}/tutor`]}>
    <Routes><Route path="/goals/:goalId/tutor" element={<TutorSession />} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  return calls;
}

async function send() {
  fireEvent.change(await screen.findByRole("textbox", { name: "向 AI 导师提问" }), {
    target: { value: "合成的示例请求" },
  });
  fireEvent.keyDown(screen.getByRole("textbox", { name: "向 AI 导师提问" }), { key: "Enter" });
}

describe("factual compact tutor progress", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("ignores intended modules and action-shaped answer text; only measured timing remains", async () => {
    const calls = start([
      { event: "intent", data: { status: "analyzed", modules: ["web_search", "tutor_answer"] } },
      { event: "node", data: { status: "processing", node_name: "web_search" } },
      { event: "delta", data: { text: "示例模型文字提及 Magpie，不代表实际执行。" } },
      { event: "done", data: { metrics } },
    ]);
    await send();
    const summary = await screen.findByText("回复详情 · 1.5 秒");
    expect(screen.getByText("示例模型文字提及 Magpie，不代表实际执行。")).toBeInTheDocument();
    expect(screen.queryByText(/已联网搜索|理解问题|调用教学模块|组织回复|已完成 .*步骤/)).toBeNull();
    expect(summary.closest("details")?.open).toBe(false);
    expect(calls.mock.calls.filter(([path]) => path.endsWith("/chat/stream"))).toHaveLength(1);
  });

  it.each([
    ["found", 2, "已联网搜索（Magpie）"],
    ["empty", 0, "联网搜索未找到可引用结果（Magpie）"],
    ["failed", 0, "联网搜索失败（Magpie）"],
    ["cached", 2, "使用了 Magpie 的缓存搜索结果（未重新联网）"],
  ])("renders only the verified %s outcome without duplicated progress", async (status, count, expected) => {
    const report = { provider: "magpie", status, source_count: count };
    start([
      { event: "action", data: { action: "web_search", report } },
      { event: "delta", data: { text: "这是一个已完成的合成答复。" } },
      { event: "done", data: { metrics, web_search: report } },
    ]);
    await send();
    const line = await screen.findByText(expected);
    const badge = line.closest('[role="status"]');
    expect(badge).not.toBeNull();
    expect(screen.getAllByText(expected)).toHaveLength(1);
    if (count) expect(within(badge as HTMLElement).getByText(/2 条来源/)).toBeInTheDocument();
    expect(screen.queryByText("正在生成回复…")).toBeNull();
    expect(screen.queryByText(/已完成 .*步骤/)).toBeNull();
  });

  it("labels a failed unfinished reply without pretending an external tool ran", async () => {
    start([{ event: "error", data: { message: "模拟网络中断。" } }]);
    await send();
    expect(await screen.findByText("回复未完成")).toBeInTheDocument();
    expect(screen.getByText("模拟网络中断。")).toBeVisible();
    expect(screen.queryByText(/联网搜索/)).toBeNull();
  });
});

it("shows known zero separately from missing usage, and identifies buffered first text", async () => {
  start([
    { event: "delta", data: { text: "合成正文" } },
    { event: "done", data: { metrics: {
      ...metrics, first_visible_ms: 320, first_visible_mode: "buffered",
      input_tokens: null, output_tokens: 0, total_tokens: null,
      usage_reported_calls: 0, cache_read_input_tokens: 0, cache_write_input_tokens: null,
    } } },
  ]);
  await send();
  await screen.findByText("服务端首段：320 ms（缓冲后发送）");
  expect(screen.getByText("Token 未报告（输入 未报告 / 输出 0）")).toBeInTheDocument();
  expect(screen.getByText("缓存读 0 / 缓存写 未报告 / 其他输入 未报告")).toBeInTheDocument();
});
