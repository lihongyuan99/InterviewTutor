import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TutorTurnMenu, useTutorTurnOptions } from "../app/components/TutorTurnMenu";
import { EVENT_LLM_SETTINGS_UPDATED } from "../lib/events";

const config = {
  revision: "d".repeat(32), provider_name: "Magpie", default_model: "workbuddy/flash",
  default_window: 8192, default_output_budget: 2000, thinking_output_budget: 4096,
  models: [{ id: "workbuddy/flash", name: "DeepSeek V4.1 Flash", effort_levels: ["none", "low", "high", "max"],
    context_windows: [16384, 32768], provider_context: 1000000 }],
};
let request: ReturnType<typeof useTutorTurnOptions>["request"];

function Task({ disabled = false }: { disabled?: boolean }) {
  const opts = useTutorTurnOptions(true);
  request = opts.request;
  return <TutorTurnMenu control={opts} disabled={disabled} />;
}
const source = (data: unknown) => Promise.resolve(Response.json(data));

describe("per-tutor-turn dial", () => {
  afterEach(() => { request = undefined; vi.unstubAllGlobals(); });
  it("selects a specific effort and application budget without modifying settings", async () => {
    const calls = vi.fn((_url: string, _init?: RequestInit) => source(config));
    vi.stubGlobal("fetch", calls);
    const user = userEvent.setup();
    const view = render(<Task />);
    const chip = await screen.findByRole("button", { name: /本轮模型选项：DeepSeek/ });
    expect(request).toBeUndefined();
    await user.click(chip);
    await user.click(screen.getByRole("button", { name: /思考强度/ }));
    await user.click(screen.getByRole("button", { name: "最高" }));
    await user.click(screen.getByRole("button", { name: /上下文窗口/ }));
    expect(screen.getByText(/供应商标称上限：1M/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "16,384 tokens" }));
    expect(request).toEqual({ revision: config.revision, model_id: config.default_model, effort: "max", context_window: 16384 });
    expect(calls.mock.calls.every(([, init]) => !init?.method)).toBe(true);
    await user.keyboard("{Escape}");
    expect(chip).toHaveFocus();
    view.rerender(<Task disabled />);
    expect(chip).toBeDisabled();
  });

  it("lists configured models directly and changes selection with the keyboard", async () => {
    const alternate = { id: "workbuddy/alternate", name: "Another configured model", effort_levels: [], context_windows: [] };
    vi.stubGlobal("fetch", vi.fn(() => source({ ...config, models: [...config.models, alternate] })));
    const user = userEvent.setup();
    render(<Task />);
    const chip = await screen.findByRole("button", { name: /本轮模型选项：DeepSeek/ });
    chip.focus();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("button", { name: "DeepSeek V4.1 Flash" })).toHaveAttribute("aria-pressed", "true");
    await user.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}");
    expect(screen.getByRole("button", { name: alternate.name })).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(request?.model_id).toBe(alternate.id);
    expect(screen.queryByRole("dialog", { name: "本轮导师选项" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "本轮模型选项：" + alternate.name })).toHaveFocus();
  });

  it("clears stale model choices when the account changes or old API has no catalog", async () => {
    const fetcher = vi.fn(() => source(config));
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    render(<Task />);
    await user.click(await screen.findByRole("button", { name: /本轮模型选项：DeepSeek/ }));
    await user.click(screen.getByRole("button", { name: /思考强度/ }));
    await user.click(screen.getByRole("button", { name: "低" }));
    expect(request?.effort).toBe("low");
    fetcher.mockImplementation(() => source({}));
    act(() => window.dispatchEvent(new Event(EVENT_LLM_SETTINGS_UPDATED)));
    await waitFor(() => expect(request).toBeUndefined());
    expect(await screen.findByText(/沿用默认设置/)).toBeInTheDocument();
  });
});
