import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TutorSpeechButton, useTutorSpeech } from "../app/components/TutorSpeech";

function Replies({ session = "s1" }: { session?: string }) {
  const player = useTutorSpeech("task_a", session);
  return <>
    <TutorSpeechButton player={player} id="m1" speechId="first" />
    <TutorSpeechButton player={player} id="m2" speechId="second" />
  </>;
}

const response = () => new Response("fake wav", { headers: { "content-type": "audio/wav" } });
const fetchMock = vi.fn();
const play = vi.fn();
const pause = vi.fn();
const revoke = vi.fn();
const create = vi.fn();
let lastAudio: HTMLAudioElement;
const read = () => screen.getAllByRole("button", { name: /朗读 · Magpie → WorkBuddy/ });

describe("tutor read aloud", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock.mockImplementation(async () => response()));
    vi.stubGlobal("URL", class extends URL {
      static createObjectURL = create.mockReturnValue("blob:speech");
      static revokeObjectURL = revoke;
    });
    vi.stubGlobal("Audio", class {
      play = play.mockResolvedValue(undefined);
      pause = pause;
      removeAttribute = vi.fn();
      constructor() { lastAudio = this as unknown as HTMLAudioElement; }
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetAllMocks();
  });

  it("sends an answer reference only on click, stops playback and releases the blob", async () => {
    const user = userEvent.setup();
    render(<Replies />);
    expect(fetchMock).not.toHaveBeenCalled();
    await user.click(read()[0]);
    const stop = await screen.findByRole("button", { name: "停止朗读" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toMatch(/\/chat\/speech$/);
    expect(JSON.parse(init.body)).toEqual({ task_id: "task_a", session_id: "s1", speech_id: "first" });
    expect(play).toHaveBeenCalledOnce();
    await user.click(stop);
    expect(revoke).toHaveBeenCalledWith("blob:speech");
    expect(pause).toHaveBeenCalledOnce();
    expect(read()).toHaveLength(2);
  });

  it("cancels a pending request and ignores the late result after switching replies", async () => {
    const user = userEvent.setup();
    let resolve: (r: Response) => void;
    fetchMock.mockImplementationOnce(() => new Promise<Response>((done) => { resolve = done; }));
    const view = render(<Replies />);
    await user.click(read()[0]);
    expect(screen.getByRole("button", { name: "取消合成" })).toBeInTheDocument();
    await user.click(read()[0]);
    expect(fetchMock.mock.calls[0][1].signal.aborted).toBe(true);
    await act(async () => resolve(response()));
    expect(create).toHaveBeenCalledOnce();
    expect(play).toHaveBeenCalledOnce();
    view.rerender(<Replies session="s2" />);
    expect(pause).toHaveBeenCalledOnce();
    expect(revoke).toHaveBeenCalledOnce();
    expect(read()).toHaveLength(2);
  });

  it("supports retry without retrying automatically, and releases a completed recording", async () => {
    const user = userEvent.setup();
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "请检查 WorkBuddy 登录" }), { status: 503 }));
    render(<Replies />);
    await user.click(read()[0]);
    expect(await screen.findByRole("status")).toHaveTextContent("请检查 WorkBuddy 登录");
    expect(fetchMock).toHaveBeenCalledOnce();
    await user.click(read()[0]);
    await waitFor(() => expect(play).toHaveBeenCalledOnce());
    act(() => lastAudio.onended?.call(lastAudio, new Event("ended")));
    expect(revoke).toHaveBeenCalledOnce();
    expect(read()).toHaveLength(2);
  });

  it("can resume after a browser blocks playback without another synthesis request", async () => {
    const user = userEvent.setup();
    play.mockRejectedValueOnce(new DOMException("gesture", "NotAllowedError"));
    const view = render(<Replies />);
    await user.click(read()[0]);
    await user.click(await screen.findByRole("button", { name: "点击播放" }));
    await screen.findByRole("button", { name: "停止朗读" });
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(play).toHaveBeenCalledTimes(2);
    view.unmount();
    expect(revoke).toHaveBeenCalledOnce();
  });
});
