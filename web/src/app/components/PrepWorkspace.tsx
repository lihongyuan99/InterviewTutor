import { lazy, Suspense, useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";
import { FilePlus2, FolderOpen, Plus, Trash2 } from "lucide-react";
import {
  deleteMaterial, deletePack, downloadPack, generatePack, getMaterial, getPack,
  listMaterials, listPacks, maxUploadBytes, pasteJd, prepKeys, previewPack, revisePack, uploadMaterial,
  type Material, type MaterialKind, type PrepPack, type PrepPreview, type Section, type Selection,
} from "../../lib/prep-api";
import { diagramKeys, listDiagrams } from "../../lib/diagram-api";
import { portfolioCapabilities, portfolioKeys } from "../../lib/portfolio-api";
import { jdKeys, listJDRuns } from "../../lib/jd-prep-api";
import { WorkDialog } from "./WorkDialog";
import "./PrepWorkspace.css";

const DiagramTab = lazy(async () => ({ default: (await import("./DiagramWorkspace")).DiagramWorkspace }));
const PortfolioTab = lazy(async () => ({ default: (await import("./PortfolioWorkspace")).PortfolioWorkspace }));
const JDTab = lazy(async () => ({ default: (await import("./JDPreparation")).JDPreparation }));

const labels: Record<MaterialKind, string> = { resume: "简历", jd: "岗位 JD", reference: "参考资料" };

function usePrepDialog() {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement | null>(null);
  return {
    open,
    show: (from: HTMLButtonElement) => { trigger.current = from; setOpen(true); },
    close: () => {
      setOpen(false);
      requestAnimationFrame(() => {
        if (trigger.current?.isConnected) trigger.current.focus();
      });
    },
  };
}

export function TutorPrepButton({ goalId, disabled }: { goalId: string; disabled?: boolean }) {
  const dialog = usePrepDialog();
  return <>
    <button type="button" className="prep-composer-button" aria-label="添加或引用材料" title="添加或引用材料"
      disabled={disabled} onClick={(event) => dialog.show(event.currentTarget)}>
      <Plus size={18} aria-hidden="true" />
    </button>
    {dialog.open && <PrepDialog goalId={goalId} close={dialog.close} />}
  </>;
}

function PrepDialog({ goalId, close }: { goalId: string; close: () => void }) {
  const [section, setSection] = useState<"documents" | "diagrams" | "portfolio" | "jd">("documents");
  const [jdSelection, setJDSelection] = useState<Selection>();
  const { data: jdRuns } = useQuery({
    queryKey: jdKeys.runs(goalId), queryFn: () => listJDRuns(goalId), retry: false, staleTime: 10_000,
  });
  const jdReady = Array.isArray(jdRuns);
  // The current frontend can be loaded before the matching backend restart.
  // Older servers may return either a 404 or SPA HTML for this new route.
  const supportsDiagrams = useQuery({
    queryKey: diagramKeys.images(goalId), queryFn: () => listDiagrams(goalId), retry: false,
    staleTime: 10_000,
  });
  const diagramReady = Array.isArray(supportsDiagrams.data);
  const supportsPortfolio = useQuery({
    queryKey: portfolioKeys.capabilities(goalId), queryFn: () => portfolioCapabilities(goalId),
    enabled: diagramReady, retry: false, staleTime: 10_000,
  });
  const portfolioReady = supportsPortfolio.data?.sheet === true;
  return <WorkDialog title="目标材料与备战包" close={close} wide>
    {(diagramReady || jdReady) && <nav className="prep-mode-tabs" aria-label="材料类型">
      <button type="button" aria-pressed={section === "documents"} onClick={() => setSection("documents")}>文档与备战包</button>
      {jdReady && <button type="button" aria-pressed={section === "jd"} onClick={() => setSection("jd")}>按 JD 备战</button>}
      {diagramReady && <button type="button" aria-pressed={section === "diagrams"} onClick={() => setSection("diagrams")}>架构图题卡</button>}
      {portfolioReady && <button type="button" aria-pressed={section === "portfolio"} onClick={() => setSection("portfolio")}>作品展示</button>}
    </nav>}
    {section === "jd" && jdReady
      ? <Suspense fallback={<p role="status">加载 JD 备战…</p>}><JDTab key={goalId} goalId={goalId}
        initialSelection={jdSelection} onDocuments={() => setSection("documents")} onPractice={close} /></Suspense>
      : section === "portfolio" && diagramReady && portfolioReady
      ? <Suspense fallback={<p role="status">加载作品展示…</p>}><PortfolioTab key={goalId} goalId={goalId}
        onOpenDiagrams={() => setSection("diagrams")} /></Suspense>
      : section === "diagrams" && diagramReady
        ? <Suspense fallback={<p role="status">加载架构图工作台…</p>}><DiagramTab key={goalId} goalId={goalId} onPractice={close} /></Suspense>
        : <PrepWorkspace key={goalId} goalId={goalId} onPractice={close} onJD={jdReady ? (choice) => {
          setJDSelection(choice); setSection("jd");
        } : undefined} />}
  </WorkDialog>;
}

export function PrepSidebar({ goalId }: { goalId: string }) {
  const dialog = usePrepDialog();
  const { data = [], isLoading, isError } = useQuery({
    queryKey: prepKeys.materials(goalId),
    queryFn: () => listMaterials(goalId),
    retry: false,
  });
  return <section className="prep-sidebar">
    <button type="button" onClick={(event) => dialog.show(event.currentTarget)}><FolderOpen size={15} /> 管理材料与备战包</button>
    {isLoading && <p role="status">加载材料中…</p>}
    {isError && <p role="alert">材料暂不可读</p>}
    {!isLoading && !isError && !data.length && <p>还没有材料。上传简历，粘贴岗位 JD 后可生成备战包。</p>}
    {data.length > 0 && <ul>{data.map((item) => <li key={item.id}>
      <button type="button" onClick={(event) => dialog.show(event.currentTarget)} title={item.name}>
        <span>{item.name}</span><small>{labels[item.kind]} · 已提取</small>
      </button>
    </li>)}</ul>}
    {dialog.open && <PrepDialog goalId={goalId} close={dialog.close} />}
  </section>;
}

function TextExcerpt({ excerpt }: { excerpt: Section }) {
  return <blockquote>
    <span>{excerpt.location}</span>
    <p>{excerpt.text}</p>
  </blockquote>;
}

export function PrepWorkspace({ goalId, onPractice, onJD }: {
  goalId: string; onPractice?: () => void; onJD?: (selection: Selection) => void;
}) {
  const query = useQueryClient();
  const [kind, setKind] = useState<MaterialKind>("resume");
  const [jd, setJd] = useState("");
  const [selection, setSelection] = useState<Selection>({ resume_id: "", jd_id: "" });
  const [preview, setPreview] = useState<PrepPreview | null>(null);
  const [agree, setAgree] = useState(false);
  const [document, setDocument] = useState<(Material & { sections: Section[] }) | null>(null);
  const [current, setCurrent] = useState<PrepPack | null>(null);
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const materials = useQuery({ queryKey: prepKeys.materials(goalId), queryFn: () => listMaterials(goalId), retry: false });
  const versions = useQuery({ queryKey: prepKeys.packs(goalId), queryFn: () => listPacks(goalId), retry: false });
  const docs = materials.data ?? [];
  const isReady = !!selection.resume_id && !!selection.jd_id && !busy;
  const refreshMaterials = () => query.invalidateQueries({ queryKey: prepKeys.materials(goalId) });
  const refreshPacks = () => query.invalidateQueries({ queryKey: prepKeys.packs(goalId) });
  const clearApproval = () => { setAgree(false); setPreview(null); };

  const run = async (label: string, job: () => Promise<void>) => {
    if (busy) return;
    setError("");
    setBusy(label);
    try {
      await job();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "操作未完成，请重试");
    } finally {
      setBusy("");
    }
  };

  function reference(item: Material) {
    if (item.kind === "resume" || item.kind === "jd") {
      const key = item.kind === "resume" ? "resume_id" : "jd_id";
      setSelection((old) => ({ ...old, [key]: item.id }));
      clearApproval();
    }
  }

  function showVersion(item: PrepPack) {
    setCurrent(item);
    setNotes(item.payload.notes ?? "");
  }

  const submitJd = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (jd.trim()) void run("正在保存岗位 JD…", async () => {
      reference(await pasteJd(goalId, jd));
      setJd("");
      await refreshMaterials();
    });
  };

  const generate = (mode: PrepPack["mode"]) => {
    if (!isReady || (mode === "workbuddy" && (!preview || !agree))) return;
    void run("正在生成备战包…", async () => {
      showVersion(await generatePack(goalId, selection, mode, preview?.approval));
      clearApproval();
      await refreshPacks();
    });
  };

  return <div className="prep-workspace">
    <p className="prep-summary">材料仅属于当前面试目标。上传后只保留本机提取的文本，不保存或改动原文件；普通导师聊天不会收到这些材料。</p>
    {onJD && <button className="prep-secondary" type="button" disabled={!!busy} onClick={() => onJD(selection)}>
      用所选材料开始「按 JD 备战」
    </button>}
    {error && <div className="prep-error" role="alert">{error}</div>}
    {busy && <p role="status" className="prep-status">{busy}</p>}
    <div className="prep-columns">
      <section aria-label="上传材料">
        <h3>添加材料</h3>
        <label>材料类型
          <select value={kind} onChange={(e) => setKind(e.target.value as MaterialKind)} disabled={!!busy}>
            <option value="resume">简历</option><option value="jd">岗位 JD</option><option value="reference">参考资料</option>
          </select>
        </label>
        <label className="prep-upload"><FilePlus2 size={16} aria-hidden="true" /> 上传文件
          <input type="file" accept=".pdf,.docx,.md,.markdown,.txt" disabled={!!busy}
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (!file) return;
              if (file.size > maxUploadBytes) { setError("单文件不能超过 4 MiB。"); return; }
              void run("正在本机提取文本…", async () => {
                reference(await uploadMaterial(goalId, kind, file));
                await refreshMaterials();
              });
            }} />
        </label>
        <small>PDF / DOCX / Markdown / TXT，单文件不超过 4 MiB</small>
        <form onSubmit={submitJd}>
          <label htmlFor="prep-jd">粘贴岗位 JD</label>
          <textarea id="prep-jd" rows={4} value={jd} maxLength={12000} disabled={!!busy}
            onChange={(event) => setJd(event.target.value)} placeholder="任职要求、岗位职责或招聘原文…" />
          <button className="prep-secondary" disabled={!jd.trim() || !!busy}>保存岗位 JD</button>
        </form>
      </section>
      <section aria-label="当前目标的材料">
        <h3>当前目标的材料</h3>
        {materials.isLoading && <p role="status">加载材料中…</p>}
        {materials.isError && <p role="alert">材料列表读取失败。<button type="button" onClick={() => void materials.refetch()}>重试</button></p>}
        {!materials.isLoading && !materials.isError && !docs.length && <p>添加简历和 JD 后可在这里引用。</p>}
        <ul className="prep-list">{docs.map((item) => <li key={item.id}>
          <div><strong title={item.name}>{item.name}</strong><small>{labels[item.kind]} · 已提取</small></div>
          <div className="prep-actions">
            <button type="button" disabled={!!busy} onClick={() => void run("读取提取文本…",
              async () => setDocument(await getMaterial(goalId, item.id)))}>预览</button>
            {item.kind !== "reference" && <button type="button" disabled={!!busy} onClick={() => reference(item)}
              aria-pressed={Object.values(selection).includes(item.id)}>@ 引用</button>}
            <button type="button" className="prep-delete" disabled={!!busy} aria-label={`删除 ${item.name}`} onClick={() => {
              if (!window.confirm(`删除“${item.name}”？引用它的备战包版本也会删除，原文件不受影响。`)) return;
              void run("正在删除材料…", async () => {
                await deleteMaterial(goalId, item.id);
                if (document?.id === item.id) setDocument(null);
                if ([current?.resume_id, current?.jd_id].includes(item.id)) setCurrent(null);
                setSelection((old) => ({ resume_id: old.resume_id === item.id ? "" : old.resume_id,
                  jd_id: old.jd_id === item.id ? "" : old.jd_id }));
                clearApproval();
                await Promise.all([refreshMaterials(), refreshPacks()]);
              });
            }}><Trash2 size={14} /></button>
          </div>
        </li>)}</ul>
      </section>
    </div>
    {document && <section className="prep-card" aria-label="材料提取预览">
      <header><h3>{document.name}</h3><button type="button" onClick={() => setDocument(null)}>关闭预览</button></header>
      <div className="prep-scroll">{document.sections.map((section, i) => <TextExcerpt key={i} excerpt={section} />)}</div>
    </section>}
    <section className="prep-card" aria-label="生成备战包">
      <h3>生成备战包</h3>
      <div className="prep-selectors">
        <label>引用简历
          <select aria-label="引用简历" value={selection.resume_id} disabled={!!busy} onChange={(e) => {
            setSelection({ ...selection, resume_id: e.target.value }); clearApproval();
          }}>
            <option value="">选择简历</option>
            {docs.filter((item) => item.kind === "resume").map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>
        <label>引用岗位 JD
          <select aria-label="引用岗位 JD" value={selection.jd_id} disabled={!!busy} onChange={(e) => {
            setSelection({ ...selection, jd_id: e.target.value }); clearApproval();
          }}>
            <option value="">选择岗位 JD</option>
            {docs.filter((item) => item.kind === "jd").map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>
      </div>
      <div className="prep-actions">
        <button type="button" className="prep-primary" disabled={!isReady} onClick={() => generate("local")}>本地生成备战包</button>
        <button type="button" className="prep-secondary" disabled={!isReady} onClick={() => void run(
          "准备可发送摘录…", async () => { setAgree(false); setPreview(await previewPack(goalId, selection)); },
        )}>预览 WorkBuddy 增强</button>
      </div>
      {preview && <div className="prep-disclosure">
        <h4>只发送下面这段内容</h4>
        <p>接收方：{preview.destination}。资料摘录会离开本机，不发送原文件。已尝试隐藏常见联系方式，请检查是否仍有姓名、公司或其他隐私；不想发送可选择本地生成。</p>
        <pre aria-label="将发给 WorkBuddy 的原文">{preview.gateway_text}</pre>
        <details><summary>查看同发的系统说明</summary><p>{preview.system_prompt}</p></details>
        <label className="prep-consent"><input type="checkbox" checked={agree} disabled={!!busy}
          onChange={(e) => setAgree(e.target.checked)} /> 我同意发送以上摘录，请生成增强建议</label>
        <button type="button" className="prep-primary" disabled={!isReady || !agree}
          onClick={() => generate("workbuddy")}>确认发送并生成</button>
      </div>}
    </section>
    <section className="prep-card" aria-label="备战包版本">
      <h3>备战包版本</h3>
      {versions.isError && <p role="alert">版本历史暂不可读。<button type="button" onClick={() => void versions.refetch()}>重试</button></p>}
      {!versions.isLoading && !versions.isError && !versions.data?.length && <p>还没有版本。</p>}
      <ul className="prep-list">{versions.data?.map((item) => <li key={item.id}>
        <div><strong>第 {item.version} 版</strong><small>{item.mode === "local" ? "本地规则整理" : "WorkBuddy 增强"} · {new Date(item.created_at).toLocaleString()}</small></div>
        <div className="prep-actions">
          <button type="button" disabled={!!busy} onClick={() => void run("正在读取版本…", async () => showVersion(await getPack(goalId, item.id)))}>查看</button>
          <button type="button" disabled={!!busy} onClick={() => void run("准备 Markdown…", async () => downloadPack(goalId, item))}>下载 Markdown</button>
          <button type="button" className="prep-delete" disabled={!!busy} aria-label={`删除第 ${item.version} 版`} onClick={() => {
            if (!window.confirm(`删除第 ${item.version} 版？材料和其他版本不受影响。`)) return;
            void run("正在删除版本…", async () => {
              await deletePack(goalId, item.id);
              if (current?.id === item.id) setCurrent(null);
              await refreshPacks();
            });
          }}><Trash2 size={14} /></button>
        </div>
      </li>)}</ul>
    </section>
    {current && <article className="prep-card prep-artifact">
      <header>
        <h3>面试备战包 · 第 {current.version} 版</h3>
        <button type="button" onClick={() => setCurrent(null)}>关闭版本</button>
      </header>
      <p>简历：{current.payload.sources.resume} · 岗位：{current.payload.sources.jd}</p>
      <h4>岗位要求与简历证据</h4>
      {current.payload.evidence.map((row) => <div className="prep-evidence" key={row.id}>
        <strong>{row.id} · 岗位要求</strong><TextExcerpt excerpt={row.requirement} />
        {row.evidence ? <><strong>{row.evidence.id} · 简历摘录</strong><TextExcerpt excerpt={row.evidence} />
          <small>有相关证据，仍需核对年限、个人贡献及结果</small></> : <p>待补证据：当前简历未找到直接证据，不等于没有该能力。</p>}
        {!!row.missing_keywords?.length && <p>未识别到直接证据的关键词：{row.missing_keywords.join("、")}</p>}
      </div>)}
      <h4>三道练习题</h4>
      <ol>{current.payload.questions.map((question) => <li key={question.question_id}>
        <Link to={question.href} onClick={onPractice}>{question.question}</Link>
        {question.kind === "general" && <small>（通用补充题）</small>}
      </li>)}</ol>
      <h4>建议计划</h4>
      <ul>{current.payload.actions.map((action, i) => <li key={i}>{action.text} <small>〔{action.refs.join("、")}〕</small></li>)}</ul>
      <small>只保存到这个备战包，不会修改正式学习计划。</small>
      <label>我的计划调整
        <textarea rows={3} value={notes} maxLength={1600} onChange={(event) => setNotes(event.target.value)} />
      </label>
      <button type="button" className="prep-primary" disabled={!!busy || notes.trim() === (current.payload.notes ?? "")}
        onClick={() => void run("正在保存新版本…", async () => { showVersion(await revisePack(goalId, current.id, notes)); await refreshPacks(); })}>
        保存为新版本
      </button>
    </article>}
  </div>;
}
