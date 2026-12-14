import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "../../lib/api";
import "./TutorConversation.css";

/** Convert the browser's local recording to WorkBuddy's 16 kHz mono PCM WAV. */
export async function recordedWav(recording: Blob) {
  const rate = 16000;
  const context = new OfflineAudioContext(1, rate, rate);
  const decoded = await context.decodeAudioData(await recording.arrayBuffer());
  const samples = decoded.getChannelData(0);
  if (decoded.sampleRate !== rate || samples.length < rate / 4) {
    throw new Error("录音太短，请重新录制。");
  }
  const count = Math.min(samples.length, rate * 30);
  const bytes = new ArrayBuffer(44 + count * 2);
  const view = new DataView(bytes);
  const label = (offset: number, text: string) =>
    Array.from(text).forEach((c, i) => view.setUint8(offset + i, c.charCodeAt(0)));
  label(0, "RIFF");
  view.setUint32(4, bytes.byteLength - 8, true);
  label(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  label(36, "data");
  view.setUint32(40, count * 2, true);
  for (let i = 0; i < count; i++) {
    view.setInt16(44 + 2 * i, Math.round(Math.max(-1, Math.min(1, samples[i])) * 32767), true);
  }
  return new Blob([bytes], { type: "audio/wav" });
}

type Session = {
  recorder?: MediaRecorder;
  timer?: number;
  clip?: Blob;
  controller: AbortController;
};
type Phase = "idle" | "permission" | "recording" | "ready" | "transcribing";

function releaseMic(item: Session) {
  window.clearTimeout(item.timer);
  if (item.recorder?.state === "recording") item.recorder.stop();
  item.recorder?.stream.getTracks().forEach((track) => track.stop());
}

export function useTutorDictation(sessionId: string | null, onText: (text: string) => void) {
  const active = useRef<Session | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [error, setError] = useState("");
  const [remaining, setRemaining] = useState(30);

  const discard = useCallback(() => {
    const item = active.current;
    active.current = null;
    if (item) {
      item.controller.abort();
      releaseMic(item);
    }
    setPhase("idle");
    setError("");
  }, []);
  useEffect(() => discard, [discard, sessionId]);
  useEffect(() => {
    if (phase !== "recording") return;
    const started = Date.now();
    const tick = window.setInterval(() => setRemaining(Math.max(0, 30 - Math.floor((Date.now() - started) / 1000))), 250);
    return () => window.clearInterval(tick);
  }, [phase]);

  const fail = (item: Session, reason: string) => {
    if (active.current !== item) return;
    discard();
    setError(reason);
  };

  const start = async () => {
    if (active.current) return;
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder || !window.OfflineAudioContext) {
      setError("当前环境不支持录音，请通过本机浏览器打开工作台或使用键盘输入。");
      return;
    }
    const item: Session = { controller: new AbortController() };
    active.current = item;
    setError("");
    setPhase("permission");
    let stream: MediaStream | undefined;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
      if (active.current !== item) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      const recorder = new MediaRecorder(stream);
      item.recorder = recorder;
      const chunks: Blob[] = [];
      recorder.ondataavailable = ({ data }) => { if (data.size) chunks.push(data); };
      recorder.onerror = () => fail(item, "录音中断，请重试。");
      recorder.onstop = () => {
        if (active.current !== item) return;
        releaseMic(item);
        item.recorder = undefined;
        if (!chunks.length) return fail(item, "没有录到声音，请重试。");
        item.clip = new Blob(chunks, { type: recorder.mimeType });
        setPhase("ready"); // Even after an automatic stop, never upload on a timer.
      };
      recorder.start();
      setRemaining(30);
      setPhase("recording");
      item.timer = window.setTimeout(() => releaseMic(item), 30000);
    } catch {
      stream?.getTracks().forEach((track) => track.stop());
      fail(item, "无法使用麦克风，请检查权限和输入设备。你仍可以打字。");
    }
  };

  const transcribe = async () => {
    const item = active.current;
    if (!item?.clip || phase !== "ready") return;
    setPhase("transcribing");
    setError("");
    const timeout = window.setTimeout(() => fail(item, "转写超时，请重试。"), 55000);
    try {
      const wav = await recordedWav(item.clip);
      if (active.current !== item) return;
      const result = await apiFetch("/chat/transcribe", {
        method: "POST", body: wav, headers: { "Content-Type": "audio/wav" }, signal: item.controller.signal,
      });
      const data = await result.json();
      if (active.current !== item) return;
      if (typeof data.text !== "string" || !data.text.trim()) throw new Error("没听清，请重新录制。");
      discard();
      onText(data.text.trim());
    } catch (cause) {
      if (active.current !== item) return;
      setPhase("ready");
      setError(cause instanceof Error && cause.name === "Error"
        ? cause.message : "转写失败，请重试或重新录制。");
    } finally {
      window.clearTimeout(timeout);
    }
  };

  const stop = () => { if (active.current) releaseMic(active.current); };
  return { start, stop, transcribe, discard, phase, error, remaining, busy: phase !== "idle" };
}

export function DictationControls({ voice }: { voice: ReturnType<typeof useTutorDictation> }) {
  if (!voice.busy && !voice.error) return null;
  return (
    <div className="chat-dictation" role="status">
      {voice.phase === "permission" && <span>等待麦克风授权…</span>}
      {voice.phase === "recording" && <>
        <span>正在录音，剩余 <span role="timer">{voice.remaining} 秒</span>。停止后可选择是否转写。</span>
        <button type="button" onClick={voice.stop}>停止录音</button>
      </>}
      {voice.phase === "ready" && <>
        <span>点击转文字会把这段录音经 Magpie 发给 WorkBuddy。文字可编辑，不会自动发送。</span>
        <button type="button" onClick={() => void voice.transcribe()}>转文字</button>
      </>}
      {voice.phase === "transcribing" && <span>WorkBuddy 正在转写…</span>}
      {voice.error && <span className="text-red-600 dark:text-red-300">{voice.error}</span>}
      <button type="button" onClick={voice.discard}>{voice.busy ? "取消" : "关闭"}</button>
    </div>
  );
}
