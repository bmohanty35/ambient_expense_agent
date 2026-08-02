# ruff: noqa
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import re
from typing import Any

from google.adk.agents.context import Context
from google.adk.apps import App, ResumabilityConfig
from google.adk.events.event import Event
from google.adk.events.event_actions import EventActions
from google.adk.events.request_input import RequestInput
from google.adk.workflow import START, Edge, FunctionNode, Workflow
from google.genai import types


def classify_expense(node_input: Any) -> Event:
    """Classifies expense input based on amount threshold ($100)."""
    text = ""
    if hasattr(node_input, "text"):
        text = node_input.text
    elif isinstance(node_input, str):
        text = node_input
    elif isinstance(node_input, dict):
        text = str(node_input.get("amount", node_input))
    else:
        text = str(node_input)

    numbers = re.findall(r"\d+(?:\.\d+)?", text)
    amount = float(numbers[0]) if numbers else 0.0

    if amount < 100.0:
        return Event(
            output={"amount": amount, "description": text},
            actions=EventActions(route="auto"),
        )
    else:
        return Event(
            output={"amount": amount, "description": text},
            actions=EventActions(route="review"),
        )


def auto_approve(node_input: Any):
    """Automatically approves expenses under $100."""
    amount = (
        node_input.get("amount", 0.0) if isinstance(node_input, dict) else node_input
    )
    msg = f"Expense of ${amount:.2f} automatically approved (under $100)."
    yield Event(
        content=types.Content(role="model", parts=[types.Part.from_text(text=msg)])
    )
    yield Event(output=msg)


async def review_agent(ctx: Context, node_input: Any):
    """Handles expenses of $100 or more requiring human review via RequestInput.

    On first call: yields a RequestInput interrupt keyed 'approval'.
    On resume: ADK stores the FunctionResponse payload in ctx.resume_inputs['approval']
    as a dict like {'response': 'yes'}. We extract the string from that dict.
    """
    amount = (
        node_input.get("amount", 0.0) if isinstance(node_input, dict) else node_input
    )

    if not ctx.resume_inputs:
        yield RequestInput(
            interrupt_id="approval",
            message=f"Expense of ${amount:.2f} requires manager review. Approve? (yes/no):",
        )
        return

    # ADK stores resume payload as a dict keyed by interrupt_id.
    # The value is itself a dict e.g. {'response': 'yes'} — unwrap it.
    val = ctx.resume_inputs.get("approval")
    if val is None and ctx.resume_inputs:
        val = list(ctx.resume_inputs.values())[0]
    if isinstance(val, dict):
        decision = (
            str(val.get("response", list(val.values())[0] if val else ""))
            .strip()
            .lower()
        )
    else:
        decision = str(val).strip().lower()

    if decision in ["yes", "approve", "approved"]:
        res_text = f"Expense of ${amount:.2f} approved by manager."
    else:
        res_text = f"Expense of ${amount:.2f} rejected by manager."

    yield Event(
        content=types.Content(role="model", parts=[types.Part.from_text(text=res_text)])
    )
    yield Event(output=res_text)


classify_node = FunctionNode(name="classify_expense", func=classify_expense)
auto_approve_node = FunctionNode(name="auto_approve", func=auto_approve)
# rerun_on_resume=True is REQUIRED: without it, ADK treats the user's
# FunctionResponse as the node's final output and never calls review_agent again.
review_agent_node = FunctionNode(
    name="review_agent", func=review_agent, rerun_on_resume=True
)

root_agent = Workflow(
    name="root_agent",
    description="Ambient Expense Agent graph workflow.",
    edges=[
        Edge(from_node=START, to_node=classify_node),
        Edge(from_node=classify_node, to_node=auto_approve_node, route="auto"),
        Edge(from_node=classify_node, to_node=review_agent_node, route="review"),
    ],
)

app = App(
    root_agent=root_agent,
    name="app",
    resumability_config=ResumabilityConfig(is_resumable=True),
)
