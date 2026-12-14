import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemorySettingsPanel } from "../app/components/MemorySettingsPanel";

const goalRow = { id: "local_user:123", scope: "goal", text: "过拟合", label: "已掌握", recorded_at: "2026-09-01" };
const legacyRow = { id: "local_user:abc", scope: "legacy", text: "未归档内容", label: "待巩固", recorded_at: "2026-09-02" };

const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { "Content-Type": "application/json" },
});

describe("privacy and scoped personalization", () => {
  beforeEach(() => {
    let enabled = true;
    let items = [goalRow, legacyRow];
    vi.stubGlobal("fetch", vi.fn(async (request: string, init?: RequestInit) => {
      if (init?.method === "PUT") {
        enabled = JSON.parse(String(init.body)).enabled;
        return json({ enabled });
      }
      if (init?.method === "DELETE") {
        items = [legacyRow];
        return json({ deleted: true });
      }
      if (request.endsWith("/personalization?task_id=goal_demo")) return json({ enabled, items });
      return json({ detail: "not found" }, 404);
    }));
  });

  afterEach(() => vi.unstubAllGlobals());
  function open() {
    render(<MemoryRouter><MemorySettingsPanel active goalId="goal_demo" /></MemoryRouter>);
  }

  it("pauses globally without deleting and links to original records separately", async () => {
    open();
    const toggle = await screen.findByRole("switch", { name: "跨聊天个性化" });
    fireEvent.click(toggle);
    expect(await screen.findByText("已暂停个性化，已有数据未删除。")).toBeVisible();
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(screen.getByRole("link", { name: "手写笔记" })).toHaveAttribute("href", "/goals/goal_demo/notes");
    expect(vi.mocked(fetch).mock.calls).not.toContainEqual(expect.arrayContaining([expect.any(String), expect.objectContaining({ method: "DELETE" })]));
  });

  it("lists scoped items, supports search, and requires confirmation for scoped forget", async () => {
    open();
    expect(await screen.findByText("已掌握")).toBeVisible();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "无关" } });
    expect(screen.queryByText("已掌握")).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "过拟合" } });
    fireEvent.click(screen.getByRole("button", { name: "忘记：过拟合" }));
    expect(screen.getByText("忘记「过拟合」？")).toBeVisible();
    const deletions = () => vi.mocked(fetch).mock.calls.filter(([, cfg]) => cfg?.method === "DELETE");
    expect(deletions()).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "确认忘记" }));
    await waitFor(() => expect(screen.queryByText("已掌握")).not.toBeInTheDocument());
    expect(deletions()[0][0]).toEqual(expect.stringContaining("/personalization/items/local_user%3A123?task_id=goal_demo"));
    expect(screen.queryByText("清空全部记忆")).not.toBeInTheDocument();
  });

  it("requires an explicit current-goal confirmation and never calls legacy clear-all", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "忘记当前岗位的画像和历史召回" }));
    expect(screen.getByText(/保留通用偏好、原聊天、手写笔记/)).toBeVisible();
    const deleted = () => vi.mocked(fetch).mock.calls.filter(([, config]) => config?.method === "DELETE");
    expect(deleted()).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(deleted()).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "忘记当前岗位的画像和历史召回" }));
    fireEvent.click(screen.getByRole("button", { name: "确认忘记" }));
    expect(await screen.findByText(/已清除该岗位的画像与跨聊天索引/)).toBeVisible();
    expect(deleted()).toHaveLength(1);
    expect(deleted()[0][0]).toEqual(expect.stringMatching(/\/personalization\/goals\/goal_demo$/));
    expect(vi.mocked(fetch).mock.calls.every(([path]) => !String(path).includes("clear-all"))).toBe(true);
  });

  it("does not expose a false toggle or delete action when an old backend serves HTML", async () => {
    vi.mocked(fetch).mockImplementation(async () => new Response("<!doctype html>", {
      status: 200, headers: { "Content-Type": "text/html" },
    }));
    open();
    expect(await screen.findByRole("alert")).toHaveTextContent("本机服务还未载入新的隐私设置");
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /忘记/ })).not.toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.every(([, config]) => !config?.method)).toBe(true);
  });

});
