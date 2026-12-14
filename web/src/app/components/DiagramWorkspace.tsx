import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FileImage, Trash2 } from "lucide-react";
import { Link } from "react-router";
import {
  analyzeDiagram, createDiagramCard, deleteDiagram, deleteDiagramCard, diagramKeys,
  downloadDiagramCard, getDiagram, getDiagramCard, getDiagramImage, listDiagramCards,
  listDiagrams, maxDiagramBytes, uploadDiagram, type DiagramCard, type DiagramObservations,
  type DiagramPreview,
} from "../../lib/diagram-api";
import "./PrepWorkspace.css";
import "./DiagramWorkspace.css";

const emptyDraft = () => [{ label: "", evidence: "" }];

export function DiagramWorkspace({ goalId, onPractice }: { goalId: string; onPractice?: () => void }) {
  const api = useQueryClient();
  const drawings = useQuery({ queryKey: diagramKeys.images(goalId), queryFn: () => listDiagrams(goalId), retry: false });
  const cards = useQuery({ queryKey: diagramKeys.cards(goalId), queryFn: () => listDiagramCards(goalId), retry: false });
  const [active, setActive] = useState<DiagramPreview | null>(null);
  const [loaded, setLoaded] = useState<{ id: string; url: string } | null>(null);
  const [previewFailed, setPreviewFailed] = useState(false);
  const [consent, setConsent] = useState(false);
  const [modules, setModules] = useState<DiagramObservations["modules"]>(emptyDraft);
  const [uncertainties, setUncertainties] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [artifact, setArtifact] = useState<DiagramCard | null>(null);
  const [drafts, setDrafts] = useState<Record<number, string>>({});

  const id = active?.id;
  const preview = loaded?.id === id ? loaded?.url ?? "" : "";
  useEffect(() => {
    setLoaded(null);
    setPreviewFailed(false);
    if (!id) return;
    const controller = new AbortController();
    let url = "";
    void getDiagramImage(goalId, id, controller.signal).then((blob) => {
      if (controller.signal.aborted) return;
      url = URL.createObjectURL(blob);
      setLoaded({ id, url });
    }).catch(() => { if (!controller.signal.aborted) setPreviewFailed(true); });
    return () => { controller.abort(); if (url) URL.revokeObjectURL(url); };
  }, [goalId, id]);

  async function run(label: string, action: () => Promise<void>) {
    if (busy) return;
    setError("");
    setBusy(label);
    try { await action(); }
    catch (caught) { setError(caught instanceof Error ? caught.message : "操作未完成，请重试"); }
    finally { setBusy(""); }
  }

  const refreshDrawings = () => api.invalidateQueries({ queryKey: diagramKeys.images(goalId) });
  const refreshCards = () => api.invalidateQueries({ queryKey: diagramKeys.cards(goalId) });

  function loadObservations(result?: DiagramObservations | null) {
    setReviewed(false);
    setModules(result?.modules.length ? result.modules : emptyDraft());
    setUncertainties(result?.uncertainties.join("\n") ?? "");
  }

  async function selectImage(key: string) {
    const details = await getDiagram(goalId, key);
    setActive(details);
    setConsent(false);
    loadObservations(details.observations);
  }

  function showCard(card: DiagramCard) {
    setArtifact(card);
    setDrafts({});
  }

  function updateModule(index: number, field: "label" | "evidence", value: string) {
    setReviewed(false);
    setModules((old) => old.map((item, i) => i === index ? { ...item, [field]: value } : item));
  }

  const fullModules = modules.filter(({ label, evidence }) => label.trim() || evidence.trim());
  const ready = fullModules.length > 0 && fullModules.every(({ label, evidence }) => label.trim() && evidence.trim());
  const openUncertainties = uncertainties.split("\n").map((item) => item.trim()).filter(Boolean);
  const properNotes = openUncertainties.length <= 8 && openUncertainties.every((item) => item.length <= 180);

  return <div className="prep-workspace">
    <p className="prep-summary">用架构图生成三道面试题。上传只进入本目标的本机材料库，不会发给普通导师聊天，也不会自动识图。</p>
    {error && <div className="prep-error" role="alert">{error}</div>}
    {busy && <p role="status">{busy}</p>}
    <div className="prep-columns">
      <section aria-label="图像材料">
        <h3>架构图</h3>
        <label className="prep-upload"><FileImage size={17} /> 上传架构图
          <input type="file" aria-label="上传架构图" accept=".png,.jpeg,.jpg,.webp,image/png,image/jpeg,image/webp" disabled={!!busy}
            onChange={(event) => {
              const file = event.target.files?.[0]; event.target.value = "";
              if (!file) return;
              if (file.size > maxDiagramBytes) { setError("图片不能超过 4 MiB。"); return; }
              void run("本机安全解码中…", async () => {
                const drawing = await uploadDiagram(goalId, file);
                await selectImage(drawing.id);
                await refreshDrawings();
              });
            }} />
        </label>
        <p><small>PNG / JPEG / WebP，静态图片，单张不超过 4 MiB；不接受 SVG。</small></p>
      </section>
      <section aria-label="当前目标的架构图">
        <h3>当前目标的架构图</h3>
        {drawings.isLoading && <p role="status">加载架构图中…</p>}
        {drawings.isError && <p role="alert">架构图暂不可读。<button type="button" onClick={() => void drawings.refetch()}>重试</button></p>}
        {!drawings.isLoading && !drawings.isError && !drawings.data?.length && <p>尚未添加架构图。</p>}
        <ul className="prep-list">{drawings.data?.map((item) => <li key={item.id}>
          <div><strong title={item.name}>{item.name}</strong><small>{item.width}×{item.height} · {item.observed ? "有待核对观察" : "未识图"}</small></div>
          <div className="prep-actions">
            <button type="button" disabled={!!busy} onClick={() => void run("正在载入图片…", () => selectImage(item.id))}>打开图</button>
            <button type="button" className="prep-delete" disabled={!!busy} aria-label={`删除 ${item.name}`} onClick={() => {
              if (!window.confirm(`删除“${item.name}”？本机清洗图和对应题卡会移除，原文件不受影响。`)) return;
              void run("正在删除图片…", async () => {
                await deleteDiagram(goalId, item.id);
                if (active?.id === item.id) { setActive(null); setConsent(false); }
                if (artifact?.diagram_id === item.id) setArtifact(null);
                await Promise.all([refreshDrawings(), refreshCards()]);
              });
            }}><Trash2 size={14} /></button>
          </div>
        </li>)}</ul>
      </section>
    </div>
    {active && <section aria-label="核对图片与授权" className="prep-card">
      <header><h3>{active.name}</h3><button type="button" onClick={() => { setActive(null); setConsent(false); }}>关闭图片</button></header>
      {previewFailed && <p role="alert">图片无法预览。请重新打开，或手动填写图中观察。</p>}
      {!previewFailed && !preview && <p role="status">正在加载本机预览…</p>}
      {preview && <img className="prep-diagram-preview" src={preview} alt="本机清洗后的架构图，将按原样作为唯一图片发送" />}
      <p className="prep-summary">{active.width}×{active.height} · {Math.max(1, Math.round(active.byte_count / 1024))} KB · 已去除原图元数据</p>
      <details className="prep-disclosure">
        <summary>可选：用 WorkBuddy 提取观察</summary>
        <p>点击确认后，只有上面这张清洗后的图片和下方识图说明会经{active.destination}。原文件、其他材料和普通聊天不会发送。图内文字仍会传出，请先检查敏感信息。</p>
        <details><summary>查看同发的识图说明</summary><p>{active.instructions}</p></details>
        <label className="prep-consent"><input type="checkbox" checked={consent} disabled={!preview || !!busy}
          onChange={(event) => setConsent(event.target.checked)} /> 我已核对上面这张图，同意发送以提取观察</label>
        <button type="button" className="prep-primary" disabled={!preview || !consent || !!busy} onClick={() => void run(
          "正在通过 WorkBuddy 提取可见组件…", async () => {
            const current = active.id;
            setConsent(false);
            loadObservations(await analyzeDiagram(goalId, current, active.approval));
            await refreshDrawings();
          },
        )}>确认发送图片并识图</button>
      </details>
      <p><small>也可直接填写下方观察，不发送图片。</small></p>
    </section>}
    {active && <section aria-label="校对图中观察" className="prep-card">
      <h3>校对图中观察</h3>
      <p>模型读图可能有误。保留能从图中辨认的标签和所在位置或连线，其他内容写在下面的不确定项里。</p>
      <div className="prep-diagram-edit">
        {modules.map((module, i) => <div className="prep-diagram-row" key={i}>
          <label>组件 {i + 1}
            <input value={module.label} maxLength={100} disabled={!!busy} onChange={(e) => updateModule(i, "label", e.target.value)} />
          </label>
          <label>可见依据 {i + 1}
            <input value={module.evidence} maxLength={180} disabled={!!busy} onChange={(e) => updateModule(i, "evidence", e.target.value)} />
          </label>
          <button type="button" aria-label={`移除组件 ${i + 1}`} disabled={!!busy} className="prep-delete"
            onClick={() => { setReviewed(false); setModules((all) => all.filter((_, index) => i !== index)); }}><Trash2 size={14} /></button>
        </div>)}
      </div>
      <button type="button" className="prep-secondary" disabled={!!busy || modules.length >= 10} onClick={() => {
        setReviewed(false); setModules((all) => [...all, ...emptyDraft()]);
      }}>添加一条组件观察</button>
      <label>尚未确认的点（每行一项，最多八项）
        <textarea rows={3} value={uncertainties} maxLength={1450} onChange={(event) => {
          setReviewed(false); setUncertainties(event.target.value);
        }} disabled={!!busy} />
      </label>
      {!properNotes && <p role="alert">最多八项，每项不超过 180 字。</p>}
      <label className="prep-consent"><input type="checkbox" checked={reviewed} disabled={!ready || !properNotes || !!busy}
        onChange={(e) => setReviewed(e.target.checked)} /> 我已核对图中事实与不确定项</label>
      <button type="button" className="prep-primary" disabled={!reviewed || !ready || !properNotes || !!busy} onClick={() => void run(
        "正在本机生成三道题…", async () => {
          showCard(await createDiagramCard(goalId, active.id, { modules: fullModules, uncertainties: openUncertainties }));
          await refreshCards();
        },
      )}>生成架构图三题</button>
    </section>}
    <section className="prep-card" aria-label="已保存的架构题卡">
      <h3>架构题卡</h3>
      {cards.isError && <p role="alert">题卡列表暂不可读。<button type="button" onClick={() => void cards.refetch()}>重试</button></p>}
      {!cards.isLoading && !cards.isError && !cards.data?.length && <p>还没有题卡。</p>}
      <ul className="prep-list">{cards.data?.map((item) => <li key={item.id}>
        <div><strong>{item.name}</strong><small>{new Date(item.created_at).toLocaleString()}</small></div>
        <div className="prep-actions">
          <button type="button" disabled={!!busy} onClick={() => void run("正在读取题卡…", async () => showCard(await getDiagramCard(goalId, item.id)))}>查看题卡</button>
          <button type="button" disabled={!!busy} onClick={() => void run("准备 Markdown…", async () => downloadDiagramCard(goalId, item.id))}>下载 Markdown</button>
          <button type="button" className="prep-delete" disabled={!!busy} aria-label={`删除题卡 ${item.name}`} onClick={() => {
            if (!window.confirm("删除这张题卡？不影响图片和其他题卡。")) return;
            void run("正在删除题卡…", async () => {
              await deleteDiagramCard(goalId, item.id);
              if (artifact?.id === item.id) setArtifact(null);
              await refreshCards();
            });
          }}><Trash2 size={14} /></button>
        </div>
      </li>)}</ul>
    </section>
    {artifact && <article className="prep-card prep-artifact" aria-label="架构图题卡预览">
      <header><h3>架构图题卡 · {artifact.payload.image_name}</h3><button type="button" onClick={() => setArtifact(null)}>关闭题卡</button></header>
      <p>这三题依据你确认的图中观察，适合在这里练习。未自动评分，不写入正式训练记录。</p>
      {artifact.payload.questions.map((question, i) => <details className="prep-diagram-practice" key={i}>
        <summary><strong>{i + 1}.</strong> {question.text}</summary>
        {question.source.map((key) => {
          const item = artifact.payload.observations.modules[key];
          return item ? <blockquote key={key}>{item.label}：{item.evidence}</blockquote> : null;
        })}
        <p><small>{question.focus}</small></p>
        <label>练习草稿（仅本页，离开后不保存）
          <textarea value={drafts[i] ?? ""} rows={3} maxLength={2500}
            onChange={(e) => setDrafts((old) => ({ ...old, [i]: e.target.value }))} />
        </label>
      </details>)}
      {artifact.payload.observations.uncertainties.length > 0 && <><h4>尚未确认</h4>
        <ul>{artifact.payload.observations.uncertainties.map((item, i) => <li key={i}>{item}</li>)}</ul>
      </>}
      {artifact.payload.related.length > 0 && <><h4>题库补充题</h4><p><small>以下链接跳往题库原题，不是上面三道原创题。</small></p>
        <ul>{artifact.payload.related.map((item) => <li key={item.question_id}><Link to={item.href} onClick={onPractice}>{item.question}</Link></li>)}</ul>
      </>}
    </article>}
  </div>;
}
