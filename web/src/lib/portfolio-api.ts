import { apiFetch, apiGet, apiSend } from "./api";

export type SheetSelection = { card_id: string; title: string; modules: number[]; uncertainties: number[] };
export type SheetBrief = {
  card_id: string;
  title: string;
  modules: { label: string; evidence: string }[];
  uncertainties: string[];
};
export type BriefPreview = { brief: SheetBrief; approval: string };
export type SheetItem = { id: string; version: number; created_at: string; title: string };
export type SheetVersion = Omit<SheetItem, "title"> & { brief: SheetBrief };

const base = (goal: string) => "/goals/" + encodeURIComponent(goal) + "/portfolio";
const entry = (goal: string, id: string) => base(goal) + "/sheets/" + encodeURIComponent(id);
export const portfolioKeys = {
  capabilities: (goal: string) => ["portfolio", goal, "capabilities"] as const,
  sheets: (goal: string) => ["portfolio", goal, "sheets"] as const,
};
export const portfolioCapabilities = (goal: string) => apiGet<{ sheet: boolean }>(base(goal) + "/capabilities");
export const listSheets = (goal: string) => apiGet<SheetItem[]>(base(goal) + "/sheets");
export const getPortfolioSheet = (goal: string, id: string) => apiGet<SheetVersion>(entry(goal, id));
export const removePortfolioSheet = (goal: string, id: string) => apiSend(entry(goal, id), "DELETE");
export const previewPortfolioBrief = (goal: string, selection: SheetSelection) =>
  apiSend<BriefPreview>(base(goal) + "/brief", "POST", selection);
export const confirmPortfolioSheet = (goal: string, selection: SheetSelection, approval: string) =>
  apiSend<SheetVersion>(base(goal) + "/sheets", "POST", { ...selection, approval, reviewed: true });
export async function getPortfolioFile(goal: string, id: string, mode: "svg" | "print", signal: AbortSignal) {
  const response = await apiFetch(entry(goal, id) + "/file?mode=" + mode, { signal });
  const expects = mode === "svg" ? "image/svg+xml" : "text/html";
  if (!(response.headers.get("content-type") ?? "").startsWith(expects)) throw new Error("展示稿文件暂不可用");
  return response.blob();
}
