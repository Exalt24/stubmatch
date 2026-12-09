"""Read messy pasted schedule text with a language model, and never trust the answer without checking it.

`parse_messy(text, config)` asks an OpenAI-compatible chat completions endpoint (Groq by default, the request and
response shape in its public API reference) to turn the text into the schedule record from records.py. The answer is
accepted only if all of these hold:

1. it is JSON (a code fence or a sentence around it is tolerated) and the model did not stop for length;
2. it matches the record schema and the trip checks the text parser uses (legs connect, block adds up, time away);
3. every leg's block equals its arrival minus departure;
4. every trip id, flight number, aircraft registration and hotel name it returns appears in the pasted text,
   so an invented trip or flight is refused rather than shown.

Anything that fails goes to the rule parser (parse_schedule). Lines neither can read go to the manual-review list.
The model may also list lines it could not place (`unreadable`), and those go to review too. A network error, a bad key,
a rate limit, a timeout or a malformed reply is one more reason to fall back, never a crash.

Text sent here leaves the machine for the provider. Use invented or non-sensitive text only; the command line asks for
`--llm` before it sends anything. The API key is read from the environment, is kept out of repr and is never printed.
"""

from __future__ import annotations

import json
import os
import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .ocr import ReviewItem
from .records import RecordError, schedule_from_dict
from .schedule import Schedule, ScheduleError, parse_schedule

DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "openai/gpt-oss-120b"

SYSTEM_PROMPT = """You turn pasted airline pilot schedule text into JSON. The data is invented. Answer with one JSON object and nothing else.

Use only what the text says. Never invent a trip, flight, time, aircraft or hotel. If a line cannot be placed, copy it into "unreadable" instead of guessing.

Shape:
{"pilot": "0001", "base": "ZZA", "seat": "CA" or "FO", "fleet": "X50", "year": 2026, "month": 3,
 "trips": [{"trip_id": "TR1001", "start": "2026-03-02", "premium": false, "fleet": null,
   "block_total": "3:30", "credit": "4:00", "tafb": "5:15",
   "legs": [{"flight": "LK101", "origin": "ZZA", "dest": "ZZB", "date": "2026-03-02", "dep": "0600", "arr": "0745", "block": "1:45", "reg": "N501LK"}],
   "layovers": [{"station": "ZZD", "duration": "20:45", "hotel": "Harbor Inn"}]}],
 "unreadable": []}

Rules: dates are YYYY-MM-DD; dep and arr are 4 digit 24 hour clock times; block, block_total, credit and tafb are H:MM; a layover sits between two flying days; "premium" is true only if the text marks the trip as premium; trip_id is TR plus 4 digits, flight is LK plus 3 digits, reg is N plus 3 digits plus 2 letters."""


class LlmError(RuntimeError):
    """The model call or its answer could not be used. The message says why and never contains the key."""


@dataclass(frozen=True)
class LlmConfig:
    api_key: str = field(repr=False)
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    timeout: float = 30.0

    @classmethod
    def from_env(cls) -> "LlmConfig | None":
        key = os.environ.get("STUBMATCH_LLM_API_KEY") or os.environ.get("GROQ_API_KEY")
        if not key:
            return None
        return cls(
            api_key=key.strip(), base_url=os.environ.get("STUBMATCH_LLM_BASE_URL", DEFAULT_BASE_URL),
            model=os.environ.get("STUBMATCH_LLM_MODEL", DEFAULT_MODEL),
        )

    @property
    def host(self) -> str:
        return urlparse(self.base_url).netloc


@dataclass(frozen=True)
class ParseOutcome:
    schedule: Schedule | None
    source: str  # "llm", "rules" or "none"
    complete: bool  # every line was read and every check passed
    review: tuple[ReviewItem, ...] = ()
    notes: tuple[str, ...] = ()


def chat(config: LlmConfig, text: str) -> tuple[str, str]:
    """One chat completions call; returns (reply text, finish reason). Raises LlmError on anything unusable."""
    body = json.dumps({
        "model": config.model, "temperature": 0, "max_tokens": 6000, "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": text}],
    }).encode("utf-8")
    request = urllib.request.Request(
        config.base_url.rstrip("/") + "/chat/completions", data=body, method="POST",
        headers={"Authorization": f"Bearer {config.api_key}", "Content-Type": "application/json", "User-Agent": "stubmatch/0.2"},
    )
    try:
        with urllib.request.urlopen(request, timeout=config.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("error", {}).get("message", "")
        except (ValueError, AttributeError, OSError):
            pass
        raise LlmError(f"the provider answered HTTP {exc.code}" + (f": {detail[:120]}" if detail else "")) from None
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
        raise LlmError(f"the provider could not be reached ({type(exc).__name__})") from None
    except ValueError:
        raise LlmError("the provider's reply was not JSON") from None
    try:
        choice = payload["choices"][0]
        return choice["message"]["content"], str(choice.get("finish_reason"))
    except (KeyError, IndexError, TypeError):
        raise LlmError("the provider's reply has no choices[0].message.content") from None


def extract_json(reply: str) -> dict:
    """The JSON object in a reply, tolerating a code fence or a sentence around it."""
    cleaned = re.sub(r"```(?:json)?", "", reply or "").strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end < start:
        raise LlmError("the reply holds no JSON object")
    try:
        value = json.loads(cleaned[start:end + 1])
    except ValueError:
        raise LlmError("the reply is not valid JSON") from None
    if not isinstance(value, dict):
        raise LlmError("the reply is JSON but not an object")
    return value


def _flat(text: str) -> str:
    return " ".join(text.lower().split())


def grounding_problems(record: dict, source: str) -> list[str]:
    """Identifiers and hotel names in the record that the pasted text never mentions."""
    haystack = _flat(source)
    found = []
    for trip in record["trips"]:
        wanted = [trip["trip_id"]] + [l["flight"] for l in trip["legs"]] + [l["reg"] for l in trip["legs"]] + [v["hotel"] for v in trip["layovers"]]
        found += [f"{trip['trip_id']}: {w!r} is not in the pasted text" for w in dict.fromkeys(wanted) if _flat(w) not in haystack]
    return found


def block_problems(record: dict) -> list[str]:
    out = []
    for trip in record["trips"]:
        for leg in trip["legs"]:
            dep, arr = int(leg["dep"][:2]) * 60 + int(leg["dep"][2:]), int(leg["arr"][:2]) * 60 + int(leg["arr"][2:])
            hours, minutes = leg["block"].split(":")
            if (arr - dep) % 1440 != int(hours) * 60 + int(minutes):
                out.append(f"{trip['trip_id']} {leg['flight']}: block {leg['block']} does not match {leg['dep']} to {leg['arr']}")
    return out


def parse_with_llm(text: str, config: LlmConfig) -> tuple[Schedule, list[ReviewItem]]:
    """The checked schedule from a model call, or LlmError saying which check failed."""
    reply, finish = chat(config, text)
    if finish == "length":
        raise LlmError("the reply was cut off (finish_reason length)")
    record = extract_json(reply)
    try:
        schedule = schedule_from_dict(record)
    except RecordError as exc:
        raise LlmError(f"the reply does not match the schedule record: {exc}") from None
    problems = block_problems(record) + grounding_problems(record, text)
    if problems:
        raise LlmError("the reply failed a check: " + "; ".join(problems[:3]) + (f" (and {len(problems) - 3} more)" if len(problems) > 3 else ""))
    unreadable = record.get("unreadable", [])
    review = [ReviewItem("llm", None, str(line)[:200], None, "the model could not place this line") for line in unreadable] if isinstance(unreadable, list) else []
    return schedule, review


def parse_messy(text: str, config: LlmConfig | None = None) -> ParseOutcome:
    """Model first (when a config is given), then the rule parser, then the manual-review list."""
    notes: list[str] = []
    if config is not None:
        try:
            schedule, review = parse_with_llm(text, config)
            return ParseOutcome(schedule, "llm", not review, tuple(review), (f"read by the model {config.model}, then checked against the schema, the arithmetic and the pasted text",))
        except LlmError as exc:
            notes.append(f"model reading rejected, using the rule parser: {exc}")
    else:
        notes.append("no model configured, using the rule parser")
    try:
        schedule = parse_schedule(text)
    except ScheduleError as exc:
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        review = tuple(ReviewItem("text", n, line[:200], None, "no reader could place this line") for n, line in enumerate(lines, start=1))
        return ParseOutcome(None, "none", False, review, tuple(notes) + (f"rule parser: {exc}",))
    review = tuple(
        ReviewItem("text", i.line, i.message, None, i.code) for i in schedule.issues if i.severity == "warning" or i.severity == "error"
    )
    complete = not any(i.severity == "error" for i in schedule.issues) and not any(i.code == "UNRECOGNISED_LINE" for i in schedule.issues)
    return ParseOutcome(schedule, "rules", complete, review, tuple(notes))
