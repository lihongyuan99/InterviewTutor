export type TutorContextUsage = {
  estimator: "interview-tutor-text-v1";
  role: "tutor" | "aggregator";
  model_id: string;
  effort?: "none" | "low" | "high" | "max" | null;
  project_window: number;
  input_limit: number;
  input_used: number;
  output_reserved: number;
  template_reserve: number;
  instructions: number;
  background: number;
  history: number;
  current_turn: number;
};
const numbers = [
  "project_window", "input_limit", "input_used", "output_reserved", "template_reserve",
  "instructions", "background", "history", "current_turn",
] as const;

export function readTutorContextUsage(value: unknown): TutorContextUsage | undefined {
  if (!value || typeof value !== "object") return;
  const usage = value as TutorContextUsage;
  if (usage.estimator !== "interview-tutor-text-v1" || (usage.role !== "tutor" && usage.role !== "aggregator")
    || typeof usage.model_id !== "string" || !usage.model_id || usage.model_id.length > 200
    || (usage.effort != null && !["none", "low", "high", "max"].includes(usage.effort))
    || numbers.some((name) => !Number.isSafeInteger(usage[name]) || usage[name] < 0)
    || usage.input_limit < 128 || usage.input_used < 1 || usage.input_used > usage.input_limit
    || usage.project_window !== usage.input_limit + usage.output_reserved + usage.template_reserve
    || usage.input_used !== usage.instructions + usage.background + usage.history + usage.current_turn) return;
  return usage;
}
