import { apiFetch, apiGet, apiSend } from "./api";

export type MaterialKind = "resume" | "jd" | "reference";
export type Material = {
  id: string;
  kind: MaterialKind;
  name: string;
  status: "ready";
  created_at: string;
  source: string;
};
export type Section = { location: string; text: string };
export type Evidence = {
  id: string;
  requirement: Section;
  keywords: string[];
  missing_keywords?: string[];
  evidence: (Section & { id: string }) | null;
};
export type PracticeLink = {
  question_id: string;
  question: string;
  dimension: string;
  kind: "matched" | "general";
  href: string;
};
export type DraftPack = {
  sources: { resume: string; jd: string };
  evidence: Evidence[];
  questions: PracticeLink[];
};
export type PrepPackListItem = { id: string; version: number; mode: "local" | "workbuddy"; created_at: string };
export type PrepPack = PrepPackListItem & {
  resume_id: string;
  jd_id: string;
  payload: DraftPack & { actions: { text: string; refs: string[] }[]; notes?: string };
};
export type Selection = { resume_id: string; jd_id: string };
export type PrepPreview = {
  payload: DraftPack;
  system_prompt: string;
  gateway_text: string;
  approval: string;
  destination: string;
};

export const maxUploadBytes = 4 * 1024 * 1024;

export const prepKeys = {
  materials: (goal: string) => ["prep", goal, "materials"] as const,
  packs: (goal: string) => ["prep", goal, "packs"] as const,
};

const base = (goal: string) => `/goals/${encodeURIComponent(goal)}/prep`;
const materialPath = (goal: string, id: string) => `${base(goal)}/materials/${encodeURIComponent(id)}`;
const packPath = (goal: string, id: string) => `${base(goal)}/packs/${encodeURIComponent(id)}`;

export const listMaterials = (goal: string) => apiGet<Material[]>(`${base(goal)}/materials`);
export const getMaterial = (goal: string, id: string) => apiGet<Material & { sections: Section[] }>(materialPath(goal, id));
export const deleteMaterial = (goal: string, id: string) => apiSend(materialPath(goal, id), "DELETE");
export const pasteJd = (goal: string, text: string) => apiSend<Material>(`${base(goal)}/materials/paste`, "POST", { text });
export const uploadMaterial = async (goal: string, kind: MaterialKind, file: File) => {
  const response = await apiFetch(`${base(goal)}/materials/upload?kind=${kind}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream", "X-Material-Filename": encodeURIComponent(file.name) },
    body: file,
  });
  return (await response.json()) as Material;
};

export const previewPack = (goal: string, selection: Selection) =>
  apiSend<PrepPreview>(`${base(goal)}/preview`, "POST", selection);
export const generatePack = (goal: string, selection: Selection, mode: PrepPack["mode"], approval?: string) =>
  apiSend<PrepPack>(`${base(goal)}/packs`, "POST", { ...selection, mode, approved_preview: approval });
export const listPacks = (goal: string) => apiGet<PrepPackListItem[]>(`${base(goal)}/packs`);
export const getPack = (goal: string, id: string) => apiGet<PrepPack>(packPath(goal, id));
export const revisePack = (goal: string, id: string, notes: string) =>
  apiSend<PrepPack>(`${packPath(goal, id)}/revision`, "POST", { notes });
export const deletePack = (goal: string, id: string) => apiSend(packPath(goal, id), "DELETE");

export async function downloadPack(goal: string, pack: PrepPackListItem) {
  const resp = await apiFetch(`${packPath(goal, pack.id)}/markdown`);
  const url = URL.createObjectURL(await resp.blob());
  const element = document.createElement("a");
  element.href = url;
  element.download = `prep-pack-v${pack.version}.md`;
  document.body.appendChild(element);
  element.click();
  element.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
