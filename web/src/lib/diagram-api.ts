import { apiFetch, apiGet, apiSend } from "./api";
import type { PracticeLink } from "./prep-api";

export type ObservedModule = { label: string; evidence: string };
export type DiagramObservations = { modules: ObservedModule[]; uncertainties: string[] };
export type Diagram = {
  id: string; name: string; mime: string; width: number; height: number;
  byte_count: number; created_at: string; observed?: 0 | 1;
};
export type DiagramPreview = Diagram & {
  observations: DiagramObservations | null; approval: string; destination: string; instructions: string;
};
export type DiagramCardSummary = { id: string; diagram_id: string; created_at: string; name: string };
export type DiagramCard = Omit<DiagramCardSummary, "name"> & { payload: {
  image_name: string; observations: DiagramObservations;
  questions: { text: string; source: number[]; focus: string }[];
  related: PracticeLink[];
} };

export const maxDiagramBytes = 4 * 1024 * 1024;
export const diagramKeys = {
  images: (goal: string) => ["prep-diagrams", goal, "images"] as const,
  cards: (goal: string) => ["prep-diagrams", goal, "cards"] as const,
};
const base = (goal: string) => `/goals/${encodeURIComponent(goal)}/diagrams`;
const path = (goal: string, id: string) => `${base(goal)}/${encodeURIComponent(id)}`;
const cardPath = (goal: string, id: string) => `${base(goal)}/cards/${encodeURIComponent(id)}`;

export const listDiagrams = (goal: string) => apiGet<Diagram[]>(base(goal));
export const listDiagramCards = (goal: string) => apiGet<DiagramCardSummary[]>(`${base(goal)}/cards`);
export const getDiagram = (goal: string, id: string) => apiGet<DiagramPreview>(path(goal, id));
export const getDiagramCard = (goal: string, id: string) => apiGet<DiagramCard>(cardPath(goal, id));
export const deleteDiagram = (goal: string, id: string) => apiSend(path(goal, id), "DELETE");
export const deleteDiagramCard = (goal: string, id: string) => apiSend(cardPath(goal, id), "DELETE");
export const getDiagramImage = async (goal: string, id: string, signal?: AbortSignal) =>
  (await apiFetch(`${path(goal, id)}/image`, { signal })).blob();

export const uploadDiagram = async (goal: string, image: File) => {
  const response = await apiFetch(base(goal), {
    method: "POST",
    body: image,
    headers: { "Content-Type": "application/octet-stream", "X-Material-Filename": encodeURIComponent(image.name) },
  });
  return (await response.json()) as Diagram;
};
export const analyzeDiagram = (goal: string, id: string, approval: string) =>
  apiSend<DiagramObservations>(`${path(goal, id)}/analyze`, "POST", { consent: true, approved_preview: approval });
export const createDiagramCard = (goal: string, id: string, observations: DiagramObservations) =>
  apiSend<DiagramCard>(`${path(goal, id)}/cards`, "POST", { reviewed: true, observations });

export async function downloadDiagramCard(goal: string, id: string) {
  const url = URL.createObjectURL(await (await apiFetch(`${cardPath(goal, id)}/markdown`)).blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = `architecture-card-${id.slice(0, 8)}.md`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
