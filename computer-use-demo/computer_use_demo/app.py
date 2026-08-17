"""FastAPI backend for the computer use demo.

Replaces the old streamlit entrypoint and the image/http_server.py static
server. Integrates computer_use_demo.loop.sampling_loop and the computer use
tools, exposing them as a streaming chat API, and persists chat history through
the session_manager micro service.

Run with:
    uvicorn computer_use_demo.app:app --host 0.0.0.0 --port 8080
"""

import asyncio
import json
import os
import subprocess
from collections import deque
from typing import Any, cast

import httpx
from anthropic.types.beta import (
    BetaContentBlockParam,
    BetaMessageParam,
    BetaTextBlockParam,
    BetaToolResultBlockParam,
)
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from computer_use_demo.loop import (
    APIProvider,
    ThinkingEffort,
    ThinkingMode,
    sampling_loop,
)
from computer_use_demo.model_config import (
    MODEL_TO_MODEL_CONF,
    PROVIDER_TO_DEFAULT_MODEL_NAME,
    _lookup_model_conf,
)
from computer_use_demo.tools import ToolResult, ToolVersion

SESSION_MANAGER_URL = os.getenv("SESSION_MANAGER_URL", "http://localhost:8000")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

INTERRUPT_TEXT = "(user stopped or interrupted and wrote the following)"
INTERRUPT_TOOL_ERROR = "human stopped or interrupted tool execution"

# Tracks recent API exchanges for the debug logs endpoint.
RECENT_EXCHANGES: deque[dict[str, Any]] = deque(maxlen=50)

_session_locks: dict[str, asyncio.Lock] = {}
_http_client: httpx.AsyncClient | None = None
_busy = False


# --------------------------------------------------------------------------
# Request / response models
# --------------------------------------------------------------------------


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1)
    message: str = Field(min_length=1)
    model: str = PROVIDER_TO_DEFAULT_MODEL_NAME[APIProvider.ANTHROPIC]
    provider: APIProvider = APIProvider.ANTHROPIC
    api_key: str | None = None
    tool_version: ToolVersion | None = None
    max_tokens: int | None = None
    thinking_mode: ThinkingMode | None = None
    thinking_effort: ThinkingEffort = "medium"
    thinking_budget: int | None = None
    system_prompt_suffix: str = ""
    only_n_most_recent_images: int | None = 3
    token_efficient_tools_beta: bool = False


# --------------------------------------------------------------------------
# session_manager client
# --------------------------------------------------------------------------


def _get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(timeout=30.0)
    return _http_client


async def load_history(session_id: str) -> list[dict[str, Any]]:
    """Load saved chat history for a session from the session_manager."""
    url = f"{SESSION_MANAGER_URL}/api/sessions/{session_id}/messages"
    response = await _get_http_client().get(url)
    response.raise_for_status()
    return response.json().get("messages", [])


async def save_history(session_id: str, messages: list[BetaMessageParam]) -> None:
    """Persist the full chat history for a session via the session_manager."""
    url = f"{SESSION_MANAGER_URL}/api/sessions/{session_id}/messages"
    payload = [{"role": m["role"], "content": m["content"]} for m in messages]
    response = await _get_http_client().put(url, json={"messages": payload})
    response.raise_for_status()


# --------------------------------------------------------------------------
# SSE helpers
# --------------------------------------------------------------------------


def _sse(data: dict[str, Any]) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def _lock_for(session_id: str) -> asyncio.Lock:
    lock = _session_locks.get(session_id)
    if lock is None:
        lock = asyncio.Lock()
        _session_locks[session_id] = lock
    return lock


def _tool_result_to_dict(result: ToolResult) -> dict[str, str | None]:
    return {
        "output": result.output,
        "error": result.error,
        "base64_image": result.base64_image,
        "system": result.system,
    }


def _has_orphaned_tool_use(messages: list[BetaMessageParam]) -> bool:
    """True if the previous turn was cut short: its last message is an assistant
    message that requested tools but never received tool results."""
    last_message = messages[-1] if messages else None
    if last_message is None or last_message["role"] != "assistant":
        return False
    content = last_message["content"]
    return isinstance(content, list) and any(
        isinstance(block, dict) and block.get("type") == "tool_use" for block in content
    )


def _maybe_add_interruption_blocks(
    messages: list[BetaMessageParam],
) -> list[BetaContentBlockParam]:
    """Heal an interrupted turn: complete orphaned tool_use calls so the API
    accepts the conversation, mirroring the old streamlit behavior."""
    result: list[BetaContentBlockParam] = []
    last_message = messages[-1]
    content = last_message["content"]
    if isinstance(content, list):
        previous_tool_use_ids = [
            block["id"]
            for block in content
            if isinstance(block, dict) and block["type"] == "tool_use"
        ]
        for tool_use_id in previous_tool_use_ids:
            result.append(
                BetaToolResultBlockParam(
                    tool_use_id=tool_use_id,
                    type="tool_result",
                    content=INTERRUPT_TOOL_ERROR,
                    is_error=True,
                )
            )
    result.append(BetaTextBlockParam(type="text", text=INTERRUPT_TEXT))
    return result


async def _run_turn(
    body: ChatRequest,
    session_id: str,
    queue: asyncio.Queue[dict[str, Any]],
) -> None:
    """Load history, run the sampling loop, persist, and stream events."""
    await queue.put(
        {"type": "start", "session_id": session_id, "message": body.message}
    )

    messages: list[BetaMessageParam] = []
    try:
        messages = [cast(BetaMessageParam, m) for m in await load_history(session_id)]
    except Exception as e:  # noqa: BLE001
        await queue.put({"type": "error", "message": f"Failed to load history: {e}"})
        return

    interrupt_blocks = (
        _maybe_add_interruption_blocks(messages)
        if _has_orphaned_tool_use(messages)
        else []
    )
    messages.append(
        {
            "role": "user",
            "content": [
                *interrupt_blocks,
                BetaTextBlockParam(type="text", text=body.message),
            ],
        }
    )

    model_conf = _lookup_model_conf(body.model)
    tool_version = body.tool_version or model_conf.tool_version
    max_tokens = body.max_tokens or model_conf.default_output_tokens
    thinking_mode = body.thinking_mode or model_conf.thinking_modes[0]
    if thinking_mode not in model_conf.thinking_modes:
        thinking_mode = model_conf.thinking_modes[0]

    def output_callback(block: BetaContentBlockParam) -> None:
        queue.put_nowait({"type": "assistant_block", "block": block})

    def tool_output_callback(result: ToolResult, tool_use_id: str) -> None:
        queue.put_nowait(
            {
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "result": _tool_result_to_dict(result),
            }
        )

    def api_response_callback(
        request: httpx.Request,
        response: httpx.Response | object | None,
        error: Exception | None,
    ) -> None:
        req_body = None
        try:
            req_body = request.read().decode(errors="replace")
        except Exception:  # noqa: BLE001
            pass
        exchange: dict[str, Any] = {
            "method": request.method,
            "url": str(request.url),
            "request_headers": dict(request.headers),
            "request_body": req_body,
            "status_code": response.status_code
            if isinstance(response, httpx.Response)
            else None,
            "response_headers": dict(response.headers)
            if isinstance(response, httpx.Response)
            else None,
            "response_body": response.text
            if isinstance(response, httpx.Response)
            else None,
            "error": str(error) if error else None,
        }
        RECENT_EXCHANGES.appendleft(exchange)
        if error:
            queue.put_nowait({"type": "api_error", "message": str(error)})

    try:
        final_messages = await sampling_loop(
            system_prompt_suffix=body.system_prompt_suffix,
            model=body.model,
            provider=body.provider,
            messages=messages,
            output_callback=output_callback,
            tool_output_callback=tool_output_callback,
            api_response_callback=api_response_callback,
            api_key=body.api_key or ANTHROPIC_API_KEY,
            only_n_most_recent_images=body.only_n_most_recent_images,
            tool_version=tool_version,
            max_tokens=max_tokens,
            thinking_mode=thinking_mode,
            thinking_effort=body.thinking_effort,
            thinking_budget=body.thinking_budget,
            token_efficient_tools_beta=body.token_efficient_tools_beta,
        )
    except asyncio.CancelledError:
        await asyncio.shield(_save_best_effort(session_id, messages))
        raise
    except Exception as e:  # noqa: BLE001
        await queue.put({"type": "error", "message": str(e)})
        await _save_best_effort(session_id, messages)
        return

    await _save_best_effort(session_id, final_messages)
    await queue.put(
        {"type": "done", "session_id": session_id, "messages": final_messages}
    )


async def _save_best_effort(session_id: str, messages: list[BetaMessageParam]) -> None:
    try:
        await save_history(session_id, messages)
    except Exception as e:  # noqa: BLE001
        print(f"Failed to save history for {session_id}: {e}")  # noqa: T201


async def _chat_events(body: ChatRequest, session_id: str):
    """SSE generator: runs one agent turn under the per-session lock."""
    global _busy
    async with _lock_for(session_id):
        _busy = True
        try:
            queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
            task = asyncio.create_task(_run_turn(body, session_id, queue))
            try:
                while True:
                    event = await queue.get()
                    yield _sse(event)
                    if event["type"] in ("done", "error"):
                        break
            finally:
                if not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
        finally:
            _busy = False


# --------------------------------------------------------------------------
# App
# --------------------------------------------------------------------------


app = FastAPI(title="Computer Use Demo", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/status")
async def status() -> dict[str, Any]:
    """Indicate whether this container is busy (live chat / background loop)."""
    return {"busy": _busy}


@app.get("/api/models")
async def list_models() -> dict[str, Any]:
    return {
        "defaults": {
            provider.value: name
            for provider, name in PROVIDER_TO_DEFAULT_MODEL_NAME.items()
        },
        "models": {
            model: {
                "tool_version": conf.tool_version,
                "max_output_tokens": conf.max_output_tokens,
                "default_output_tokens": conf.default_output_tokens,
                "thinking_modes": list(conf.thinking_modes),
            }
            for model, conf in MODEL_TO_MODEL_CONF.items()
        },
    }


@app.post("/api/chat")
async def chat(body: ChatRequest) -> StreamingResponse:
    """Run one agent turn for a session and stream events via Server-Sent Events."""
    return StreamingResponse(
        _chat_events(body, body.session_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/sessions")
async def list_sessions() -> dict[str, Any]:
    """List all chat sessions via the session_manager micro service."""
    url = f"{SESSION_MANAGER_URL}/api/sessions"
    response = await _get_http_client().get(url)
    response.raise_for_status()
    return response.json()


@app.get("/api/sessions/{session_id}/history")
async def get_history(session_id: str) -> dict[str, Any]:
    """Load the saved chat history for a session."""
    messages = await load_history(session_id)
    return {"session_id": session_id, "messages": messages}


@app.delete("/api/sessions/{session_id}")
async def delete_history(session_id: str) -> JSONResponse:
    """Delete a session and its saved history."""
    url = f"{SESSION_MANAGER_URL}/api/sessions/{session_id}"
    response = await _get_http_client().delete(url)
    if response.status_code == 404:
        return JSONResponse({"session_id": session_id, "deleted": False})
    response.raise_for_status()
    return JSONResponse(response.json())


@app.get("/api/logs")
async def get_logs() -> dict[str, Any]:
    """Recent HTTP API exchanges for debugging."""
    return {"exchanges": list(RECENT_EXCHANGES)}


@app.post("/api/reset")
async def reset() -> dict[str, str]:
    """Reset the desktop environment, mirroring the old streamlit reset button."""
    subprocess.run("pkill Xvfb; pkill tint2", shell=True)  # noqa: ASYNC221, T201
    await asyncio.sleep(1)
    if os.path.exists("./start_all.sh"):
        subprocess.run("./start_all.sh", shell=True)  # noqa: ASYNC221, T201
    return {"status": "ok"}



