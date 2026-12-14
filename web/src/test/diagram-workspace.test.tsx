import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TutorPrepButton } from "../app/components/PrepWorkspace";

function open(ready: boolean) {
  const calls = vi.fn(async (request: string) => {
    if (request.endsWith("/diagrams") && !ready) return new Response("<html>Old app</html>", { status: 200 });
    return new Response(JSON.stringify([]), { headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", calls);
  const user = userEvent.setup();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter>
    <TutorPrepButton goalId="synthetic" />
  </MemoryRouter></QueryClientProvider>);
  return { user, calls };
}

describe("diagram attachment entry", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("leaves the document workspace working on the older backend", async () => {
    const { user, calls } = open(false);
    await user.click(screen.getByRole("button", { name: "添加或引用材料" }));
    await waitFor(() => expect(calls.mock.calls.some(([url]) => url.endsWith("/diagrams"))).toBe(true));
    expect(await screen.findByText("添加简历和 JD 后可在这里引用。")).toBeVisible();
    expect(screen.queryByRole("button", { name: "架构图题卡" })).not.toBeInTheDocument();
  });

  it("shows the diagram workspace when its own routes are available", async () => {
    const { user, calls } = open(true);
    await user.click(screen.getByRole("button", { name: "添加或引用材料" }));
    await user.click(await screen.findByRole("button", { name: "架构图题卡" }));
    expect(await screen.findByLabelText("上传架构图")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "确认发送图片并识图" })).not.toBeInTheDocument();
    expect(calls.mock.calls.every(([url]) => !url.endsWith("/analyze"))).toBe(true);
  });
});
