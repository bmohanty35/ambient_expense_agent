"""Standalone Manager Dashboard for the deployed Expense Agent Runtime."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import vertexai
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from google.adk.sessions import VertexAiSessionService
from pydantic import BaseModel, Field
from vertexai import agent_engines
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware


APP_NAME = "app"
USER_ID = "default-user"
ROOT_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = ROOT_DIR.parent


@dataclass(frozen=True)
class Settings:
    project: str
    location: str
    runtime_resource: str
    runtime_id: str


class ActionRequest(BaseModel):
    approved: bool
    interrupt_id: str = Field(min_length=1)


def _read_workspace_env() -> dict[str, str]:
    """Reads only dashboard-relevant non-secret values from the workspace .env."""
    values: dict[str, str] = {}
    env_path = WORKSPACE_DIR / ".env"
    if not env_path.exists():
        return values
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        if key.strip() in {"GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "AGENT_RUNTIME_ID"}:
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def get_settings() -> Settings:
    workspace_env = _read_workspace_env()
    project = os.getenv("GOOGLE_CLOUD_PROJECT") or workspace_env.get("GOOGLE_CLOUD_PROJECT")
    location = (
        os.getenv("GOOGLE_CLOUD_LOCATION")
        or workspace_env.get("GOOGLE_CLOUD_LOCATION")
        or "us-west1"
    )
    runtime_resource = os.getenv("AGENT_RUNTIME_ID") or workspace_env.get("AGENT_RUNTIME_ID")

    if not runtime_resource:
        metadata_path = WORKSPACE_DIR / "deployment_metadata.json"
        if metadata_path.exists():
            runtime_resource = json.loads(metadata_path.read_text(encoding="utf-8")).get(
                "remote_agent_runtime_id"
            )

    if not project or not runtime_resource:
        raise RuntimeError(
            "GOOGLE_CLOUD_PROJECT and AGENT_RUNTIME_ID (or deployment_metadata.json) are required."
        )

    runtime_id = runtime_resource.rsplit("/", maxsplit=1)[-1]
    if "/" not in runtime_resource:
        runtime_resource = (
            f"projects/{project}/locations/{location}/reasoningEngines/{runtime_id}"
        )
    return Settings(project, location, runtime_resource, runtime_id)


def get_session_service(settings: Settings) -> VertexAiSessionService:
    return VertexAiSessionService(
        project=settings.project,
        location=settings.location,
        agent_engine_id=settings.runtime_id,
    )


def _event_dict(event: Any) -> dict[str, Any]:
    """Convert ADK's public Pydantic Event model to its JSON wire shape."""
    return event.model_dump(mode="json", by_alias=True, exclude_none=True)


def find_pending_interrupts(events: list[Any]) -> list[dict[str, Any]]:
    """Match HITL FunctionCalls to FunctionResponses by their interrupt IDs."""
    calls: dict[str, dict[str, Any]] = {}
    responses: set[str] = set()

    for event in events:
        content = _event_dict(event).get("content", {})
        for part in content.get("parts", []):
            function_call = part.get("functionCall")
            if function_call and function_call.get("name") == "adk_request_input":
                interrupt_id = function_call.get("id")
                if interrupt_id:
                    calls[interrupt_id] = function_call

            function_response = part.get("functionResponse")
            if function_response and function_response.get("name") == "adk_request_input":
                interrupt_id = function_response.get("id")
                if interrupt_id:
                    responses.add(interrupt_id)

    pending: list[dict[str, Any]] = []
    for interrupt_id, function_call in calls.items():
        if interrupt_id in responses:
            continue
        args = function_call.get("args") or {}
        pending.append(
            {
                "interrupt_id": interrupt_id,
                "expense_payload": args.get("payload") or args,
                "approval_status": "pending",
            }
        )
    return pending


app = FastAPI(title="Expense Agent Manager Dashboard")

# Respect X-Forwarded-Proto from Cloud Run so url_for()
# generates HTTPS URLs.
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="*")
app.mount("/static", StaticFiles(directory=ROOT_DIR / "static"), name="static")
templates = Jinja2Templates(directory=ROOT_DIR / "templates")


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "index.html")


@app.get("/api/pending")
async def list_pending() -> dict[str, list[dict[str, Any]]]:
    try:
        settings = get_settings()
        service = get_session_service(settings)
        sessions = await service.list_sessions(app_name=APP_NAME, user_id=USER_ID)
        pending: list[dict[str, Any]] = []
        for session_summary in sessions.sessions:
            session = await service.get_session(
                app_name=APP_NAME,
                user_id=USER_ID,
                session_id=session_summary.id,
            )
            if not session:
                continue
            for interrupt in find_pending_interrupts(session.events):
                pending.append({"session_id": session.id, **interrupt})
        return {"pending": pending}
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"Unable to load pending reviews: {error}") from error


@app.post("/api/action/{session_id}")
async def take_action(session_id: str, action: ActionRequest) -> dict[str, Any]:
    """Resume the deployed ADK workflow with the documented FunctionResponse."""
    try:
        settings = get_settings()
        service = get_session_service(settings)
        session = await service.get_session(
            app_name=APP_NAME, user_id=USER_ID, session_id=session_id
        )
        if not session:
            raise HTTPException(status_code=404, detail="Session not found for default-user.")

        # The deployed ADK runtime consumes this Content-compatible dictionary.
        message = {
            "role": "user",
            "parts": [
                {
                    "function_response": {
                        "id": action.interrupt_id,
                        "name": "adk_request_input",
                        "response": {"approved": action.approved},
                    }
                }
            ],
        }
        vertexai.init(project=settings.project, location=settings.location)
        runtime = agent_engines.get(settings.runtime_resource)
        event_count = 0
        async for _event in runtime.async_stream_query(
            message=message, user_id=USER_ID, session_id=session_id
        ):
            event_count += 1

        return {
            "session_id": session_id,
            "interrupt_id": action.interrupt_id,
            "approved": action.approved,
            "approval_status": "resumed",
            "events_received": event_count,
        }
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"Unable to resume review: {error}") from error
