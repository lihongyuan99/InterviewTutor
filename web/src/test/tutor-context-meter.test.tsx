import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TutorTurnMenu, useTutorTurnOptions } from "../app/components/TutorTurnMenu";
import { readTutorContextUsage, type TutorContextUsage } from "../lib/tutor-context-usage";

const measured: TutorContextUsage = {
  estimator: "interview-tutor-text-v1", role: "tutor", model_id: "fixture-model",
  project_window: 8192, input_limit: 5373, input_used: 1600, template_reserve: 819, output_reserved: 2000,
  instructions: 600, background: 300, history: 500, current_turn: 200,
};
const catalog = {
  revision: "e".repeat(32), provider_name: "Magpie", default_model: "fixture-model",
  default_window: 8192, default_output_budget: 2000, thinking_output_budget: 4096,
  models: [{ id: "fixture-model", name: "DeepSeek V4.1 Flash", provider_context: 1000000,
             effort_levels: ["none", "low", "high", "max"], context_windows: [16384, 32768] }],
};
let settings: ReturnType<typeof useTutorTurnOptions> | undefined;
function Fixture({ usage }: { usage?: TutorContextUsage }) {
  settings = useTutorTurnOptions(true);
  return <TutorTurnMenu control={settings} usage={usage} disabled={false} />;
}

describe("truthful context meter", () => {
  afterEach(() => { vi.unstubAllGlobals(); settings = undefined; });

  it("renders no fabricated figure for first/legacy turns, even when a catalog advertises capacity", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(catalog)));
    const user = userEvent.setup();
    render(<Fixture />);
    await screen.findByRole("button", { name: /本轮模型选项：DeepSeek/ });
    await user.click(screen.getByRole("button", { name: "上下文用量" }));
    expect(screen.getByText(/上一条没有可用估算/)).toBeVisible();
    expect(screen.getByText(/标称窗口 1,000,000 tokens/)).toBeVisible();
    expect(screen.queryByText(/\d+\.\d+%/)).toBeNull();
    expect(screen.queryByText("回复指令")).toBeNull();
  });

  it("shows the actual previous budget and uses the same next-turn context selector", async () => {
    const transport = vi.fn(async () => Response.json(catalog));
    vi.stubGlobal("fetch", transport);
    const user = userEvent.setup();
    render(<Fixture usage={measured} />);
    await screen.findByRole("button", { name: /本轮模型选项：DeepSeek/ });
    const meter = screen.getByRole("button", { name: "上下文用量" });
    meter.focus();
    await user.keyboard("{Enter}");
    expect(screen.getByText("上一条回复 · 估算")).toBeVisible();
    expect(screen.getByText("29.8%")).toBeVisible();
    expect(screen.getByText(/预留输出 2,000/)).toBeVisible();
    expect(screen.getByText("这一条提问")).toBeVisible();
    expect(screen.queryByText(/工具声明|MCP 工具/)).toBeNull();
    await user.click(screen.getByRole("button", { name: /调整本轮上下文窗口/ }));
    await user.click(screen.getByRole("button", { name: "16,384 tokens" }));
    await waitFor(() => expect(settings?.request?.context_window).toBe(16384));
    expect(screen.getByText(/不代表下一条/)).toBeVisible();
    expect(screen.getByText("29.8%")).toBeVisible();
    expect(transport).toHaveBeenCalledTimes(1);
    await user.keyboard("{Escape}");
    expect(meter).toHaveFocus();
  });

  it("labels a changed effort as stale and rejects invalid totals", async () => {
    expect(readTutorContextUsage({ ...measured, input_used: 42 })).toBeUndefined();
    expect(readTutorContextUsage({ ...measured, output_reserved: 0 })).toBeUndefined();
    expect(readTutorContextUsage(measured)).toEqual(measured);
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(catalog)));
    const user = userEvent.setup();
    render(<Fixture usage={measured} />);
    await screen.findByRole("button", { name: /本轮模型选项：DeepSeek/ });
    act(() => settings?.change({ effort: "high" }));
    await user.click(screen.getByRole("button", { name: "上下文用量" }));
    expect(screen.getByText(/不代表下一条/)).toBeVisible();
    expect(screen.getByText(/预留输出 2,000/)).toBeVisible();
  });
});
