"""Explicit local WorkBuddy speech actions. No general provider proxy."""

import asyncio
import hashlib
import io
import re
import wave
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.core import memory
from app.core.config import settings

router = APIRouter()
MODEL = "workbuddy/workbuddy-tts"
TRANSCRIPTION_MODEL = "workbuddy/workbuddy-transcribe"
MAX_SAMPLES = 30 * 16000
MAX_RECORDING = 44 + 2 * MAX_SAMPLES
MAX_AUDIO_BYTES = 24 * 1024 * 1024
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class SpeechRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(min_length=1, max_length=200)
    session_id: str = Field(min_length=1, max_length=240, pattern=r"^[\w-]+$")
    speech_id: str = Field(pattern=r"^[0-9a-f]{64}$")


def speech_id(content: str) -> str:
    """Bind the click to the exact saved answer, not the latest message or its index."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _spoken_reply(payload: SpeechRequest) -> str:
    session = memory.get_session_messages(payload.session_id)
    if (not session or session["task_id"] != payload.task_id
            or session["session_id"] != payload.session_id):
        raise HTTPException(404, "找不到本次会话，请刷新后再试。")
    for message in reversed(session["messages"]):
        text = message["content"]
        if message["role"] != "assistant" or not isinstance(text, str) or speech_id(text) != payload.speech_id:
            continue
        # Do not read out code blocks, Markdown link destinations or raw URLs.
        text = re.sub(r"~~~[\s\S]*?(?:~~~|$)|`{3}[\s\S]*?(?:`{3}|$)", " ", text)
        text = re.sub(r"!?\[([^\]\n]*)\]\([^)]+\)", r"\1", text)
        text = re.sub(r"https?://[^\s，。；！]+", "", text)
        text = re.sub(r"(?m)^[ \t]*(?:#{1,6}|[-+*>])\s+", "", text).replace("**", "").replace("`", "")
        text = text.strip()
        if not text:
            raise HTTPException(422, "这条回复没有可朗读的正文。")
        if len(text) > 2000:
            raise HTTPException(413, "正文超过 2000 字，请让导师精简后再朗读。")
        return text
    raise HTTPException(404, "这条回复已变化，请刷新后再试。")


@asynccontextmanager
async def _gateway():
    # Fixed loopback host and model. Never pass through client credentials or
    # follow redirects, and check the local service before sharing reply text.
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{settings.MAGPIE_TTS_PORT}",
        headers={"Authorization": "Bearer magpie-interviewtutor"},
        timeout=httpx.Timeout(35, connect=2), trust_env=False, follow_redirects=False,
    ) as client:
        hello = (await client.get("/api/hello")).raise_for_status().json()
        if not isinstance(hello, dict) or hello.get("name") != "magpie":
            raise ValueError("Not Magpie")
        yield client


async def _synthesize(text: str) -> bytes:
    async with _gateway() as client:
        payload = {"model": MODEL, "input": text, "response_format": "wav"}
        async with client.stream("POST", "/v1/audio/speech", json=payload) as response:
            response.raise_for_status()
            if response.headers.get("x-magpie-model", MODEL) != MODEL:
                raise ValueError("Unexpected speech model")
            audio = bytearray()
            async for chunk in response.aiter_bytes():
                if len(audio) + len(chunk) > MAX_AUDIO_BYTES:
                    raise ValueError("Oversized speech response")
                audio.extend(chunk)
    with wave.open(io.BytesIO(audio), "rb") as stream:
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, 16000):
            raise ValueError("Unexpected audio format")
        frames = stream.getnframes()
        if not frames or len(stream.readframes(frames)) != frames * 2:
            raise ValueError("Incomplete speech response")
    return bytes(audio)


def _require_local(request: Request) -> None:
    # The rest of the local API allows cross-origin clients. This operation
    # sends content to WorkBuddy, so don't accept requests from unrelated sites.
    origin = request.headers.get("origin")
    try:
        trusted = request.url.hostname in LOCAL_HOSTS and (not origin or urlparse(origin).hostname in LOCAL_HOSTS)
    except ValueError:
        trusted = False
    if not trusted:
        raise HTTPException(403, "只能从本机工作台使用语音功能。")


@router.post("/chat/speech", response_class=Response)
async def read_reply(payload: SpeechRequest, request: Request):
    _require_local(request)
    text = await asyncio.to_thread(_spoken_reply, payload)
    try:
        wav = await asyncio.wait_for(_synthesize(text), timeout=45)
    except (asyncio.TimeoutError, httpx.TimeoutException):
        raise HTTPException(504, "合成语音超时，请稍后重试。") from None
    except (httpx.HTTPError, ValueError, wave.Error, EOFError):
        raise HTTPException(503, "朗读暂不可用，请检查本机 Magpie 和 WorkBuddy 登录状态。") from None
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


async def _recording(request: Request) -> bytes:
    # Accept only the canonical single-track WAV emitted by this composer.
    # Raw streaming avoids multipart spooling to temporary files.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "audio/wav":
        raise HTTPException(415, "仅支持 WAV 录音。")
    audio = bytearray()
    async for chunk in request.stream():
        if len(audio) + len(chunk) > MAX_RECORDING:
            raise HTTPException(413, "录音不能超过 30 秒。")
        audio.extend(chunk)
    size = len(audio) - 44
    if size < 8000 or size % 2:
        raise HTTPException(422, "录音太短或不完整，请重新录制。")
    canonical = io.BytesIO()
    with wave.open(canonical, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(audio[44:])
    if canonical.getvalue() != audio:
        raise HTTPException(422, "录音格式无效，请重新录制。")
    return canonical.getvalue()


async def _transcribe(audio: bytes) -> str:
    async with _gateway() as client:
        response = await client.post(
            "/v1/audio/transcriptions",
            data={"model": TRANSCRIPTION_MODEL, "response_format": "json"},
            files={"file": ("speech.wav", audio, "audio/wav")},
        )
        response.raise_for_status()
        if response.headers.get("x-magpie-model", TRANSCRIPTION_MODEL) != TRANSCRIPTION_MODEL:
            raise ValueError("Unexpected transcription model")
        result = response.json()
        if not isinstance(result, dict) or not isinstance(result.get("text"), str):
            raise ValueError("Invalid transcription")
        return result["text"].strip()


@router.post("/chat/transcribe")
async def transcribe(request: Request, response: Response):
    _require_local(request)
    try:
        audio = await asyncio.wait_for(_recording(request), timeout=10)
        text = await asyncio.wait_for(_transcribe(audio), timeout=40)
    except (asyncio.TimeoutError, httpx.TimeoutException):
        raise HTTPException(504, "转写超时，请稍后重试。") from None
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "转写暂不可用，请检查本机 Magpie 和 WorkBuddy 登录状态。") from None
    if not text:
        raise HTTPException(422, "没听清，请重新录制。")
    response.headers["Cache-Control"] = "no-store"
    return {"text": text}
