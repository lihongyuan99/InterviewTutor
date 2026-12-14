import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, Square, Volume2 } from "lucide-react";
import { apiFetch } from "../../lib/api";

type Playback = {
  id: string;
  controller: AbortController;
  url?: string;
  audio?: HTMLAudioElement;
};

type Status = { id: string; phase: "loading" | "playing" | "ready" | "error"; error?: string };

// One player per conversation. A late response must never restart a cancelled read.
export function useTutorSpeech(taskId: string, sessionId: string | null) {
  const current = useRef<Playback | null>(null);
  const [status, setStatus] = useState<Status | null>(null);

  const stop = useCallback(() => {
    const active = current.current;
    current.current = null;
    active?.controller.abort();
    if (active?.audio) {
      active.audio.onended = active.audio.onerror = null;
      active.audio.pause();
      active.audio.removeAttribute("src");
    }
    if (active?.url) URL.revokeObjectURL(active.url);
    setStatus(null);
  }, []);
  useEffect(() => stop, [stop, taskId, sessionId]);

  const fail = (item: Playback, error: string) => {
    if (current.current !== item) return;
    stop();
    setStatus({ id: item.id, phase: "error", error });
  };

  const play = async (item: Playback) => {
    try {
      await item.audio!.play();
      if (current.current === item) setStatus({ id: item.id, phase: "playing" });
    } catch (error) {
      if (current.current !== item) return;
      // Safari may require another user gesture after waiting for the network.
      if (error instanceof DOMException && error.name === "NotAllowedError") {
        setStatus({ id: item.id, phase: "ready" });
      } else {
        fail(item, "无法播放音频，请重试。");
      }
    }
  };

  const toggle = async (id: string, speechId: string) => {
    const active = current.current;
    if (active?.id === id) {
      if (status?.phase === "ready") await play(active);
      else stop();
      return;
    }
    stop();
    if (!sessionId) return;
    const item: Playback = { id, controller: new AbortController() };
    current.current = item;
    setStatus({ id, phase: "loading" });
    const timeout = window.setTimeout(() => fail(item, "朗读请求超时，请重试。"), 50000);
    try {
      const response = await apiFetch("/chat/speech", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ task_id: taskId, session_id: sessionId, speech_id: speechId }),
        signal: item.controller.signal,
      });
      const blob = await response.blob();
      if (current.current !== item) return;
      if (!blob.size || blob.type !== "audio/wav") throw new Error("没有收到有效语音，请重试。");
      item.url = URL.createObjectURL(blob);
      item.audio = new Audio(item.url);
      item.audio.onended = () => { if (current.current === item) stop(); };
      item.audio.onerror = () => fail(item, "无法播放音频，请重试。");
      await play(item);
    } catch (error) {
      fail(item, error instanceof Error && !(error instanceof TypeError)
        ? error.message : "朗读暂不可用，请检查本机服务。");
    } finally {
      window.clearTimeout(timeout);
    }
  };

  return { status, toggle, stop };
}

export function TutorSpeechButton({ player, id, speechId }: {
  player: ReturnType<typeof useTutorSpeech>; id: string; speechId: string;
}) {
  const status = player.status?.id === id ? player.status : null;
  const phase = status?.phase;
  const Icon = phase === "loading" ? Loader2 : phase === "playing" ? Square : Volume2;
  const label = phase === "loading" ? "取消合成" : phase === "playing" ? "停止朗读"
    : phase === "ready" ? "点击播放" : "朗读 · Magpie → WorkBuddy";
  return (
    <>
      <button
        type="button"
        className="chat-speech"
        title={phase && phase !== "error" ? label : "点击后将本条回复正文经本机 Magpie 发送给 WorkBuddy 合成语音"}
        onClick={() => void player.toggle(id, speechId)}
      >
        <Icon aria-hidden="true" size={14} className={phase === "loading" ? "animate-spin" : ""} />
        {label}
      </button>
      {status?.error && <span role="status" className="text-red-600 dark:text-red-300">{status.error}</span>}
    </>
  );
}
