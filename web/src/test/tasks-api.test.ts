import { afterEach, describe, expect, it, vi } from "vitest";
import { API_BASE_URL } from "../lib/api";
import { deleteTask, getTask, listTasks, updateTask, updateTaskStatus, upsertTask } from "../lib/tasks-api";

describe("typed tasks transport", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("keeps task encoding, request methods, and JSON shapes", async () => {
    const id = "岗位 A/1#2";
    const item = { id, title: "岗位 A", icon: "🎯", kind: "interview_goal", status: "active" };
    const json = (body: object) => new Response(JSON.stringify(body));
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json({ tasks: [item] }))
      .mockResolvedValueOnce(json(item))
      .mockResolvedValueOnce(json(item))
      .mockResolvedValueOnce(json({ ...item, target_companies: ["测试公司"] }))
      .mockResolvedValueOnce(json({ ...item, status: "archived" }))
      .mockResolvedValueOnce(json({ deleted: true }));
    vi.stubGlobal("fetch", fetchMock);

    expect(await listTasks()).toEqual([item]);
    expect(await getTask(id)).toEqual(item);
    await upsertTask({ task_id: id, target_role: "岗位 A" });
    await updateTask(id, { target_companies: ["测试公司"] });
    await updateTaskStatus(id, { status: "archived" });
    expect(await deleteTask(id)).toEqual({ deleted: true });

    const path = `/tasks/${encodeURIComponent(id)}`;
    expect(fetchMock.mock.calls.every(([url]) => url.startsWith(API_BASE_URL + "/tasks"))).toBe(true);
    const shape = fetchMock.mock.calls.map(([url, init]) => [
      url.slice(API_BASE_URL.length),
      init?.method || "GET",
      init?.body ? JSON.parse(init.body) : null,
    ]);
    expect(shape).toEqual([
      ["/tasks", "GET", null],
      [path, "GET", null],
      ["/tasks", "POST", { task_id: id, target_role: "岗位 A" }],
      [path, "PATCH", { target_companies: ["测试公司"] }],
      [`${path}/status`, "PATCH", { status: "archived" }],
      [path, "DELETE", null],
    ]);
  });

  it("preserves the existing backend error message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ detail: "Task not found" }), { status: 404 },
    )));
    await expect(getTask("missing")).rejects.toThrow("Task not found");
  });
});
