export type KnowledgeScope = {
  question_id?: string;
  snapshot_id?: string;
  dimension?: string;
  source_file?: string;
};

export function knowledgePath(
  goalId: string, options: KnowledgeScope & { q?: string } = {},
) {
  const params = new URLSearchParams({ knowledge: "1" });
  for (const [name, value] of Object.entries(options)) if (value) params.set(name, value);
  return `/goals/${encodeURIComponent(goalId)}/tutor?${params}`;
}

export function knowledgePracticePath(goalId: string, id: string, snapshot?: string) {
  const params = new URLSearchParams({ question_id: id });
  if (snapshot) params.set("snapshot_id", snapshot);
  return `/goals/${encodeURIComponent(goalId)}/practice?${params}`;
}
