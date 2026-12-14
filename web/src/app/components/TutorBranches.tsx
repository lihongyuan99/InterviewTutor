import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Archive, GitBranch, GitFork, History, MoreHorizontal, RotateCcw } from "lucide-react";
import { BranchRequestError, branchFetch, branchPath, FORK_LABELS, newBranchOperation, type Branch, type BranchSummary,
  type ForkAnchor, type ForkMode, type ForkPreview } from "../../lib/session-branches";
import { WorkDialog } from "./WorkDialog";
import "./TutorBranches.css";

const shortLabels: Record<ForkMode, string> = { edit: "编辑分支", rebuild: "重建上下文", retry: "重试分支" };

export function TutorMessageForkActions({ role, disabled, open }: {
  role: "user" | "assistant"; disabled: boolean; open: (mode: ForkMode) => void;
}) {
  const menu = useRef<HTMLDetailsElement>(null);
  return <details ref={menu} className="tutor-fork-actions" onBlur={(event) => {
    if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget as Node)) event.currentTarget.open = false;
  }} onKeyDown={(event) => { if (event.key === "Escape" && menu.current) {
    event.preventDefault(); menu.current.open = false; menu.current.querySelector("summary")?.focus();
  } }}>
    <summary aria-label={role === "user" ? "我的消息操作" : "导师回答操作"}
      title="对话分支操作" aria-disabled={disabled} onClick={(event) => { if (disabled) event.preventDefault(); }}>
      <MoreHorizontal size={15} aria-hidden="true" />
    </summary>
    <div className="tutor-fork-actions-menu">
      {([role === "user" ? "edit" : "retry", "rebuild"] as const).map((mode) =>
        <button key={mode} type="button" disabled={disabled} onClick={() => { if (menu.current) menu.current.open = false; open(mode); }}>
          {mode === "retry" ? <RotateCcw size={14} /> : <GitFork size={14} />}{FORK_LABELS[mode]}
        </button>)}
    </div>
  </details>;
}

export function TutorForkDialog({ taskId, anchor, close, onCreated }: {
  taskId: string; anchor: ForkAnchor; close: () => void; onCreated: (branch: Branch) => void;
}) {
  const [preview, setPreview] = useState<ForkPreview | null>(null);
  const [windowTurns, setWindowTurns] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [retryCreate, setRetryCreate] = useState(false);
  const revision = useRef<string | undefined>(undefined);
  const createId = useRef<{ value: string; key: string } | undefined>(undefined);
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError(""); setRetryCreate(false);
    void branchFetch<ForkPreview>(branchPath(taskId) + "/preview", {
      method: "POST", body: JSON.stringify({ ...anchor, window_turns: windowTurns, revision: revision.current }),
      signal: controller.signal,
    }).then((result) => {
      if (controller.signal.aborted) return;
      if (!revision.current) setDraft(result.draft);
      revision.current = result.revision;
      setPreview(result);
    }).catch((reason) => { if (!controller.signal.aborted) setError(reason.message); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [taskId, anchor, windowTurns]);

  const create = async () => {
    if (!preview || loading || saving || (error && !retryCreate) || preview.requires_shorter_window) return;
    const options = { ...anchor, window_turns: windowTurns, revision: preview.revision,
      ...(anchor.mode === "edit" ? { draft } : {}) };
    const key = JSON.stringify(options);
    if (createId.current?.key !== key) createId.current = { key, value: newBranchOperation() };
    setSaving(true); setError("");
    try {
      const branch = await branchFetch<Branch>(branchPath(taskId), {
        method: "POST", body: JSON.stringify({ ...options, operation_id: createId.current.value }),
      });
      if (mounted.current) onCreated(branch);
    } catch (reason) {
      if (mounted.current) {
        const canRetry = !(reason instanceof BranchRequestError) || reason.status >= 500;
        setRetryCreate(canRetry);
        setError(canRetry ? "没有确认创建。可重试同一次操作，不会复制分支。" :
          reason instanceof Error ? reason.message : "没有确认分支创建。");
      }
    } finally {
      if (mounted.current) setSaving(false);
    }
  };

  return <WorkDialog title={FORK_LABELS[anchor.mode]} close={() => { if (!saving) close(); }} wide>
    <div className="tutor-fork-dialog">
      <p>只复制下方可见正文，不带原聊天的其他消息、记忆、学习画像、简历、附件、笔记、计划或网页来源。原会话不变。</p>
      {anchor.mode === "rebuild" && <p>以选中轮的完整问答为终点。选择保留几轮，这之后的消息不会进入分支。</p>}
      {preview && <>
        <label className="tutor-fork-field">保留范围
          <select aria-label="保留范围" value={windowTurns ?? ""} disabled={loading || saving}
            onChange={(event) => setWindowTurns(event.target.value ? Number(event.target.value) : null)}>
            <option value="">所有较早轮次（{preview.available_turns} 轮）</option>
            {Array.from({ length: Math.min(preview.available_turns, 40) }, (_, i) => i + 1).map((value) =>
              <option key={value} value={value}>只保留最近 {value} 轮</option>)}
          </select>
        </label>
        {preview.requires_shorter_window ? <p role="alert">范围超过可复制上限。请选择更少的轮次再确认。</p>
          : <div className="tutor-fork-preview">
            <strong>即将保留 {preview.included_turns} 轮</strong>
            <span className="tutor-fork-muted">未纳入：较早 {preview.earlier_omitted_turns} 轮 · 此处起未保留 {preview.later_omitted_turns} 轮</span>
            {preview.rows.length === 0 && <p>不会携带之前的聊天正文。</p>}
            <ol>{preview.rows.map((row) => <li key={row.message_id}>
              <strong>{row.role === "user" ? "我" : "AI 导师"}</strong>
              <span>{row.content}</span>
            </li>)}</ol>
          </div>}
      </>}
      {anchor.mode === "edit" && preview && <label className="tutor-fork-field">
        修改后的问题（只作为草稿）
        <textarea rows={4} value={draft} maxLength={12000} disabled={saving} onChange={(event) => setDraft(event.target.value)} />
      </label>}
      {anchor.mode === "retry" && preview && <div className="tutor-fork-preview">
        <strong>重试的问题（不会自动发送）</strong><p className="tutor-fork-literal">{preview.draft}</p>
      </div>}
      {loading && <p role="status">正在读取已保存的消息…</p>}
      {error && <p role="alert">{error}</p>}
      <div className="tutor-fork-footer">
        <p>进入分支不会调用模型；发送时使用当前所选模型。重试和编辑的第一条消息不联网。</p>
        <button type="button" onClick={close} disabled={saving}>取消</button>
        <button type="button" className="tutor-fork-primary" onClick={() => void create()}
          disabled={!preview || loading || saving || (!!error && !retryCreate) || preview.requires_shorter_window || (anchor.mode === "edit" && !draft.trim())}>
          {saving ? "正在创建…" : retryCreate ? "重试创建" : "创建并查看分支"}
        </button>
      </div>
    </div>
  </WorkDialog>;
}

export function TutorBranchBar({ branch, taskId, busy, onOpen, onOriginal, onUpdate, onAvailability }: {
  branch?: Branch; taskId: string; busy: boolean; onOpen: (id: string) => void;
  onOriginal: (id: string) => void; onUpdate: (value: Branch) => void; onAvailability: (value: boolean) => void;
}) {
  const [available, setAvailable] = useState(false);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const [listing, setListing] = useState<BranchSummary[]>([]);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!taskId) return;
    const controller = new AbortController();
    void branchFetch<{ branches: BranchSummary[] }>(branchPath(taskId), { signal: controller.signal }).then((data) => {
      if (Array.isArray(data.branches)) { setAvailable(true); onAvailability(true); setListing(data.branches); }
    }).catch(() => { if (!controller.signal.aborted) { setAvailable(false); onAvailability(false); } });
    return () => controller.abort();
  }, [taskId, branch?.branch_id, branch?.last_updated, open]);
  async function changeArchive() {
    if (!branch || busy || saving) return;
    setSaving(true); setError("");
    try {
      onUpdate(await branchFetch<Branch>(branchPath(taskId, branch.branch_id), {
        method: "PATCH", body: JSON.stringify({ archived: !branch.archived, revision: branch.revision }),
      }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "分支状态未更新，请刷新。");
    } finally { setSaving(false); }
  }
  if (!branch && !available) return null;
  return <div className="tutor-branch-bar">
    {branch && <>
      <span className="tutor-branch-badge"><GitBranch size={14} />{shortLabels[branch.mode]}{branch.archived && " · 已归档"}</span>
      <button type="button" onClick={() => onOriginal(branch.root_session_id)} disabled={busy}><ArrowLeft size={14} />回原会话</button>
      {branch.source_id !== branch.root_session_id && <button type="button" onClick={() => onOpen(branch.source_id)} disabled={busy}>上一个分支</button>}
      <button type="button" onClick={() => void changeArchive()} disabled={busy || saving}><Archive size={14} />{branch.archived ? "恢复" : "归档"}</button>
      <span className="tutor-fork-muted">仅使用此分支正文；不会写入任务资料。</span>
    </>}
    <button type="button" onClick={() => setOpen(true)} disabled={busy}><History size={14} />分支记录</button>
    {error && <p role="alert">{error}</p>}
    {open && <WorkDialog title="分支记录" close={() => setOpen(false)}>
      <div className="tutor-fork-dialog">
        <p>归档仅暂停继续发送，仍可查看，不会删除记录。</p>
        {listing.length === 0 ? <p>当前目标没有分支。</p> : <ol className="tutor-branch-list">
          {listing.map((row) => <li key={row.branch_id}><button type="button" onClick={() => { setOpen(false); onOpen(row.branch_id); }}
            aria-current={row.branch_id === branch?.branch_id ? "page" : undefined} disabled={row.branch_id === branch?.branch_id}>
            <GitBranch size={15}/><span>{shortLabels[row.mode]} · {row.seed_turns} 轮起始上下文{row.archived ? " · 已归档" : ""}</span>
            <time>{row.created_at.slice(0, 16).replace("T", " ")}</time>
          </button></li>)}
        </ol>}
      </div>
    </WorkDialog>}
  </div>;
}
