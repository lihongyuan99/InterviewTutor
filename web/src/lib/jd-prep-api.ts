import { apiGet, apiSend } from "./api";
import type { PracticeLink, Selection } from "./prep-api";

export type Step = "evidence" | "questions" | "draft";
export type Trace = { step: Step; tool: string; status: string; count: number; attempts: number; strategy?: string; selected_by?: "model" | "local_fallback" | "user" };
export type RunSummary = {
  id: string;
  version: number;
  workflow_version: number;
  created_at: string;
  resume_id: string;
  jd_id: string;
  snapshot_id: string;
  revision: number;
  next_step: Step | null;
  status: "active" | "draft" | "confirmed" | "stale";
  events: { step: Step | "confirmed"; at: string; trace?: Trace | null }[];
};
export type Quote = { location: string; text: string };
export type JDRun = RunSummary & {
  sources?: { resume: string; jd: string } | null;
  blocked_reason?: string | null;
  evidence?: { id: string; requirement: Quote; keywords: string[]; missing_keywords: string[];
               evidence: (Quote & { id: string }) | null; evidence_disposition?: "candidate" | "limited" | "explicit_gap" | "not_found" | null }[] | null;
  questions?: { requested: number; explanation: string | null; items: (PracticeLink & { snapshot_id: string; source_file: string })[] } | null;
  draft?: { approval: string; existing_count: number; additions: { text: string; refs: string[]; question_id?: string }[] } | null;
  receipt?: { added: number; committed_at: string } | null;
  failures?: { step: Step; code: string; attempts: number; last_at: string }[];
};
export type Citation = { ref: string; kind: "resume" | "jd"; name: string; location: string; text: string };
export type Replay = { run_id: string; snapshot_id: string; dry_run: true; plan_written: false;
                       checkpoint_written: false; matches_saved: Record<Step, boolean | null>; trace: Trace[] };
export type Advice = { phase: Step; suggestion: "continue" | "ask_user"; provider_used: boolean; executed: boolean; run: JDRun | null };

const base = (goal: string) => "/goals/" + encodeURIComponent(goal) + "/prep/jd-runs";
const path = (goal: string, run: string) => base(goal) + "/" + encodeURIComponent(run);
export const jdKeys = { runs: (goal: string) => ["jd-prep", goal, "runs"] as const };
export const listJDRuns = (goal: string) => apiGet<RunSummary[]>(base(goal));
export const getJDRun = (goal: string, run: string) => apiGet<JDRun>(path(goal, run));
export const startJDRun = (goal: string, selection: Selection, operation: string) =>
  apiSend<JDRun>(base(goal), "POST", { ...selection, operation_id: operation });
export const advanceJDRun = (goal: string, run: JDRun, step: Step) =>
  apiSend<JDRun>(path(goal, run.id) + "/steps/" + step, "POST", { revision: run.revision });
export const confirmJDRun = (goal: string, run: JDRun, approval: string) =>
  apiSend<JDRun>(path(goal, run.id) + "/confirm", "POST", { approval, consent: true });
export const getJDCitation = (goal: string, run: string, reference: string) =>
  apiGet<Citation>(path(goal, run) + "/citations/" + encodeURIComponent(reference));
export const replayJDRun = (goal: string, run: string) =>
  apiSend<Replay>(path(goal, run) + "/replay", "POST", {});
export const chooseJDStep = (goal: string, run: JDRun) =>
  apiSend<Advice>(path(goal, run.id) + "/choose-next", "POST", { revision: run.revision, consent: true });
