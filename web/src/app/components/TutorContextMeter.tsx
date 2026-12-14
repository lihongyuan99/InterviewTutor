import { ChevronRight, X } from "lucide-react";
import type { TutorContextUsage } from "../../lib/tutor-context-usage";

const parts = [
  { key: "instructions", label: "回复指令", color: "instructions" },
  { key: "background", label: "背景资料", color: "background" },
  { key: "history", label: "保留的对话", color: "history" },
  { key: "current_turn", label: "这一条提问", color: "current" },
] as const;
const tokens = (count: number) => count.toLocaleString("zh-CN");

export function ContextMeterRing({ usage, stale }: { usage?: TutorContextUsage; stale: boolean }) {
  const percent = usage ? usage.input_used / usage.input_limit * 100 : 0;
  return (
    <svg className="chat-meter-ring" width="17" height="17" viewBox="0 0 20 20"
      data-stale={stale || undefined} aria-hidden="true">
      <circle cx="10" cy="10" r="7" className="chat-meter-track" />
      {usage && <circle cx="10" cy="10" r="7" className="chat-meter-value"
        pathLength="100" strokeDasharray={`${percent} 100`} transform="rotate(-90 10 10)" />}
    </svg>
  );
}

export function TutorContextMeterPanel({
  usage, stale, activeWindow, providerWindow, canAdjust, onAdjust, onClose,
}: {
  usage?: TutorContextUsage;
  stale: boolean;
  activeWindow?: number;
  providerWindow?: number | null;
  canAdjust: boolean;
  onAdjust: () => void;
  onClose: () => void;
}) {
  const usedParts = usage ? parts.filter(({ key }) => usage[key] > 0) : [];
  const percent = usage ? usage.input_used / usage.input_limit * 100 : 0;
  return (
    <div className="chat-context-meter-panel">
      <div className="chat-dial-heading"><span>上下文用量</span>
        <button type="button" className="chat-dial-close" aria-label="关闭上下文用量" onClick={onClose}>
          <X size={15} aria-hidden="true" />
        </button>
      </div>
      {usage ? <>
        <div className="chat-meter-content">
          <header>
            <span>上一条回复 · 估算</span>
            <strong>{percent < 0.1 ? "<0.1" : percent.toFixed(1)}%</strong>
          </header>
          <div className="chat-meter-fraction"><strong>{tokens(usage.input_used)}</strong> / {tokens(usage.input_limit)}
            <span> tokens · 项目可用输入</span>
          </div>
          <div className="chat-meter-bar" aria-hidden="true">
            {usedParts.map(({ key, color }) =>
              <span key={key} data-part={color} style={{ width: `${usage[key] / usage.input_limit * 100}%` }} />)}
          </div>
          <ul>
            {usedParts.map(({ key, color, label }) => (
              <li key={key}>
                <span><i data-part={color} aria-hidden="true" />
                  {key === "instructions" && usage.role === "aggregator" ? "回复指令与汇总文本" : label}</span>
                <strong>{tokens(usage[key])}</strong>
              </li>
            ))}
          </ul>
          <div className="chat-meter-reserve">
            当时项目窗口 {tokens(usage.project_window)}，预留输出 {tokens(usage.output_reserved)}，
            模板与估算余量 {tokens(usage.template_reserve)}。
          </div>
          {stale && <div className="chat-meter-reserve">当前选项与上次不同，此数值不代表下一条。</div>}
        </div>
        <p>只统计发给最终导师的文本，用项目估算算法计算，不是计费用量。</p>
      </> : <p className="chat-meter-empty">上一条没有可用估算。首次提问、旧回复或某些模式不会记录。</p>}
      {providerWindow && <p>当前服务商标称窗口 {tokens(providerWindow)} tokens，不计入上方的项目可用输入。</p>}
      {canAdjust && (
        <div className="chat-dial-options">
          <button type="button" className="chat-dial-row" onClick={onAdjust}>
            <span>调整本轮上下文窗口</span><small>{activeWindow ? tokens(activeWindow) : "默认"}</small>
            <ChevronRight size={13} aria-hidden="true" />
          </button>
        </div>
      )}
    </div>
  );
}
