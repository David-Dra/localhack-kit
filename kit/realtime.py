"""Live captions: the browser streams the microphone to the kit, the kit relays it to Lemonade's realtime
transcription WebSocket on this machine, and the words come back while you speak.

Browser -> kit (`/api/realtime`, a WebSocket on the kit's own origin, so LAN mode's access token covers it):
  binary frames  16 kHz mono PCM16 little-endian, about 100 ms each
  {"type": "stop"}  the user pressed stop: transcribe what is left, then the kit says "done" and closes
Kit -> browser:
  {"type": "ready", "model"}         Lemonade accepted the session
  {"type": "speech"}                 Lemonade's voice detection heard speech start
  {"type": "partial", "text"}        the current sentence so far (replaces the previous partial)
  {"type": "final", "text"}          a finished sentence (Lemonade closes one after ~0.8 s of silence)
  {"type": "error", "message"}       then the socket closes; the page falls back to record-then-transcribe
  {"type": "done"}                   after "stop", once the last words are in

Lemonade's side is OpenAI's realtime transcription protocol: `ws://<lemonade host>:<websocket_port>/realtime?model=`
(the port comes from GET /health), `input_audio_buffer.append` with base64 audio, `input_audio_buffer.commit`, and
`conversation.item.input_audio_transcription.delta` / `.completed` events. A delta carries the whole sentence so far,
not just the new words.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
from typing import Any
from urllib.parse import urlencode, urlparse

import anyio

from kit import llm
from kit.config import Config

try:
    from websockets.asyncio.client import connect as ws_connect
except ImportError:  # requirements.txt has it; without it the page keeps record-then-transcribe
    ws_connect = None

LABEL = "realtime-transcription"  # Lemonade's label for models that can stream
MAX_FRAME_BYTES = 64_000  # 2 s of 16 kHz PCM16; the page sends 100 ms
MAX_SECONDS = 600  # one dictation; a forgotten open microphone stops by itself
STOP_WAIT_S = 8.0  # after stop: how long to wait for the last sentence
SAMPLE_RATE = 16_000


class Unavailable(Exception):
    """Realtime transcription can't start; the message says why (shown as the page's fallback reason)."""


def _clean(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def upstream(cfg: Config) -> tuple[str, str]:
    """(Lemonade's realtime WebSocket URL, the model) or Unavailable."""
    if ws_connect is None:
        raise Unavailable("the websockets package is missing: run the setup script again")
    model = llm.model_for(cfg, "stt")
    health = llm.lemonade_get(cfg, "health")
    port = health.get("websocket_port")
    if not health:
        raise Unavailable("Lemonade is not answering")
    if not isinstance(port, int):
        raise Unavailable("this Lemonade has no realtime WebSocket (update Lemonade)")
    labels = next((m["labels"] for m in llm.downloaded_model_info(cfg) if m["id"] == model), False)
    if labels is False:
        raise Unavailable(f"{model} is not downloaded (lemonade pull {model})")
    if labels is not None and LABEL not in labels:
        raise Unavailable(f"{model} can't stream; Lemonade labels Whisper models {LABEL}")
    host = urlparse(cfg.lemonade_url).hostname or "localhost"
    host = f"[{host}]" if ":" in host else host
    return f"ws://{host}:{port}/realtime?{urlencode({'model': model})}", model


def status(cfg: Config) -> dict:
    """For the page: whether the 🎙 button can show words live, and if not, why."""
    try:
        _, model = upstream(cfg)
    except (Unavailable, llm.LemonadeError) as e:
        return {"available": False, "reason": str(e)}
    return {"available": True, "model": model}


def _headers() -> dict:
    key = os.environ.get("LEMONADE_API_KEY")
    return {"Authorization": f"Bearer {key}"} if key else {}


def translate(event: dict) -> dict | None:
    """One Lemonade event -> the page's message, or None for the ones the page doesn't need."""
    kind = event.get("type", "")
    if kind == "session.updated":
        return {"type": "ready", "model": (event.get("session") or {}).get("model")}
    if kind == "input_audio_buffer.speech_started":
        return {"type": "speech"}
    if kind == "conversation.item.input_audio_transcription.delta":
        return {"type": "partial", "text": _clean(event.get("delta"))}
    if kind == "conversation.item.input_audio_transcription.completed":
        return {"type": "final", "text": _clean(event.get("transcript"))}
    if kind == "error":
        err = event.get("error")
        message = err.get("message") if isinstance(err, dict) else err
        return {"type": "error", "message": _clean(message) or "Lemonade reported an error"}
    return None


async def relay(browser, url: str, model: str, connect=None) -> None:
    """Pump one dictation: browser audio -> Lemonade, Lemonade's words -> browser. `browser` is a Starlette
    WebSocket that is already accepted. Returns when the browser leaves, after stop + the last words, or on error."""
    connect = connect or ws_connect
    try:
        lemonade = await connect(url, additional_headers=_headers(), open_timeout=10, max_size=2**20)
    except Exception as e:  # noqa: BLE001 - any failure to reach Lemonade means: fall back
        await browser.send_json({"type": "error", "message": f"could not reach Lemonade's realtime socket: {e}"})
        return
    stopped = anyio.Event()
    finished = anyio.Event()

    async def to_lemonade() -> None:
        await lemonade.send(json.dumps({"type": "session.update", "session": {"model": model}}))
        received = 0
        while True:
            msg = await browser.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("bytes") is not None:
                chunk = msg["bytes"]
                if len(chunk) > MAX_FRAME_BYTES or len(chunk) % 2:
                    await browser.send_json({"type": "error", "message": "audio frames must be 16 kHz PCM16"})
                    return
                received += len(chunk)
                if received > MAX_SECONDS * SAMPLE_RATE * 2:
                    await browser.send_json({"type": "error", "message": f"live captions stop after {MAX_SECONDS} s"})
                    return
                audio = base64.b64encode(chunk).decode()
                await lemonade.send(json.dumps({"type": "input_audio_buffer.append", "audio": audio}))
            elif msg.get("text"):
                with contextlib.suppress(ValueError, AttributeError):
                    if json.loads(msg["text"]).get("type") == "stop":
                        stopped.set()
                        await lemonade.send(json.dumps({"type": "input_audio_buffer.commit"}))
                        await finished.wait()
                        return

    async def to_browser() -> None:
        committed = False  # our stop's commit was accepted: its sentence is the next "completed"
        async for raw in lemonade:
            try:
                event = json.loads(raw)
            except (TypeError, ValueError):
                continue
            kind = event.get("type")
            out = translate(event)
            if out:
                await browser.send_json(out)
                if out["type"] == "error":
                    return
            # The commit answers "committed" then "completed", or "cleared" when nothing was left. A "completed"
            # before that is an earlier sentence that ended in a pause, not the last one.
            if stopped.is_set() and kind == "input_audio_buffer.committed":
                committed = True
            elif stopped.is_set() and (
                kind == "input_audio_buffer.cleared"
                or (committed and kind == "conversation.item.input_audio_transcription.completed")
            ):
                await browser.send_json({"type": "done"})  # before finished: that ends the other pump and the group
                finished.set()
                return

    async def stop_timeout() -> None:
        await stopped.wait()
        await anyio.sleep(STOP_WAIT_S)
        if not finished.is_set():
            await browser.send_json({"type": "done"})
            finished.set()

    # anyio, not bare asyncio tasks: the server cancels this whole scope cleanly when the connection goes away.
    failure: Exception | None = None
    try:
        async with anyio.create_task_group() as tg:

            async def until_first_ends(pump) -> None:
                nonlocal failure
                try:
                    await pump()
                except Exception as e:  # noqa: BLE001 - reported to the page, which falls back
                    failure = e
                tg.cancel_scope.cancel()

            tg.start_soon(until_first_ends, to_lemonade)
            tg.start_soon(until_first_ends, to_browser)
            tg.start_soon(stop_timeout)
        if failure is not None:
            with contextlib.suppress(Exception):
                await browser.send_json({"type": "error", "message": f"live captions stopped: {failure}"})
    finally:
        with anyio.CancelScope(shield=True), contextlib.suppress(Exception):
            await lemonade.close()
