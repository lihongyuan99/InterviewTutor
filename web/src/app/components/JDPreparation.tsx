import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";
import { goalKeys } from "../../lib/goals";
import {
  advanceJDRun, chooseJDStep, confirmJDRun, getJDCitation, getJDRun, jdKeys, listJDRuns, replayJDRun, startJDRun,
  type Advice, type Citation, type JDRun, type Replay, type RunSummary, type Step,
} from "../../lib/jd-prep-api";
import { listMaterials, prepKeys, type Material, type Selection } from "../../lib/prep-api";
import "./JDPreparation.css";

const empty = { resume_id: "", jd_id: "" };
const names = { evidence: "提取证据", questions: "匹配原题", draft: "拟定追加步骤", confirmed: "正式计划已追加" } as const;
const buttons: Record<Step, string> = { evidence: "提取所选材料证据", questions: "从固定题库匹配原题", draft: "生成计划对照草案" };
const states: Record<RunSummary["status"], string> = { active: "进行中", draft: "待确认", confirmed: "已追加", stale: "需新版本" };

export function JDPreparation({ goalId, initialSelection, onDocuments, onPractice }: {
  goalId: string;
  initialSelection?: Selection;
  onDocuments: () => void;
  onPractice: () => void;
}) {
  const cache = useQueryClient();
  const [selection, setSelection] = useState(initialSelection ?? empty);
  const [current, setCurrent] = useState<JDRun | null>(null);
  const [citation, setCitation] = useState<Citation | null>(null);
  const [replay, setReplay] = useState<Replay | null>(null);
  const [advice, setAdvice] = useState<Advice | null>(null);
  const [allowAdvice, setAllowAdvice] = useState(false);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const operation = useRef<string | null>(null);
  const running = useRef(false);
  const docs = useQuery({
    queryKey: prepKeys.materials(goalId), queryFn: () => listMaterials(goalId), retry: false,
  });
  const runs = useQuery({ queryKey: jdKeys.runs(goalId), queryFn: () => listJDRuns(goalId), retry: false });
  const resumes = docs.data?.filter((item) => item.kind === "resume") ?? [];
  const jobs = docs.data?.filter((item) => item.kind === "jd") ?? [];
  const selected = resumes.some(({ id }) => id === selection.resume_id) && jobs.some(({ id }) => id === selection.jd_id);

  async function perform(label: string, action: () => Promise<void>) {
    if (running.current) return;
    running.current = true;
    setBusy(label);
    setError("");
    try { await action(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "操作未完成，请重试。"); }
    finally { setBusy(""); running.current = false; }
  }

  function acceptRun(run: JDRun) {
    setCurrent(run);
    setConsent(false);
    setCitation(null);
    setReplay(null);
    setAdvice(null);
    setAllowAdvice(false);
    void cache.invalidateQueries({ queryKey: jdKeys.runs(goalId) });
    if (run.status === "confirmed") void cache.invalidateQueries({queryKey: goalKeys.plan(goalId) });
  }

  function setSource(kind: keyof Selection, value: string) {
    operation.current = null;
    setSelection((old) => ({ ...old, [kind]: value }));
  }

  function refresh(id: string) {
    void perform("读取本机检查点…", async () => acceptRun(await getJDRun(goalId, id)));
  }

  function openRef(ref: string) {
    if (!current) return;
    const id = current.id;
    void perform("查看此次引用对应的原文…", async () => setCitation(await getJDCitation(goalId, id, ref)));
  }

  const sourcePicker = (field: keyof Selection, label: string, items: Material[]) =>
    <label>{label}
      <select value={selection[field]} disabled={!!busy || !items.length}
        onChange={(event) => setSource(field, event.target.value)}>
        <option value="">请选择</option>
        {items.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select>
    </label>;

  return <div className="prep-workspace jd-prep-workspace">
    <p className="prep-summary">选一份简历和一份岗位 JD。证据、原题及计划草案逐项保存在本机，可关掉再回来继续。默认不联网、不调用模型。</p>
    {error && <p className="prep-error" role="alert">{error}</p>}
    {busy && <p className="prep-status" role="status">{busy}</p>}
    <div className="prep-columns jd-prep-columns">
      <section aria-label="选择备战材料与版本">
        <h3>本次使用的材料</h3>
        {docs.isError && <p role="alert">材料暂不可读。<button type="button" onClick={() => void docs.refetch()}>重试</button></p>}
        {sourcePicker("resume_id", "本次简历", resumes)}
        {sourcePicker("jd_id", "本次岗位 JD", jobs)}
        {!selected && <p>请选择一份简历和一份岗位 JD；没有材料时，先<button type="button" onClick={onDocuments}>添加材料</button>。</p>}
        <button className="prep-primary" type="button" disabled={!selected || !!busy} onClick={() => void perform(
          "创建新备战版本…", async () => {
            const id = operation.current ?? (operation.current = window.crypto.randomUUID());
            const run = await startJDRun(goalId, selection, id);
            operation.current = null;
            acceptRun(run);
          },
        )}>开始新备战版本</button>
        <h4 className="jd-run-history-title">已保存在本机的版本</h4>
        {runs.isError && <p role="alert">版本暂不可读。<button type="button" onClick={() => void runs.refetch()}>重试</button></p>}
        {!runs.isLoading && !runs.isError && !runs.data?.length && <p>暂无备战版本。</p>}
        {!!runs.data?.length && <ul className="prep-list">{runs.data.map((item) => <li key={item.id}>
          <button type="button" disabled={!!busy} aria-pressed={current?.id === item.id} onClick={() => refresh(item.id)}>
            V{item.version} · {states[item.status]} · {new Date(item.created_at).toLocaleDateString()}
          </button>
        </li>)}</ul>}
      </section>
      <section aria-label="备战过程与结果">
        <h3>{current ? "备战版本 V" + current.version : "从检查点继续"}</h3>
        {!current && <p>开始新版本，或点左侧已保存的版本，继续上次停下的步骤。</p>}
        {current && <>
          {current.sources && <p className="jd-run-provenance">{current.sources.resume} ＋ {current.sources.jd}</p>}
          <ol className="jd-run-steps" aria-label="检查点">
            {(["evidence", "questions", "draft", "confirmed"] as const).map((step) => <li key={step}
              aria-current={current.next_step === step ? "step" : undefined}>
              {current.events.some((event) => event.step === step) ? "✓ " : "○ "}{names[step]}
            </li>)}
          </ol>
          <button type="button" className="prep-secondary" disabled={!!busy} onClick={() => refresh(current.id)}>刷新此版本</button>
          <button type="button" className="prep-secondary" disabled={!!busy || current.status === "stale" || !current.sources}
            onClick={() => void perform("从冻结材料与题库重新计算，不写计划…", async () => {
              setReplay(await replayJDRun(goalId, current.id));
            })}>只读回放</button>
          {current.blocked_reason && <p className="prep-error" role="alert">{current.blocked_reason}</p>}
          {current.events.length > 0 && <details className="jd-run-result">
            <summary>检查点与脱敏事件</summary>
            <ul>{current.events.map((event) => <li key={event.step}>
              {names[event.step]} · {new Date(event.at).toLocaleString()}
              {event.trace && <> · {event.trace.tool} · {event.trace.count} 项 · {event.trace.attempts} 次执行{event.trace.selected_by === "model" ? " · 模型选择" : event.trace.selected_by === "local_fallback" ? " · 本机判断" : ""}</>}
            </li>)}</ul>
            {current.failures?.map((item) => <p key={item.step}>{names[item.step]}有过 {item.attempts} 次未完成，保留已完成的检查点。</p>)}
          </details>}
          {replay && <div className="jd-run-result" aria-label="只读回放结果">
            <h4>只读回放</h4>
            <p>从原材料重新计算，没有更新检查点，也没有写入正式计划。</p>
            <ul>{replay.trace.map((trace) => <li key={trace.step}>{names[trace.step]} · {trace.count} 项 · {
              replay.matches_saved[trace.step] === null ? "没有旧结果可比" :
                replay.matches_saved[trace.step] ? "与保存时一致" : "与保存时不同（不会覆盖）"
            }</li>)}</ul>
          </div>}
          {current.next_step && current.status !== "stale" && (() => {
            const step = current.next_step;
            return <button type="button" className="prep-primary" disabled={!!busy} onClick={() => void perform(
              "保存检查点…", async () => acceptRun(await advanceJDRun(goalId, current, step)),
            )}>{buttons[step]}</button>;
          })()}

          {current.next_step && current.status !== "stale" && current.sources && <details className="jd-run-result">
            <summary>由模型选择下一步（可选）</summary>
            <p>默认关闭。本次只向当前模型发送阶段和数量，不传简历、JD、题目、目标标识或聊天。可能使用模型额度。若选择继续，只完成当前一步，不写正式计划。</p>
            <label className="prep-consent"><input type="checkbox" checked={allowAdvice} disabled={!!busy}
              onChange={(event) => setAllowAdvice(event.target.checked)} /> 允许本次发送非文本运行统计</label>
            <button type="button" className="prep-secondary" disabled={!!busy || !allowAdvice} onClick={() => void perform(
              "正在选择并核验当前步骤…", async () => {
                setAllowAdvice(false);
                const next = await chooseJDStep(goalId, current);
                if (next.run) acceptRun(next.run);
                setAdvice(next);
              },
            )}>由模型选择下一步</button>
          </details>}
          {advice && <p className="prep-status" role="status">
            {advice.provider_used ? "模型选择：" : "模型暂不可用，使用本机规则："}
            {advice.executed ? "已保存当前步骤的本机检查点。" : "先查看或补充材料，检查点未推进。"}
            正式计划没有改动。
          </p>}
          {!!current.evidence?.length && <div className="jd-run-result">
            <h4>岗位要求与已有证据</h4>
            {current.evidence.map((row) => <div className="jd-result-row" key={row.id}>
              <button type="button" disabled={!!busy} onClick={() => openRef(row.id)}>{row.id} · 查看 JD 原文</button>
              <p>{row.requirement.text}</p>
              {row.evidence ? <>
                <button type="button" disabled={!!busy} onClick={() => openRef(row.evidence!.id)}>{row.evidence.id} · 查看简历原文</button>
                <p>{row.evidence.text}</p><p className="jd-run-provenance">候选引用，不代表已验证完整经历。</p>
              </> : <p className="jd-run-provenance">{row.evidence_disposition === "limited"
                ? "材料只显示部分经历或由他人承担，需补本人证据。"
                : row.evidence_disposition === "explicit_gap"
                  ? "材料有明确的未做或未使用表述，不作正向证据。"
                  : "没有在这份简历找到支持证据，不代表你没有对应经历。"}</p>}
            </div>)}
          </div>}
          {citation && <aside className="jd-citation" aria-label="证据原文">
            <header><strong>{citation.ref} · {citation.location}</strong>
              <button type="button" aria-label="关闭证据原文" onClick={() => setCitation(null)}>关闭</button></header>
            <p>{citation.name}</p>
            <blockquote>{citation.text}</blockquote>
          </aside>}
          {current.questions && <div className="jd-run-result">
            <h4>题库原题 {current.questions.items.length} / {current.questions.requested}</h4>
            <p className="jd-run-provenance">固定题库：{current.snapshot_id}</p>
            {current.questions.explanation && <p>{current.questions.explanation}</p>}
            <ul>{current.questions.items.map((item) => <li key={item.question_id}>
              <Link to={item.href} onClick={onPractice}>{item.question}</Link>
            </li>)}</ul>
          </div>}
          {current.draft && <div className="jd-run-result jd-plan-diff">
            <h4>{current.status === "confirmed" ? "这次已确认的追加内容" : "正式计划追加草案"}</h4>
            <p>保留原有 {current.draft.existing_count} 项步骤、已有勾选、笔记和其他草案。下面只是在末尾增加。</p>
            {current.draft.additions.length ? <ul>{current.draft.additions.map((item) => <li key={item.text}>
              <span aria-hidden="true">＋ </span>{item.text}
              {item.refs.map((ref) => <button type="button" className="jd-run-ref" key={ref} disabled={!!busy}
                onClick={() => openRef(ref)}>{ref}</button>)}
            </li>)}</ul> : <p>现有计划已包括这些步骤，没有新的内容要写入。</p>}
            {current.status === "draft" && !current.blocked_reason && !!current.draft.additions.length && <>
              <label className="prep-consent"><input type="checkbox" checked={consent} disabled={!!busy}
                onChange={(event) => setConsent(event.target.checked)} /> 我已核对这些新增步骤，允许追加到正式计划</label>
              <button type="button" className="prep-primary" disabled={!consent || !!busy} onClick={() => {
                const approval = current.draft?.approval;
                if (!approval) return;
                void perform("正在确认此次追加…", async () => {
                  acceptRun(await confirmJDRun(goalId, current, approval));
                });
              }}>确认追加，不覆盖原计划</button>
            </>}
          </div>}
          {current.receipt && <p className="jd-plan-receipt" role="status">已追加 {current.receipt.added} 项到正式计划。与原计划和其他备战版本独立。</p>}
        </>}
      </section>
    </div>
  </div>;
}
