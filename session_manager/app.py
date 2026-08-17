"""FastAPI micro service that persists chat history (text + images) to Postgres.

Manages the lifecycle of computer_use containers: each live chat session
gets its own isolated container.  The frontend is served as static files
from this service.

Run from this directory with:
    uvicorn app:app --host 0.0.0.0 --port 8000
"""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

import docker as docker_sdk
import httpx
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncSession

import repository
from config.logger import logger
from db import get_session, init_db
from schemas import (
    HistoryResponse,
    MessageOut,
    SaveHistoryRequest,
    SessionSummary,
)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

COMPUTER_USE_IMAGE = os.getenv("COMPUTER_USE_IMAGE", "computer_use:latest")
HOST_GATEWAY = os.getenv("HOST_GATEWAY", "host.docker.internal")
SM_PORT = int(os.getenv("SESSION_MANAGER_PORT", "8000"))
READY_TIMEOUT = int(os.getenv("CONTAINER_READY_TIMEOUT", "90"))
_ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")


# ---------------------------------------------------------------------------
# Per-session container manager (in-memory tracking)
# ---------------------------------------------------------------------------


class ContainerManager:
    """Create, track and destroy per-session computer_use containers."""

    def __init__(self) -> None:
        self._map: dict[str, dict] = {}

    # -- helpers ------------------------------------------------------------

    def _docker(self) -> docker_sdk.DockerClient:
        return docker_sdk.from_env()

    # -- public API ---------------------------------------------------------

    async def get_info(self, session_id: str) -> dict | None:
        """Return container info for *session_id*, or ``None``."""
        info = self._map.get(session_id)
        if info is None:
            # In-memory map cleared (e.g. restart) — try to adopt by name.
            info = await self._adopt_by_name(session_id)
            if info is None:
                return None
        try:
            container = await asyncio.to_thread(
                self._docker().containers.get, info["container_id"]
            )
            if container.status != "running":
                self._map.pop(session_id, None)
                return None
        except docker_sdk.errors.NotFound:
            self._map.pop(session_id, None)
            return None
        return info

    async def _adopt_by_name(self, session_id: str) -> dict | None:
        """Look for a running container named for *session_id* and adopt it."""
        short = session_id[:12].replace("/", "-")
        name = f"computer_use_{short}"
        try:
            container = await asyncio.to_thread(
                self._docker().containers.get, name
            )
            if container.status != "running":
                return None
            await asyncio.to_thread(container.reload)
            api_port = int(container.ports["8080/tcp"][0]["HostPort"])
            vnc_port = int(container.ports["6080/tcp"][0]["HostPort"])
            api_url = f"http://{HOST_GATEWAY}:{api_port}"
            started_at = container.attrs.get("State", {}).get("StartedAt", "")
            info: dict = {
                "container_id": container.id,
                "container_name": name,
                "api_port": api_port,
                "vnc_port": vnc_port,
                "api_url": api_url,
                "started_at": started_at,
                "status": "idle",
            }
            self._map[session_id] = info
            logger.info("Adopted existing container %s for session %s", name, session_id)
            return info
        except docker_sdk.errors.NotFound:
            return None

    async def create(self, session_id: str) -> dict:
        """Spin up a fresh computer_use container for *session_id*."""
        client = self._docker()
        short = session_id[:12].replace("/", "-")
        name = f"computer_use_{short}"

        env = {
            "SESSION_MANAGER_URL": f"http://{HOST_GATEWAY}:{SM_PORT}",
        }
        if _ANTHROPIC_API_KEY:
            env["ANTHROPIC_API_KEY"] = _ANTHROPIC_API_KEY

        container = await asyncio.to_thread(
            client.containers.run,
            COMPUTER_USE_IMAGE,
            name=name,
            detach=True,
            remove=True,
            environment=env,
            ports={
                "8080/tcp": None,  # FastAPI
                "6080/tcp": None,  # noVNC
            },
        )

        await asyncio.to_thread(container.reload)
        api_port = int(container.ports["8080/tcp"][0]["HostPort"])
        vnc_port = int(container.ports["6080/tcp"][0]["HostPort"])
        api_url = f"http://{HOST_GATEWAY}:{api_port}"
        started_at = container.attrs.get("State", {}).get("StartedAt", "")

        ready = await self._wait_ready(api_url)
        if not ready:
            await asyncio.to_thread(container.stop, timeout=5)
            raise RuntimeError(f"Container {name} did not become ready within {READY_TIMEOUT}s")

        info: dict = {
            "container_id": container.id,
            "container_name": name,
            "api_port": api_port,
            "vnc_port": vnc_port,
            "api_url": api_url,
            "started_at": started_at,
            "status": "idle",
        }
        self._map[session_id] = info
        logger.info("Created container %s for session %s", name, session_id)
        return info

    async def destroy(self, session_id: str) -> None:
        """Stop and remove the container for *session_id*."""
        info = self._map.pop(session_id, None)
        if info is None:
            return
        try:
            container = await asyncio.to_thread(
                self._docker().containers.get, info["container_id"]
            )
            await asyncio.to_thread(container.stop, timeout=5)
        except docker_sdk.errors.NotFound:
            pass
        except Exception as exc:  # noqa: BLE001
            logger.warning("Error destroying container for %s: %s", session_id, exc)

    async def is_busy(self, session_id: str) -> bool | None:
        """Return busy state of the container, or ``None`` if no container."""
        info = await self.get_info(session_id)
        if info is None:
            return None
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{info['api_url']}/api/status")
                return resp.json().get("busy", False)
        except Exception:  # noqa: BLE001
            return None

    async def _wait_ready(self, api_url: str) -> bool:
        deadline = asyncio.get_event_loop().time() + READY_TIMEOUT
        async with httpx.AsyncClient(timeout=5.0) as client:
            while asyncio.get_event_loop().time() < deadline:
                try:
                    resp = await client.get(f"{api_url}/health")
                    if resp.status_code == 200:
                        return True
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(2)
        return False


_container_mgr = ContainerManager()


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    yield


app = FastAPI(title="session_manager", version="0.2.0", lifespan=lifespan)


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Session CRUD
# ---------------------------------------------------------------------------


@app.get("/api/sessions", summary="List all chat sessions")
async def list_sessions(
    session: AsyncSession = Depends(get_session),
) -> dict:
    rows = await repository.list_sessions(session)
    results = []
    for row in rows:
        info = await _container_mgr.get_info(row["session_id"])
        results.append(
            SessionSummary(
                session_id=row["session_id"],
                message_count=row["message_count"],
                updated_at=row["updated_at"],
                last_preview=row["last_preview"],
                vnc_port=info["vnc_port"] if info else None,
                api_port=info["api_port"] if info else None,
                container_name=info["container_name"] if info else None,
                container_started_at=info.get("started_at") if info else None,
                container_status=info["status"] if info else None,
            ).model_dump()
        )
    return {"sessions": results}


@app.post("/api/sessions/{session_id}", summary="Create an empty session")
async def create_session(
    session_id: str,
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    if not session_id:
        return JSONResponse({"error": "session_id required"}, status_code=400)
    await repository.create_session(session, session_id)
    return JSONResponse({"session_id": session_id, "created": True})


@app.get(
    "/api/sessions/{session_id}/messages",
    response_model=HistoryResponse,
    summary="Load chat history for a session",
)
async def load_history(
    session_id: str, session: AsyncSession = Depends(get_session)
) -> HistoryResponse:
    messages = await repository.get_messages(session, session_id)
    return HistoryResponse(
        session_id=session_id,
        messages=[MessageOut(**message) for message in messages],
    )


@app.put(
    "/api/sessions/{session_id}/messages",
    summary="Save/replace chat history for a session",
)
async def save_history(
    session_id: str,
    body: SaveHistoryRequest,
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    messages = [message.model_dump() for message in body.messages]
    await repository.save_messages(session, session_id, messages)
    return JSONResponse({"session_id": session_id, "saved": len(messages)})


@app.post(
    "/api/sessions/{session_id}/messages",
    summary="Append messages to a session's chat history",
)
async def append_history(
    session_id: str,
    body: SaveHistoryRequest,
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    messages = [message.model_dump() for message in body.messages]
    await repository.append_messages(session, session_id, messages)
    return JSONResponse({"session_id": session_id, "appended": len(messages)})


@app.delete("/api/sessions/{session_id}", summary="Delete a session and its history")
async def delete_history(
    session_id: str, session: AsyncSession = Depends(get_session)
) -> JSONResponse:
    await _container_mgr.destroy(session_id)
    deleted = await repository.delete_session(session, session_id)
    if not deleted:
        return JSONResponse(
            {"session_id": session_id, "deleted": False}, status_code=404
        )
    return JSONResponse({"session_id": session_id, "deleted": True})


# ---------------------------------------------------------------------------
# Container status for a specific session
# ---------------------------------------------------------------------------


@app.get("/api/sessions/{session_id}/status")
async def session_container_status(session_id: str) -> dict:
    info = await _container_mgr.get_info(session_id)
    if info is None:
        return {"session_id": session_id, "container": None}
    return {
        "session_id": session_id,
        "container": {
            "status": info["status"],
            "vnc_port": info["vnc_port"],
            "api_port": info["api_port"],
        },
    }


@app.post(
    "/api/sessions/{session_id}/container",
    summary="Ensure a container exists for a session, creating one if needed",
)
async def ensure_container(session_id: str) -> JSONResponse:
    """Idempotent: return existing container info or create a new one."""
    info = await _container_mgr.get_info(session_id)
    if info is not None:
        return JSONResponse(
            {
                "session_id": session_id,
                "vnc_port": info["vnc_port"],
                "api_port": info["api_port"],
                "status": info["status"],
            }
        )
    try:
        info = await _container_mgr.create(session_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            {"error": f"Failed to start container: {exc}"},
            status_code=503,
        )
    return JSONResponse(
        {
            "session_id": session_id,
            "vnc_port": info["vnc_port"],
            "api_port": info["api_port"],
            "status": info["status"],
        }
    )


# ---------------------------------------------------------------------------
# Bootstrap log
# ---------------------------------------------------------------------------

logger.debug("session_manager app ready")


# ---------------------------------------------------------------------------
# Static files — mount LAST so every explicit route above takes priority
# ---------------------------------------------------------------------------

_static_dir = Path(__file__).resolve().parent / "static_content"
if _static_dir.exists():
    app.mount("/", StaticFiles(directory=_static_dir, html=True), name="static")
