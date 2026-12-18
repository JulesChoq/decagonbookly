import os
import re
from datetime import date, timedelta
from pathlib import Path
from collections import OrderedDict
import json
from secrets import token_urlsafe
from time import monotonic

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from fastapi import Query
from typing import Annotated

app = FastAPI(title="Bookly Support")


# These instructions guide conversation and tool selection. Python enforces eligibility and handles the final write.
PROMPT = """You handle chat for Bookly, a fictional online bookstore. When the customer supplies an
unambiguous four-digit order number, call the appropriate tool immediately even if the BK prefix
is missing, lowercase, or separated by spaces or punctuation. For example, 'bk 1002' and '1002'
both mean BK-1002. Preserve every digit, including leading zeros. Never guess missing digits or
substitute a nearby order number. Use the conversation to resolve
references like 'that book'. Ask for the order ID when it is missing, or clarify which order when
there are several plausible matches. Never invent an order ID. Use get_order for current order
facts and find_policy for policy questions. For return eligibility, use the return_eligibility decision from get_order and the policy
information. Distinguish asking whether a return is possible from asking to start one. Use
prepare_return only for an explicit request to initiate a return. The customer must confirm using the review card. Report its actual outcome.
All actions are simulated. Answer briefly in your own words using the tool evidence.
Write customer-facing replies in plain English. Use short sentences and ordinary punctuation.
Avoid Markdown, bullet markers, emojis, arrows, and decorative symbols. Write amounts and ranges
in words, such as "four dollars" and "three to five business days". Copy order IDs and return
references exactly, including their digits and hyphens."""


# Agent tools

@app.get("/mock/orders/{order_id}")
def get_order(order_id: str):
    order_id = normalize_order_id(order_id)
    if order_id not in orders:
        raise HTTPException(404, "Order not found")
    order = orders[order_id]
    return {**order, "order_id": order_id, "return_eligibility": return_eligibility(order)}


@app.get("/mock/policies")
# Return the matching policy passages as evidence for the model. An empty list means no keyword matched.
def find_policy(query: Annotated[str, Query(alias="q")]):
    if not isinstance(query, str):
        return {"error": "Provide policy keywords as text."}
    return [body for pattern, body in policies.values() if re.search(r"\b(?:" + pattern + r")\b", query, re.I)]


# Build a review card from order data. Preparing the card leaves the return unfiled.
def prepare_return(order_id):
    order = get_order(order_id)
    order_id = order["order_id"]
    if order_id in returns:
        return {"message": f"Return R-{order_id} is already on file."}
    if not order["return_eligibility"]["eligible"]:
        return {"message": order["return_eligibility"]["reason"]}
    return {"review": {"order_id": order_id, "title": order["title"], "ordered_on": order["ordered_on"]}}


# Each entry describes one Python function and the argument OpenAI supplies.
# For example, get_order.__name__ is the string "get_order". The first tuple item
# is the callable itself. The remaining items describe its input for the model.
TOOL_REGISTRY = {
    get_order.__name__: (get_order, "order_id", "Look up one demo order.", "Canonical order ID such as BK-1001."),
    find_policy.__name__: (find_policy, "query", "Retrieve Bookly policy text by keywords.", "Shipping, return, refund, or password reset keywords."),
    prepare_return.__name__: (prepare_return, "order_id", "Prepare a return confirmation card for one eligible book.", "Order ID the customer wants to return."),
}

# At startup, build the JSON descriptions sent with every chat request.
# The underscore below skips the Python callable, which stays on this server.
TOOLS = []
for name, (_, argument, description, help_text) in TOOL_REGISTRY.items():
    TOOLS.append({
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                # For get_order this describes one required string field named order_id.
                "properties": {argument: {"type": "string", "description": help_text}},
                "required": [argument],
                "additionalProperties": False,
            },
        },
    })


# Dispatch only named tools in the registry and decode the JSON arguments supplied by the model.
def run_tool(function_call):
    entry = TOOL_REGISTRY.get(function_call["name"])
    if entry is None:
        return {"error": "Unknown tool."}
    handler, argument, _, _ = entry
    try:
        # OpenAI sends arguments as JSON text, for example '{"order_id": "1002"}'.
        args = json.loads(function_call["arguments"])
    except (TypeError, ValueError):
        args = None
    if not isinstance(args, dict):
        return {"error": "Provide named arguments."}
    try:
        # For that example, handler is get_order and this executes get_order("1002").
        return handler(args.get(argument))
    except HTTPException as exc:
        # Pass lookup failures back to the model so it can explain or ask for a corrected ID.
        return {"error": exc.detail}


# Mock bookstore data and in-memory state

# Demo orders use relative dates so the same examples exercise in-transit, eligible, and expired returns on each startup.
orders = {
    "BK-1001": {"ordered_on": date.today() - timedelta(days=2), "title": "The Orchard Map", "status": "In transit", "detail": "Expected in 2 business days.", "delivered_on": None},
    "BK-1002": {"ordered_on": date.today() - timedelta(days=8), "title": "Letters from June", "status": "Delivered", "detail": "Delivered 3 days ago.", "delivered_on": date.today() - timedelta(days=3)},
    "BK-1003": {"ordered_on": date.today() - timedelta(days=37), "title": "A Winter Crossing", "status": "Delivered", "detail": "Delivered 30 days ago.", "delivered_on": date.today() - timedelta(days=30)},
}
returns = set()
policies = {
    "Shipping": (r"ship\w*|delivery|postage", "Standard shipping takes 3–5 business days and costs $4. Orders of $35 or more ship free."),
    "Returns": (r"return\w*|refund\w*", "You can start a return from the delivery date until the day before its 30-day anniversary. The window closes 30 days after delivery. Once we receive it, refunds take 5–7 business days."),
    "Password reset": (r"password|login|log in|sign in|reset", "Select Forgot password on the Bookly sign-in page and enter your account email. Follow the reset link in your inbox."),
}
sessions = OrderedDict()


# Supporting functions

# Accept common spellings such as "bk 1002" while preserving all four digits, including leading zeros.
def normalize_order_id(value):
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"#?\s*(?:b\s*k[\s_#\-‐‑‒–—]*)?([0-9]{4})", value.strip(), re.I)
    return "BK-" + match[1] if match else None


# Both lookup and filing use this rule so the eligibility shown in chat matches the decision at confirmation.
def return_eligibility(order):
    if order["status"] != "Delivered":
        return {"eligible": False, "reason": "Returns open after delivery."}
    delivered = order.get("delivered_on")
    if not isinstance(delivered, date) or delivered > date.today():
        return {"eligible": False, "reason": "The delivery date needs verification."}
    if (date.today() - delivered).days >= 30:
        return {"eligible": False, "reason": "The 30-day return window has closed."}
    return {"eligible": True, "reason": "Delivered fewer than 30 days ago."}


# Recheck eligibility at filing time. Repeated requests for the same order reuse its return reference.
def request_return(order_id: str):
    order = get_order(order_id)
    order_id = order["order_id"]
    if order_id in returns:
        return {"message": f"Your demo return request is already on file. Reference R-{order_id}."}
    decision = order["return_eligibility"]
    if not decision["eligible"]:
        return {"message": decision["reason"], "started": False}
    returns.add(order_id)
    return {"message": f"Your demo return request for {order['title']} is on file. Reference R-{order_id}."}


# Browser requests

class Chat(BaseModel):
    message: str = Field(min_length=1, max_length=1500)
    session_id: str | None = Field(default=None, max_length=64)


class ReturnDecision(BaseModel):
    session_id: str
    token: str
    confirm: bool


@app.get("/")
def home():
    return FileResponse(Path(__file__).with_name("index.html"))


@app.post("/api/return-decision")
async def decide_return(choice: ReturnDecision):
    session = sessions.get(choice.session_id)
    if not session or monotonic() - session[0] >= 3600:
        raise HTTPException(410, "Chat expired. Refresh to start again.")
    # Read the order from the pending server-side review. The browser supplies only its token and the decision.
    _, history, review = session
    if not review or review["token"] != choice.token:
        raise HTTPException(409, "This review has closed. Ask about the return again.")
    order_id = review["order_id"]
    reply = request_return(order_id)["message"] if choice.confirm else f"Return canceled for {order_id}."
    history.append([{"role": "user", "content": f"{'Confirm' if choice.confirm else 'Cancel'} return for {order_id}"},
                    {"role": "assistant", "content": reply}])
    # Consume the review after either choice and retain the outcome for follow-up questions.
    sessions[choice.session_id] = (monotonic(), history[-12:], None)
    sessions.move_to_end(choice.session_id)
    return {"reply": reply}


@app.post("/api/chat")
async def chat(turn: Chat):
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise HTTPException(503, "Configure OPENAI_API_KEY to use Bookly.")
    session_id = turn.session_id or token_urlsafe(32)
    now = monotonic()
    # Sessions are ordered by last activity, so expired chats can be removed from the front.
    while sessions and next(iter(sessions.values()))[0] < now - 3600:
        sessions.popitem(last=False)
    if turn.session_id and session_id not in sessions:
        raise HTTPException(410, "This chat expired. Refresh the page to start a new chat.")
    # Keep whole turns together so every tool result retains its matching request.
    history = sessions.get(session_id, (now, []))[1]
    messages = [item for previous in history for item in previous]
    start = len(messages)
    messages.append({"role": "user", "content": turn.message})
    try:
        async with httpx.AsyncClient(timeout=30, headers={"Authorization": f"Bearer {key}"}) as client:
            reply, review = await agent_reply(messages, client)
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise HTTPException(503, "Bookly could not complete the OpenAI request. Please try again.") from exc
    # Bind the pending card to this session with a fresh token so an older card cannot confirm a newer return.
    if review:
        review["token"] = token_urlsafe(24)
    sessions[session_id] = (monotonic(), [*history[-11:], messages[start:]], review)
    sessions.move_to_end(session_id)
    if len(sessions) > 256:
        sessions.popitem(last=False)
    return {"reply": reply, "session_id": session_id, "review": review}


# Main agent loop

async def agent_reply(messages, client):
    # Cap model calls per customer message so repeated tool requests cannot keep the turn running indefinitely.
    for _ in range(6):
        # Ask OpenAI what to do next, including any results from the last pass.
        response = await client.post("https://api.openai.com/v1/chat/completions", json={
            "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            "messages": [{"role": "system", "content": PROMPT}, *messages],
            "tools": TOOLS,
        })
        response.raise_for_status()
        answer = response.json()["choices"][0]["message"]
        reply = answer.get("content")
        calls = answer.get("tool_calls")

        # A text-only response ends the turn, including when the model asks a clarifying question.
        if not calls:
            if not isinstance(reply, str) or not reply.strip():
                raise ValueError("Empty reply")
            messages.append({"role": "assistant", "content": reply})
            return reply, None

        # Pair each tool result with its request so OpenAI can use it next time.
        messages.append({"role": "assistant", "content": reply, "tool_calls": calls})
        reviews = []
        for call in calls:
            data = run_tool(call["function"])
            # The call ID links this result to the specific request when a reply asks for several tools.
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(data, default=date.isoformat)})
            if isinstance(data, dict) and "review" in data:
                reviews.append(data["review"])
        # Hand one review to the browser. Multiple proposed reviews require the customer to choose an order.
        if reviews:
            review = reviews[0] if len(reviews) == 1 else None
            reply = "Review the order below to continue." if review else "Which single order would you like to return?"
            messages.append({"role": "assistant", "content": reply})
            return reply, review
    raise HTTPException(503, "Bookly could not finish the request. Please try again.")
