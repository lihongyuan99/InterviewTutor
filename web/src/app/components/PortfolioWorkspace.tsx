import { useEffect, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileCheck2, PanelsTopLeft, Printer } from "lucide-react";
import { diagramKeys, getDiagramCard, listDiagramCards } from "../../lib/diagram-api";
import {
  confirmPortfolioSheet, getPortfolioFile, getPortfolioSheet, listSheets, portfolioKeys, previewPortfolioBrief,
  removePortfolioSheet, type BriefPreview, type SheetSelection, type SheetVersion,
} from "../../lib/portfolio-api";
import "./PortfolioWorkspace.css";

type Selected = { cardId: string; modules: number[]; uncertainties: number[] };
const emptySelection: Selected = { cardId: "", modules: [], uncertainties: [] };

function toggle(values: number[], index: number) {
  return values.includes(index) ? values.filter((value) => value !== index) : [...values, index];
}

export function PortfolioWorkspace({ goalId, onOpenDiagrams }: { goalId: string; onOpenDiagrams: () => void }) {
  const queries = useQueryClient();
  const [title, setTitle] = useState("架构一页纸");
  const [selected, setSelected] = useState<Selected>(emptySelection);
  const [preview, setPreview] = useState<BriefPreview | null>(null);
  const [accepted, setAccepted] = useState(false);
  const [current, setCurrent] = useState<SheetVersion | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [fileError, setFileError] = useState(false);
  const [fileRetry, setFileRetry] = useState(0);
  const [files, setFiles] = useState<{ id: string; svg: string; print: string } | null>(null);
  const cards = useQuery({ queryKey: diagramKeys.cards(goalId), queryFn: () => listDiagramCards(goalId), retry: false });
  const card = useQuery({
    queryKey: ["portfolio", goalId, "diagram-card", selected.cardId],
    queryFn: () => getDiagramCard(goalId, selected.cardId),
    enabled: Boolean(selected.cardId),
    retry: false,
  });
  const versions = useQuery({ queryKey: portfolioKeys.sheets(goalId), queryFn: () => listSheets(goalId), retry: false });
  const observations = card.data?.id === selected.cardId ? card.data.payload.observations : undefined;
  const selectedItem = current?.id;
  const assets = files?.id === selectedItem ? files : null;
  const selection: SheetSelection = {
    card_id: selected.cardId, title: title.trim(), modules: selected.modules, uncertainties: selected.uncertainties,
  };
  const canPreview = Boolean(observations && title.trim().length >= 2 && selected.modules.length);

  useEffect(() => {
    setFiles(null);
    setFileError(false);
    if (!selectedItem) return;
    const controller = new AbortController();
    const urls: string[] = [];
    void Promise.all([
      getPortfolioFile(goalId, selectedItem, "svg", controller.signal),
      getPortfolioFile(goalId, selectedItem, "print", controller.signal),
    ]).then(([svg, print]) => {
      if (controller.signal.aborted) return;
      urls.push(URL.createObjectURL(svg), URL.createObjectURL(print));
      setFiles({ id: selectedItem, svg: urls[0], print: urls[1] });
    }).catch(() => { if (!controller.signal.aborted) setFileError(true); });
    return () => {
      controller.abort();
      urls.forEach((url) => URL.revokeObjectURL(url));
    };
  }, [goalId, selectedItem, fileRetry]);

  function resetApproval() { setPreview(null); setAccepted(false); }
  function clearDraft() { setTitle("架构一页纸"); setSelected(emptySelection); resetApproval(); }

  async function run(label: string, action: () => Promise<void>) {
    if (busy) return;
    setBusy(label);
    setError("");
    try { await action(); }
    catch (caught) { setError(caught instanceof Error ? caught.message : "操作未完成，请重试"); }
    finally { setBusy(""); }
  }

  function previewBrief(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canPreview || busy) return;
    resetApproval();
    void run("正在排版简报…", async () => setPreview(await previewPortfolioBrief(goalId, selection)));
  }

  return <div className="prep-workspace portfolio-workspace">
    <p className="prep-summary">从已确认题卡选取可以展示的内容。先核对简报，再生成独立的本机版本，最后预览或导出。不调用模型，也不自动发布。</p>
    {error && <p className="prep-error" role="alert">{error}</p>}
    {busy && <p className="prep-status" role="status">{busy}</p>}
    <div className="prep-columns portfolio-columns">
      <section aria-label="确认架构展示简报">
        <div className="portfolio-step"><span>01 / 简报</span><FileCheck2 size={18} aria-hidden="true" /></div>
        <h3>确认要展示的事实</h3>
        {cards.isLoading && <p role="status">读取已确认题卡中…</p>}
        {cards.isError && <p role="alert">题卡暂不可读。<button type="button" onClick={() => void cards.refetch()}>重试</button></p>}
        {!cards.isLoading && !cards.isError && !cards.data?.length && <div className="portfolio-empty">
          <p>先在架构图题卡里核对组件和依据，保存题卡后再生成一页展示稿。</p>
          <button className="prep-secondary" type="button" onClick={onOpenDiagrams}>打开架构图题卡</button>
        </div>}
        {!!cards.data?.length && <form onSubmit={previewBrief}>
          <label>选择已确认的题卡
            <select value={selected.cardId} disabled={!!busy} onChange={(event) => {
              setSelected({ cardId: event.target.value, modules: [], uncertainties: [] }); resetApproval();
            }}>
              <option value="">请选择，不会默认引用</option>
              {cards.data.map((item) => <option key={item.id} value={item.id}>
                {item.name} · {new Date(item.created_at).toLocaleString()}
              </option>)}
            </select>
          </label>
          {card.isError && <p role="alert">题卡无法读取，可换一张或 <button type="button" onClick={() => void card.refetch()}>重试</button>。</p>}
          {observations && <>
            <label>展示标题
              <input value={title} maxLength={52} disabled={!!busy} onChange={(event) => {
                setTitle(event.target.value); resetApproval();
              }} />
            </label>
            <fieldset className="portfolio-facts" disabled={!!busy}>
              <legend>勾选要展示的事实（最多 6 项）</legend>
              {observations.modules.map((item, index) => <label key={index}>
                <input type="checkbox" checked={selected.modules.includes(index)}
                  disabled={selected.modules.length >= 6 && !selected.modules.includes(index)}
                  onChange={() => { setSelected((current) => ({ ...current, modules: toggle(current.modules, index) })); resetApproval(); }}
                />
                <span><strong>{item.label}</strong><small>{item.evidence}</small></span>
              </label>)}
            </fieldset>
            {observations.uncertainties.length > 0 && <fieldset className="portfolio-facts" disabled={!!busy}>
              <legend>注明哪些仍待核对（最多 3 项）</legend>
              {observations.uncertainties.map((item, index) => <label key={index}>
                <input type="checkbox" checked={selected.uncertainties.includes(index)}
                  disabled={selected.uncertainties.length >= 3 && !selected.uncertainties.includes(index)}
                  onChange={() => {
                    setSelected((current) => ({ ...current, uncertainties: toggle(current.uncertainties, index) })); resetApproval();
                  }}
                />
                <span>{item}</span>
              </label>)}
            </fieldset>}
            <button className="prep-secondary" type="submit" disabled={!canPreview || !!busy}>预览展示简报</button>
            <p className="portfolio-meta">这里可以调整取舍和标题。若需改事实，请先回架构题卡修订观察并另存。</p>
          </>}
        </form>}
        {preview && <article className="portfolio-confirm" aria-label="检查简报">
          <h4>{preview.brief.title}</h4>
          <dl>{preview.brief.modules.map((module, index) => <div key={index}>
            <dt>{module.label}</dt><dd>{module.evidence}</dd>
          </div>)}</dl>
          {preview.brief.uncertainties.length > 0 && <><h5>尚未确认</h5>
            <ul>{preview.brief.uncertainties.map((item, index) => <li key={index}>{item}</li>)}</ul></>}
          <label className="prep-consent"><input type="checkbox" checked={accepted} disabled={!!busy}
            onChange={(event) => setAccepted(event.target.checked)} /> 我已核对，不包含不应分享的内容</label>
          <button className="prep-primary" type="button" disabled={!accepted || !!busy} onClick={() => void run(
            "正在保存新版本…", async () => {
              setCurrent(await confirmPortfolioSheet(goalId, selection, preview.approval));
              clearDraft();
              await queries.invalidateQueries({ queryKey: portfolioKeys.sheets(goalId) });
            },
          )}>确认并生成新版本</button>
        </article>}
      </section>
      <section aria-label="展示稿产物">
        <div className="portfolio-step"><span>02 / 产物</span><PanelsTopLeft size={18} aria-hidden="true" /></div>
        <h3>展示稿</h3>
        {!versions.isLoading && !versions.isError && !versions.data?.length &&
          <div className="portfolio-empty"><p>确认简报后，新的展示稿会出现在这里。</p></div>}
        {versions.isError && <p role="alert">历史版本暂不可读。<button type="button" onClick={() => void versions.refetch()}>重试</button></p>}
        {versions.data?.length ? <ul className="prep-list portfolio-versions">{versions.data.map((item) => <li key={item.id}>
          <button type="button" className="portfolio-version" aria-pressed={current?.id === item.id} disabled={!!busy}
            onClick={() => void run("正在读取版本…", async () => setCurrent(await getPortfolioSheet(goalId, item.id)))}>
            <strong>{item.title}</strong><small>V{item.version} · {new Date(item.created_at).toLocaleDateString()}</small>
          </button>
        </li>)}</ul> : null}
        {current && <article className="portfolio-artifact" aria-label="一页展示稿预览">
          <header><h4>{current.brief.title}</h4><span>V{current.version}</span></header>
          {fileError && <p role="alert">文件暂时不可预览。<button type="button" onClick={() => setFileRetry((value) => value + 1)}>重试</button></p>}
          {!assets && !fileError && <p role="status">渲染文件预览中…</p>}
          {assets && <>
            <img src={assets.svg} alt="架构一页展示稿，包含已确认组件、依据和尚未确认项" />
            <div className="portfolio-files">
              <a className="prep-secondary" href={assets.svg} download={"architecture-brief-v" + current.version + ".svg"}>
                <Download size={15} aria-hidden="true" /> 附图 SVG
              </a>
              <a className="prep-secondary" href={assets.print} target="_blank" rel="noopener noreferrer">
                <Printer size={15} aria-hidden="true" /> 打印 / 存为 PDF
              </a>
            </div>
          </>}
          <button type="button" className="portfolio-remove" disabled={!!busy} onClick={() => {
            if (!window.confirm("删除这个本机版本？不影响题卡、其他版本或已导出的文件。")) return;
            void run("正在删除所选版本…", async () => {
              await removePortfolioSheet(goalId, current.id);
              setCurrent(null);
              await queries.invalidateQueries({ queryKey: portfolioKeys.sheets(goalId) });
            });
          }}>删除此版本</button>
        </article>}
      </section>
    </div>
  </div>;
}
