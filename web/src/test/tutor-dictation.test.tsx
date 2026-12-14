import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Blob as NodeBlob } from "node:buffer";
import { useTutorDictation, recordedWav } from "../app/components/TutorDictation";

const stopTrack = vi.fn();
const stream = { getTracks: () => [{ stop: stopTrack }] };
const getUserMedia = vi.fn();
const transcript = vi.fn();
const send = vi.fn();

class Recorder {
  state = "inactive";
  mimeType = "audio/webm";
  ondataavailable?: (event: { data: Blob }) => void;
  onstop?: () => void;
  constructor(public stream: MediaStream) {}
  start() { this.state = "recording"; }
  stop() {
    this.state = "inactive";
    queueMicrotask(() => {
      this.ondataavailable?.({ data: new Blob(["synthetic"]) });
      this.onstop?.();
    });
  }
}

describe("Tutor dictation", () => {
  beforeEach(() => {
    vi.stubGlobal("Blob", NodeBlob);
    vi.stubGlobal("MediaRecorder", Recorder);
    vi.stubGlobal("OfflineAudioContext", class {
      async decodeAudioData() {
        return { sampleRate: 16000, getChannelData: () => new Float32Array(16000).fill(0.5) };
      }
    });
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true, value: { getUserMedia: getUserMedia.mockResolvedValue(stream) },
    });
    vi.stubGlobal("fetch", send.mockImplementation(async () => new Response(JSON.stringify({ text: "向量检索" }))));
  });

  afterEach(() => {
    vi.useRealTimers();
    Reflect.deleteProperty(navigator, "mediaDevices");
    vi.unstubAllGlobals();
    vi.resetAllMocks();
  });

  it("writes a canonical in-memory PCM WAV at the required sample rate", async () => {
    const audio = await recordedWav(new Blob(["mock"]));
    const bytes = new DataView(await audio.arrayBuffer());
    expect(audio.size).toBe(32044);
    expect(audio.type).toBe("audio/wav");
    expect(bytes.getUint16(22, true)).toBe(1);
    expect(bytes.getUint32(24, true)).toBe(16000);
    expect(bytes.getUint16(34, true)).toBe(16);
    expect(bytes.getInt16(44, true)).toBe(16384);
  });

  it("does not upload a stopped recording until specifically requested", async () => {
    const { result } = renderHook(() => useTutorDictation("session", transcript));
    expect(getUserMedia).not.toHaveBeenCalled();
    await act(() => result.current.start());
    expect(result.current.phase).toBe("recording");
    await act(async () => result.current.stop());
    expect(result.current.phase).toBe("ready");
    expect(stopTrack).toHaveBeenCalled();
    expect(send).not.toHaveBeenCalled();
    await act(() => result.current.transcribe());
    expect(send).toHaveBeenCalledOnce();
    expect(send.mock.calls[0][0]).toMatch(/\/chat\/transcribe$/);
    expect(send.mock.calls[0][1].body.type).toBe("audio/wav");
    expect(transcript).toHaveBeenCalledWith("向量检索");
    expect(result.current.busy).toBe(false);
  });

  it("stops at 30 seconds, remains local, and can be discarded", async () => {
    vi.useFakeTimers();
    const { result } = renderHook(() => useTutorDictation("session", transcript));
    await act(() => result.current.start());
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(result.current.phase).toBe("ready");
    act(() => result.current.discard());
    expect(result.current.phase).toBe("idle");
    expect(stopTrack).toHaveBeenCalled();
    expect(send).not.toHaveBeenCalled();
  });

  it("allows keyboard input when permission is denied or audio support is missing", async () => {
    const { result } = renderHook(() => useTutorDictation("session", transcript));
    getUserMedia.mockRejectedValueOnce(new Error("denied"));
    await act(() => result.current.start());
    expect(result.current.error).toContain("权限");
    expect(result.current.busy).toBe(false);
    vi.stubGlobal("MediaRecorder", undefined);
    await act(() => result.current.start());
    expect(result.current.error).toContain("不支持");
    expect(result.current.busy).toBe(false);
    expect(send).not.toHaveBeenCalled();
  });

  it("releases a microphone granted after cancellation", async () => {
    let allow: (value: unknown) => void;
    getUserMedia.mockImplementationOnce(() => new Promise(resolve => { allow = resolve; }));
    const { result } = renderHook(() => useTutorDictation("session", transcript));
    act(() => { void result.current.start(); });
    act(() => result.current.discard());
    await act(async () => allow(stream));
    expect(stopTrack).toHaveBeenCalledOnce();
    expect(send).not.toHaveBeenCalled();
  });

  it("ignores a late transcript after switching sessions", async () => {
    let respond: (value: Response) => void;
    send.mockImplementationOnce(() => new Promise(resolve => { respond = resolve; }));
    const { result, rerender } = renderHook((id) => useTutorDictation(id, transcript), { initialProps: "s1" });
    await act(() => result.current.start());
    await act(async () => result.current.stop());
    act(() => { void result.current.transcribe(); });
    await waitFor(() => expect(send).toHaveBeenCalledOnce());
    rerender("s2");
    expect(send.mock.calls[0][1].signal.aborted).toBe(true);
    await act(async () => respond(new Response(JSON.stringify({ text: "迟到结果" }))));
    expect(transcript).not.toHaveBeenCalled();
    expect(result.current.busy).toBe(false);
  });
});
