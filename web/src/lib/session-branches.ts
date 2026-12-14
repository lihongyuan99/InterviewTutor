import { API_BASE_URL } from "./api";
import type { ReplySearchReport } from "./reply-sources";

export type ForkMode = "edit" | "rebuild" | "retry";
export type ForkAnchor = { source_id: string; anchor_id: string; mode: ForkMode };
export type BranchRow = { message_id: string; role: "user" | "assistant"; content: string; timestamp: string; metrics?: unknown; context_usage?: unknown; web_search?: ReplySearchReport };
export type BranchSummary = {
  branch_id: string; source_id: string; root_session_id: string; mode: ForkMode;
  created_at: string; last_updated: string; archived: boolean; seed_turns: number;
};
export type Branch = BranchSummary & {
  task_id: string; revision: string; draft: string; next_is_first: boolean; messages: BranchRow[];
};
export type ForkPreview = {
  source_id: string; root_session_id: string; mode: ForkMode; revision: string;
  rows: BranchRow[]; draft: string;
  included_turns: number; available_turns: number; earlier_omitted_turns: number; later_omitted_turns: number;
  requires_shorter_window: boolean;
};

export const FORK_LABELS: Record<ForkMode, string> = {
  edit: "编辑并开启新分支", rebuild: "从这里重建上下文", retry: "重试这条回答",
};

export const branchPath = (taskId: string, branchId?: string) =>
  `${API_BASE_URL}/history/tasks/${encodeURIComponent(taskId)}/branches${branchId ? "/"+encodeURIComponent(branchId) : ""}`;

export class BranchRequestError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export async function branchFetch<T>(url: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: { ...init.headers, ...(init.body ? { "Content-Type": "application/json" } : {}) },
    cache: "no-store",
  });
  const content = await response.json().catch(() => null);
  if (!response.ok || !content) {
    throw new BranchRequestError(typeof content?.detail === "string" ? content.detail :
      ([404, 405].includes(response.status) || response.ok ? "当前服务没有找到分支功能或指定分支。" : `分支请求失败（${response.status}）`), response.status);
  }
  return content as T;
}

export const isBranchId = (value: string | null): value is string => /^branch-[0-9a-f]{32}$/.test(value || "");
export const newBranchOperation = () => crypto.randomUUID();
