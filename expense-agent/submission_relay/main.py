"""Cloud Run relay from raw Pub/Sub expense events to an ADK Agent Runtime."""

from __future__ import annotations

import asyncio
import json
import os
from functools import lru_cache

from fastapi import FastAPI, HTTPException, Request, Response
from google.cloud import aiplatform_v1
from pydantic import BaseModel, Field, ValidationError

USER_ID = "default-user"


class ExpenseEvent(BaseModel):
    amount: float = Field(ge=0)
    submitter: str
    category: str
    description: str
    date: str


@lru_cache
def settings() -> tuple[str, str, str]:
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    location = os.getenv("GOOGLE_CLOUD_LOCATION", "us-west1")
    runtime_id = os.environ["AGENT_RUNTIME_ID"]

    resource = (
        runtime_id
        if "/" in runtime_id
        else f"projects/{project}/locations/{location}/reasoningEngines/{runtime_id}"
    )

    return project, location, resource


def agent_message(expense: ExpenseEvent) -> str:
    """Convert the expense into the chat payload expected by the ADK agent."""
    return json.dumps(
        {
            "amount": expense.amount,
            "submitter": expense.submitter,
            "category": expense.category,
            "description": expense.description,
            "date": expense.date,
        }
    )


def invoke_async_stream_query(*, location: str, resource: str, message: str) -> None:
    """Invoke the deployed ADK async_stream_query method."""

    client = aiplatform_v1.ReasoningEngineExecutionServiceClient(
        client_options={
            "api_endpoint": f"{location}-aiplatform.googleapis.com"
        }
    )

    request = aiplatform_v1.StreamQueryReasoningEngineRequest(
        name=resource,
        input={
            "message": message,
            "user_id": USER_ID,
        },
        class_method="async_stream_query",
    )

    for _ in client.stream_query_reasoning_engine(request=request):
        pass


app = FastAPI(title="Expense Agent Pub/Sub Relay")


@app.post("/pubsub", status_code=204)
async def receive_pubsub(request: Request) -> Response:
    """Receive an unwrapped Pub/Sub message."""

    raw_body = await request.body()

    print("========== RAW BYTES ==========", flush=True)
    print(repr(raw_body), flush=True)

    print("========== DECODED ==========", flush=True)
    print(raw_body.decode("utf-8", errors="replace"), flush=True)

    print("========== HEADERS ==========", flush=True)
    print(dict(request.headers), flush=True)

    parsed_json = None

    try:
        parsed_json = json.loads(raw_body)

        #
        # Support BOTH:
        #
        # 1. Raw Pub/Sub JSON
        # {
        #   "amount":250,
        #   ...
        # }
        #
        # 2. Codelab envelope
        # {
        #   "input":{
        #      "message":"{\"amount\":250,...}"
        #   }
        # }
        #
        expense_payload = parsed_json

        if (
            isinstance(parsed_json, dict)
            and "input" in parsed_json
            and isinstance(parsed_json["input"], dict)
            and "message" in parsed_json["input"]
        ):
            message = parsed_json["input"]["message"]

            if isinstance(message, str):
                expense_payload = json.loads(message)
            else:
                expense_payload = message

        expense = ExpenseEvent.model_validate(expense_payload)

        print("========== VALIDATED EXPENSE ==========", flush=True)
        print(expense.model_dump(), flush=True)

    except (json.JSONDecodeError, ValidationError) as error:

        print(
            json.dumps(
                {
                    "event": "invalid_pubsub_payload",
                    "content_type": request.headers.get("content-type"),
                    "raw_request_body": raw_body.decode(
                        "utf-8",
                        errors="replace",
                    ),
                    "parsed_json": parsed_json,
                    "validation_error": str(error),
                },
                default=str,
            ),
            flush=True,
        )

        raise HTTPException(
            status_code=400,
            detail=f"Invalid expense event: {error}",
        ) from error

    try:
        _, location, resource = settings()

        await asyncio.to_thread(
            invoke_async_stream_query,
            location=location,
            resource=resource,
            message=agent_message(expense),
        )

        print("========== AGENT INVOKED ==========", flush=True)

        return Response(status_code=204)

    except KeyError as error:
        raise HTTPException(
            status_code=500,
            detail=f"Missing environment variable: {error}",
        ) from error

    except Exception as error:
        print("========== AGENT ERROR ==========", flush=True)
        print(str(error), flush=True)

        raise HTTPException(
            status_code=503,
            detail=f"Agent Runtime invocation failed: {error}",
        ) from error