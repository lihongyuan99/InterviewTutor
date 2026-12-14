import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TutorForkDialog } from "../app/components/TutorBranches";
import type { ForkAnchor } from "../lib/session-branches";

const root = "/history/tasks/goal_fixture/branches";
const anchor: ForkAnchor = { source_id:"main_session", anchor_id:"main_session-2", mode:"edit" };
const revision = "a".repeat(64);
const makePreview = (window: number | null = null) => ({
  source_id:"main_session", root_session_id:"main_session", mode:"edit", revision, draft:"原始问题",
  available_turns:3, included_turns:window || 3, earlier_omitted_turns:window ? 3-window : 0,
  later_omitted_turns:2, requires_shorter_window:false,
  rows:[{message_id:"old-0",role:"user",content:"真正纳入的提问",timestamp:""}],
});

afterEach(() => vi.unstubAllGlobals());

describe("conversation fork preview", () => {
  it("only previews on open, preserves editing when changing window, then stages a draft without sending", async () => {
    const fetcher = vi.fn(async (url: string, init: RequestInit) => {
      const body = JSON.parse(String(init.body));
      if (url.endsWith(root + "/preview")) return Response.json(makePreview(body.window_turns));
      if (url.endsWith(root)) return Response.json({ branch_id:"branch-" + "a".repeat(32), task_id:"goal_fixture", draft:body.draft });
      throw Error("unexpected route " + url);
    });
    vi.stubGlobal("fetch", fetcher);
    vi.stubGlobal("crypto", {randomUUID:() => "00000000-0000-4000-8000-000000000000"});
    const open = vi.fn();
    render(<TutorForkDialog taskId="goal_fixture" anchor={anchor} close={vi.fn()} onCreated={open} />);
    const draft = await screen.findByRole("textbox", {name:"修改后的问题（只作为草稿）"});
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(screen.getByText("真正纳入的提问")).toBeTruthy();
    fireEvent.change(draft, {target:{value:"新问题草稿"}});
    fireEvent.change(screen.getByRole("combobox",{name:"保留范围"}), {target:{value:"1"}});
    await screen.findByText("即将保留 1 轮");
    expect((draft as HTMLTextAreaElement).value).toBe("新问题草稿");
    expect(JSON.parse(String(fetcher.mock.calls[1][1].body))).toMatchObject({window_turns:1,revision});
    fireEvent.click(screen.getByRole("button",{name:"创建并查看分支"}));
    await waitFor(() => expect(open).toHaveBeenCalledOnce());
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(JSON.parse(String(fetcher.mock.calls[2][1].body))).toMatchObject({draft:"新问题草稿",window_turns:1,revision});
  });

  it("does not create an out-of-date preview", async () => {
    const fetcher = vi.fn(async (_url: string, init: RequestInit) => JSON.parse(String(init.body)).window_turns
      ? Response.json({ detail:"来源会话已更新，请重新预览。" },{status:409}) : Response.json(makePreview()));
    vi.stubGlobal("fetch", fetcher);
    const open = vi.fn();
    render(<TutorForkDialog taskId="goal_fixture" anchor={anchor} close={vi.fn()} onCreated={open} />);
    const range = await screen.findByRole("combobox",{name:"保留范围"});
    fireEvent.change(range, {target:{value:"1"}});
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect((screen.getByRole("button",{name:"创建并查看分支"}) as HTMLButtonElement).disabled).toBe(true);
    expect(open).not.toHaveBeenCalled();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
});
