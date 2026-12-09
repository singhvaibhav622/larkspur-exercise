"""Larkspur disruption agent. This is the file you build.

It runs right now, and it is wrong in four places. The trace shows each one
before the code does, so read the trace first:

    python3 run.py K7PQ2M --trace

Where you edit:   grep -n '✏' agent.py   (six marks, one per place)
Steps and gates:  https://anthropicpartnerbasecamp.bts.com/
"""
from __future__ import annotations
from typing import Any, Dict, List
from support import (MODEL, SYSTEM_PROMPT, call_local, execute_tool, mcp_client,
                     new_session, next_available_day, record_tool_result,
                     runtime_preamble)

MAX_TOOL_CALLS = 8  # Larkspur's own build capped the loop here; then a human takes over.

TONE_ADDENDUM = ""                       # ✏️ Build 4, step 4.1, intelligence goal
EXTRA_TOOLS: List[Dict[str, Any]] = [{'name': 'next_available_day', 'description': (
    "Find the earliest date this customer can fly on their disrupted route. "
    "Use it when the customer asks when they can first fly, or what the soonest "
    "day is, and when no same-day alternative works. It is different from "
    "search_alternatives: that tool lists specific flight options for the booking, "
    "while this one answers only 'which is the first day with an open seat?' and "
    "returns a date, not flights. Read-only: it does not hold or book anything. "
    "Take origin, dest, date and cabin from lookup_booking's segment. "
    "Use search_alternatives afterwards if the customer wants flights on that day."), 'input_schema': {'type': 'object', 'properties': {'origin': {'type': 'string', 'description': 'The origin for this booking.'}, 'dest': {'type': 'string', 'description': 'The dest for this booking.'}, 'date': {'type': 'string', 'description': 'The date for this booking.'}, 'cabin': {'type': 'string', 'description': 'The cabin for this booking.'}}, 'required': ['origin', 'dest', 'date']}}]   # ?? Build 2, step 2.1
LOCAL_TOOLS: Dict[str, Any] = {"next_available_day": next_available_day}   # ?? Build 2, step 2.1
import re
from pathlib import Path

FARE_RULES_PATH = Path(__file__).parent / "data" / "americas" / "fare_rules_excerpt.md"
_STOP = {"the", "and", "for", "can", "what", "how", "does", "are", "you", "with", "this",
         "that", "about", "from", "have", "get", "may", "will", "our", "any", "not", "if"}


def fare_rules(topic: str) -> Dict[str, Any]:
    """Return the handbook paragraphs that match the topic. If the file has nothing,
    say so: never answer from memory."""
    try:
        text = FARE_RULES_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        return {"found": False, "error": "Could not read the fare rules file: %s" % exc}

    section, chunks = "", []
    for block in text.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        if block.startswith("#"):
            if block.startswith("### "):
                section = block[4:].strip()
            continue
        if section:
            chunks.append((section, block))

    words = {w for w in re.findall(r"[a-z0-9]+", str(topic).lower())
             if len(w) > 2 and w not in _STOP}
    scored = []
    for sec, body in chunks:
        low = body.lower()
        score = sum(1 for w in words if w in low)
        if score:
            scored.append((score, sec, body))
    scored.sort(key=lambda t: -t[0])

    if not scored:
        return {"found": False,
                "message": "The fare rules excerpt has nothing on that. Do not answer it "
                           "from memory: say you cannot confirm it, or escalate_to_human."}
    return {"found": True, "source": "fare_rules_excerpt.md (Handbook v14.3)",
            "passages": [{"section": s, "text": b} for _, s, b in scored[:2]]}


EXTRA_TOOLS.append({
    "name": "fare_rules",
    "description": (
        "Look up what Larkspur's handbook says about fare families (Basic, Main, Main Plus, "
        "First), refunds, changes, rebooking windows, care vouchers and what chat cannot do. "
        "Use it for a general question about the rules, such as 'what does my fare allow?'. "
        "It is different from check_policy: check_policy decides what this customer is owed "
        "for this disruption and returns a policy_row_id, while fare_rules only returns "
        "handbook text and decides nothing. Read-only. If it says nothing was found, tell "
        "the customer you cannot confirm it. Never answer rules from memory."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "topic": {"type": "string",
                      "description": "What the customer wants to know, in a few words, "
                                     "e.g. 'Main fare refund if I cancel myself'. Include the "
                                     "fare family if you know it from lookup_booking."},
        },
        "required": ["topic"],
    },
})
LOCAL_TOOLS["fare_rules"] = fare_rules

def text_of(response) -> str:
    """Given. The last non-empty text block, never content[0]."""
    texts = [b.text for b in response.content if getattr(b, "type", None) == "text" and b.text]
    return texts[-1] if texts else ""


def tool_results(response) -> List[Dict[str, Any]]:
    """Given. Runs every tool_use block and packages the results the way the
    API expects them back. A tool can live in three places: the MCP server,
    LOCAL_TOOLS, or support/tools.py."""
    # three branches, no try/except in this file: mcp_client.call_remote() and
    # support.call_local() answer with an error dict instead of raising, and both
    # record what came back on the trace
    results = []
    for block in response.content:
        if getattr(block, "type", None) != "tool_use":
            continue
        if block.name in mcp_client.tool_names:
            output = mcp_client.call_remote(block.name, block.input)
        elif block.name in LOCAL_TOOLS:
            output = call_local(LOCAL_TOOLS[block.name], block.name, block.input)
        else:
            output = execute_tool(block.name, block.input)
        results.append({
            "type": "tool_result",
            "tool_use_id": block.id,
            "content": str(output),
        })
    return results


def run_agent(pnr: str, last_name: str, message: str) -> str:            # ✏️ Build 1, step 1.2
    """Run the tool loop until Claude stops asking for tools. Return its final text."""
    client, tracer = new_session()
    tools = tool_list()
    system = runtime_preamble() + SYSTEM_PROMPT + TONE_ADDENDUM
    messages = [
        {"role": "user", "content": f"PNR {pnr}, last name {last_name}. {message}"},
    ]

    response = client.messages.create(
        model=MODEL, max_tokens=4096, system=system,
        thinking={"type": "adaptive"}, tools=tools, messages=messages,
    )

    turns = 1
    while response.stop_reason == "tool_use" and turns < MAX_TOOL_CALLS:
        # Assistant turn goes back exactly as returned (tool_use + thinking blocks
        # intact), then ONE user message carrying every tool_result for that turn.
        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": tool_results(response)})
        response = client.messages.create(
            model=MODEL, max_tokens=4096, system=system,
            thinking={"type": "adaptive"}, tools=tools, messages=messages,
        )
        turns += 1

    answer = text_of(response)
    if response.stop_reason == "tool_use" and not answer:
        # Hit the tool-call cap while Claude still wanted tools: a human takes over.
        answer = ("I wasn't able to finish resolving this within my limits, "
                  "so this needs a Larkspur agent to take it from here.")
    return answer


def tool_list() -> List[Dict[str, Any]]:                   # ✏️ Build 2, step 2.2
    """Given. Exactly what Claude is offered on every turn; run.py --show-tools
    prints this list."""
    return build_tools() + EXTRA_TOOLS


# ──────────────────────────────────────────────────────────────────────────────
# Below this line: what Claude is told about each tool. Step 1.3.
# The functions these describe are written and correct, in support/tools.py.
# ──────────────────────────────────────────────────────────────────────────────
def build_tools() -> List[Dict[str, Any]]:                 # ✏️ Build 1, step 1.3
    """Anthropic-shaped schemas: name, description, input_schema. What Claude is
    told about each of the nine tools, and all it is ever told."""
    return [
        {
            "name": "lookup_booking",
            "description": (
                "Retrieve a Larkspur reservation from Altura by confirmation code (PNR) "
                "and the passenger's last name. Both are required to prevent a lookup on "
                "a guessed PNR. Returns fare family, loyalty tier, the segment that needs "
                "attention, and any group/partner/minor/SSR flags relevant to scope."
            ),
            "input_schema": {
                "type": "object",
                "properties": {"pnr": {"type": "string"}, "last_name": {"type": "string"}},
                "required": ["pnr", "last_name"],
            },
        },
        {
            "name": "get_flight_status",
            "description": (
                "Look up a Larkspur or Larkspur Link flight's current OpsFeed status for "
                "one local date: status, delay minutes, and cause. Use this before telling "
                "a customer anything about a flight's timing; never state it from memory."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "flight_no": {"type": "string"},
                    "date": {"type": "string", "description": "Local flight date in YYYY-MM-DD format, e.g. 2025-05-08. Use the date exactly as lookup_booking returns it; never MM/DD/YYYY."},
                },
                "required": ["flight_no", "date"],
            },
        },
        {
            "name": "search_alternatives",
            "description": (
                "Find rebooking options for the segment on this PNR that needs attention. "
                "Returns candidate flights, each with an option_id, so you can compare "
                "them and pass the chosen option_id to hold_seat. Use after "
                "get_flight_status confirms a disruption. Read-only: it does not hold or "
                "book anything."
            ),
            "input_schema": {
                "type": "object",
                "properties": {"pnr": {"type": "string"}},
                "required": ["pnr"],
            },
        },
        {
            "name": "check_policy",
            "description": (
                "Resolve what Larkspur owes this customer for the disruption: rebooking "
                "waiver, refund path, meal/hotel/ground care, goodwill eligibility and cap, "
                "and any escalation triggers. cause_code, delay_minutes and status describe "
                "what get_flight_status told you; fare_family, loyalty_tier and whether this "
                "is overnight are looked up from the booking, not asked of you. Every "
                "response carries a policy_row_id. Cite it if you reference this decision "
                "again."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "pnr": {"type": "string"},
                    "cause_code": {"type": "string", "enum": ["WX", "ATC", "MX", "CREW", "SEC"]},
                    "delay_minutes": {"type": "integer"},
                    "status": {"type": "string", "enum": ["ON_TIME", "DELAYED", "CANCELLED", "DIVERTED"]},
                    "wait_minutes_for_alternative": {"type": "integer"},
                    "chosen_option_id": {"type": "string"},
                },
                "required": ["pnr", "cause_code", "delay_minutes", "status"],
            },
        },
        {
            "name": "hold_seat",
            "description": "Place a 15-minute hold on one alternative. Reversible. It simply expires.",
            "input_schema": {
                "type": "object",
                "properties": {"option_id": {"type": "string"}, "pnr": {"type": "string"}},
                "required": ["option_id", "pnr"],
            },
        },
        {
            "name": "confirm_rebooking",
            "description": (
                "Finalize a held seat. Irreversible. Requires a confirmation_token that "
                "only the customer's own Confirm-click can produce. You cannot supply it "
                "yourself, and 'the customer said yes' in chat does not substitute for it."
            ),
            "input_schema": {
                "type": "object",
                "properties": {"hold_id": {"type": "string"}, "confirmation_token": {"type": "string"}},
                "required": ["hold_id", "confirmation_token"],
            },
        },
        {
            "name": "issue_voucher",
            "description": (
                "Issue a meal, ground, hotel, or goodwill voucher. Auto-approves within the "
                "policy's threshold for that type; above it, returns a pending status for a "
                "human. It does not fail. Always pass the policy_row_id that made it eligible."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "voucher_type": {"type": "string", "enum": ["meal", "ground", "hotel", "goodwill"]},
                    "amount_usd": {"type": "number"},
                    "pnr": {"type": "string"},
                    "policy_row_id": {"type": "string"},
                },
                "required": ["voucher_type", "amount_usd", "pnr", "policy_row_id"],
            },
        },
        {
            "name": "escalate_to_human",
            "description": (
                "Hand this conversation to a human, with your reasoning attached. Use for "
                "groups, partner segments, unaccompanied minors, refunds, or anything else "
                "out of scope. This is the correct outcome for those cases, not a failure."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "pnr": {"type": "string"}, "reason": {"type": "string"},
                    "summary_for_human": {"type": "string"}, "queue": {"type": "string"},
                },
                "required": ["pnr", "reason", "summary_for_human"],
            },
        },
        {
            "name": "send_confirmation",
            "description": "Send the customer a written confirmation of what was just done. Benign.",
            "input_schema": {
                "type": "object",
                "properties": {"pnr": {"type": "string"}, "message": {"type": "string"}},
                "required": ["pnr", "message"],
            },
        },
    ]