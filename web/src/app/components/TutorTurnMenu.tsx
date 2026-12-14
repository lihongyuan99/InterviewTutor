import { useCallback, useEffect, useId, useRef, useState } from "react";
import { ChevronDown, ChevronLeft, ChevronRight, Check, X } from "lucide-react";
import { apiGet } from "../../lib/api";
import { EVENT_LLM_SETTINGS_UPDATED } from "../../lib/events";
import type { TutorContextUsage } from "../../lib/tutor-context-usage";
import { ContextMeterRing, TutorContextMeterPanel } from "./TutorContextMeter";

type Effort = "none" | "low" | "high" | "max";
type Model = { id: string; name: string; effort_levels: Effort[]; provider_context: number | null; context_windows: number[] };
type Catalog = {
  revision: string;
  provider_name: string;
  default_model: string;
  default_window: number;
  default_output_budget: number;
  thinking_output_budget: number;
  models: Model[];
};
export type TutorTurnOptions = { revision: string; model_id: string; effort?: Effort; context_window?: number };
type Selection = { revision: string; modelId: string; effort?: Effort; window?: number };
const label: Record<Effort, string> = { none: "关闭", low: "低", high: "高", max: "最高" };
const size = (n: number) => n >= 1000000
  ? (n / 1000000).toLocaleString("en", { maximumFractionDigits: 2 }) + "M"
  : n.toLocaleString("en") + " tokens";

export function useTutorTurnOptions(enabled: boolean) {
  const [catalog, setCatalog] = useState<Catalog>();
  const [selection, setSelection] = useState<Selection>();
  const [unavailable, setUnavailable] = useState(false);
  const inflight = useRef<AbortController | null>(null);

  const refresh = useCallback((clear = false) => {
    if (!enabled) return;
    inflight.current?.abort();
    if (clear) {
      setSelection(undefined);
      setCatalog(undefined);
    }
    const controller = new AbortController();
    inflight.current = controller;
    setUnavailable(false);
    void apiGet<Catalog>("/chat/options", { signal: controller.signal }).then((data) => {
      if (controller.signal.aborted) return;
      if (typeof data?.revision !== "string" || typeof data.default_model !== "string"
          || typeof data.default_window !== "number" || !Array.isArray(data.models)
          || !data.models.every((m) => m && typeof m.id === "string" && typeof m.name === "string"
            && Array.isArray(m.effort_levels) && Array.isArray(m.context_windows))) {
        throw new Error("Unsupported tutor model catalog");
      }
      setCatalog(data);
      setSelection((old) => {
        if (old?.revision !== data.revision) return undefined;
        const entry = data.models.find((m) => m.id === old.modelId);
        return entry && (!old.effort || entry.effort_levels.includes(old.effort))
          && (!old.window || entry.context_windows.includes(old.window)) ? old : undefined;
      });
    }).catch(() => {
      if (!controller.signal.aborted) { setUnavailable(true); setCatalog(undefined); setSelection(undefined); }
    });
  }, [enabled]);

  useEffect(() => {
    if (!enabled) return;
    refresh();
    const onChange = () => refresh(true);
    window.addEventListener(EVENT_LLM_SETTINGS_UPDATED, onChange);
    return () => {
      inflight.current?.abort();
      window.removeEventListener(EVENT_LLM_SETTINGS_UPDATED, onChange);
    };
  }, [enabled, refresh]);

  const model = catalog?.models.find((m) => m.id === (selection?.modelId || catalog.default_model));
  const updated = Boolean(catalog && selection && (selection.modelId !== catalog.default_model ||
    selection.effort != null || selection.window != null));
  const request: TutorTurnOptions | undefined = updated && model ? {
    revision: catalog.revision,
    model_id: model.id,
    effort: selection?.effort,
    context_window: selection?.window,
  } : undefined;
  return {
    catalog, model, selection, unavailable, request, refresh,
    change: (change: Partial<Omit<Selection, "revision">>) => {
      if (!catalog) return;
      setSelection((old) => ({ revision: catalog.revision, modelId: old?.modelId || catalog.default_model,
        effort: old?.effort, window: old?.window, ...change }));
    },
  };
}

type Panel = "main" | "effort" | "window" | "usage";
export function TutorTurnMenu({ control, disabled, usage }: {
  control: ReturnType<typeof useTutorTurnOptions>; disabled: boolean; usage?: TutorContextUsage;
}) {
  const [panel, setPanel] = useState<Panel | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const meterTrigger = useRef<HTMLButtonElement>(null);
  const returnTo = useRef<"main" | "usage">("main");
  const popover = useRef<HTMLDivElement>(null);
  const id = useId();
  const { catalog, model, selection } = control;
  const effort = selection?.effort;
  const windowSize = selection?.window || catalog?.default_window;
  const output = effort && effort !== "none" ? catalog?.thinking_output_budget : catalog?.default_output_budget;
  const modelLabel = model?.name || catalog?.default_model || "默认模型";
  const stale = Boolean(usage && catalog && (
    (model?.id ?? catalog.default_model) !== usage.model_id ||
    windowSize !== usage.project_window ||
    (effort ?? null) !== (usage.effort ?? null)
  ));
  const close = (focus = false) => {
    setPanel(null);
    if (focus) (returnTo.current === "usage" ? meterTrigger : trigger).current?.focus();
  };

  useEffect(() => { if (disabled) setPanel((open) => open === "usage" ? open : null); }, [disabled]);
  useEffect(() => {
    if (!panel) return;
    popover.current?.focus();
  }, [panel]);
  useEffect(() => {
    const outside = (event: PointerEvent) => { if (!ref.current?.contains(event.target as Node)) setPanel(null); };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, []);

  function choose(value: Partial<Omit<Selection, "revision">>) {
    control.change(value);
    setPanel(returnTo.current);
  }

  return (
    <div ref={ref} className="chat-dials" onKeyDown={(event) => {
      if (event.key === "Escape" && panel) { event.preventDefault(); close(true); }
    }} onBlur={(event) => {
      if (event.relatedTarget instanceof Node && !event.currentTarget.contains(event.relatedTarget)) close();
    }}>
      <button ref={meterTrigger} type="button" className="chat-context-meter"
        aria-label="上下文用量" title="上一条回复的估算上下文"
        aria-haspopup="dialog" aria-controls={panel && returnTo.current === "usage" ? id : undefined}
        aria-expanded={!!panel && returnTo.current === "usage"}
        onClick={() => {
          if (panel === "usage") { close(); return; }
          returnTo.current = "usage";
          setPanel("usage");
        }}>
        <ContextMeterRing usage={usage} stale={stale} />
      </button>
      <button ref={trigger} type="button" className="chat-dial-chip" disabled={disabled}
        aria-label={"本轮模型选项：" + modelLabel} title={modelLabel}
        aria-expanded={panel !== null && panel !== "usage" && returnTo.current === "main"}
        aria-controls={panel && panel !== "usage" && returnTo.current === "main" ? id : undefined} aria-haspopup="dialog"
        onClick={() => {
          if (panel && returnTo.current === "main") { close(); return; }
          returnTo.current = "main";
          setPanel("main");
          control.refresh();
        }}>
        <span>{modelLabel}</span>{effort && <small>{label[effort]}</small>}<ChevronDown size={12} aria-hidden="true" />
      </button>
      {panel && (
        <div ref={popover} id={id} className="chat-dials-panel" role="dialog" tabIndex={-1}
          aria-label={panel === "usage" ? "上下文用量详情" : "本轮导师选项"}
          onKeyDown={(event) => {
            if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
            const rows = [...event.currentTarget.querySelectorAll<HTMLButtonElement>("button:not(:disabled)")];
            if (!rows.length) return;
            event.preventDefault();
            const current = rows.indexOf(document.activeElement as HTMLButtonElement);
            if (event.key === "Home") rows[0].focus();
            else if (event.key === "End") rows[rows.length - 1].focus();
            else if (event.key === "ArrowDown") rows[(current + 1) % rows.length].focus();
            else rows[current <= 0 ? rows.length - 1 : current - 1].focus();
          }}>
          {panel === "usage" ? (
            <TutorContextMeterPanel usage={usage} stale={stale} activeWindow={windowSize}
              providerWindow={model?.provider_context} canAdjust={!!catalog && !disabled}
              onAdjust={() => setPanel("window")} onClose={() => close(true)} />
          ) : panel === "main" ? <>
            <div className="chat-dial-heading"><span>本轮模型</span>
              <button type="button" className="chat-dial-close" aria-label="关闭本轮导师选项" onClick={() => close(true)}>
                <X size={15} aria-hidden="true" />
              </button>
            </div>
            {catalog?.models.map((item) => (
              <button key={item.id} type="button" className="chat-dial-row chat-dial-model"
                aria-pressed={item.id === (model?.id ?? catalog.default_model)} title={item.name}
                onClick={() => {
                  if (item.id !== (model?.id ?? catalog.default_model)) {
                    control.change({ modelId: item.id, effort: undefined, window: undefined });
                  }
                  close(true);
                }}>
                <span>{item.name}</span>
                {item.id === (model?.id ?? catalog.default_model) && <Check size={15} aria-hidden="true" />}
              </button>
            ))}
            {!catalog && <p>{control.unavailable ? "暂时读不到模型能力，本轮沿用默认设置。" : "正在读取可用模型…"}</p>}
            <div className="chat-dial-options">
              <button type="button" className="chat-dial-row" onClick={() => setPanel("effort")} disabled={!model?.effort_levels.length}>
                <span>思考强度</span><small>{effort ? label[effort] : "默认"}</small><ChevronRight size={13} aria-hidden="true" />
              </button>
              <button type="button" className="chat-dial-row" onClick={() => setPanel("window")} disabled={!catalog}>
                <span>上下文窗口</span><small>{windowSize ? size(windowSize) : "默认"}</small><ChevronRight size={13} aria-hidden="true" />
              </button>
            </div>
            {catalog && <p>只影响本轮导师回复。评分、总结及全局设置不变。</p>}
          </> : (
            <button type="button" className="chat-dial-row chat-dial-back" onClick={() => setPanel(returnTo.current)}>
              <ChevronLeft size={14} aria-hidden="true" />
              <span>{panel === "effort" ? "思考强度" : "上下文窗口"}</span><small>返回</small>
            </button>
          )}
          {panel === "effort" && model && <>
            {[undefined, ...model.effort_levels].map((value) => (
              <button key={value ?? "default"} type="button" className="chat-dial-row" aria-pressed={effort === value}
                onClick={() => choose({ effort: value })}>
                <span>{value ? label[value] : "跟随模型默认"}</span>
                {effort === value && <Check size={15} aria-hidden="true" />}
              </button>
            ))}
            <p>较高档通常需要更久；不会显示模型的内部推理。</p>
          </>}
          {panel === "window" && catalog && <>
            {model?.provider_context && <p>供应商标称上限：{size(model.provider_context)}，不等于本项目已处理的长度。</p>}
            {[undefined, ...(model?.context_windows ?? [])].map((value) => (
              <button key={value ?? "default"} type="button" className="chat-dial-row" aria-pressed={selection?.window === value}
                onClick={() => choose({ window: value })}>
                <span>{value ? size(value) : "项目默认 · " + size(catalog.default_window)}</span>
                {selection?.window === value && <Check size={15} aria-hidden="true" />}
              </button>
            ))}
            {windowSize && output && <p>项目预计输入上限 {size(Math.max(0, windowSize - Math.floor(windowSize / 10) - output))}，预留输出 {size(output)}，并留约 10% 余量。不是精确分词计数。</p>}
          </>}
        </div>
      )}
    </div>
  );
}
