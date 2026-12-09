"""LLM parsing against a local stand-in server. Every failure of the model path must end in the rule parser or the review list."""

import json

import pytest

from fake_llm import GOOD_KEY, StandIn, completion, error
from stubmatch.cli import main
from stubmatch.llm import LlmConfig, LlmError, block_problems, extract_json, grounding_problems, parse_messy
from stubmatch.records import schedule_to_dict
from stubmatch.schedule import parse_schedule


@pytest.fixture
def messy(data):
    return (data / "schedule_messy.txt").read_text(encoding="utf-8")


@pytest.fixture
def truth(schedule_text):
    return parse_schedule(schedule_text)


@pytest.fixture
def good_reply(truth):
    return json.dumps(schedule_to_dict(truth))


def config_for(server, **kw):
    return LlmConfig(api_key=GOOD_KEY, base_url=server.base_url, timeout=kw.pop("timeout", 5.0), **kw)


# ---- the happy path and the request shape ------------------------------------------------------------------------------

def test_a_good_reply_is_accepted_and_equals_the_answer_key(messy, truth, good_reply):
    with StandIn([completion(good_reply)]) as server:
        outcome = parse_messy(messy, config_for(server))
    assert outcome.source == "llm" and outcome.complete and outcome.schedule.trips == truth.trips and outcome.review == ()


def test_the_request_follows_the_documented_shape_and_carries_the_pasted_text(messy, good_reply):
    with StandIn([completion(good_reply)]) as server:
        parse_messy(messy, config_for(server))
    (req,) = server.requests
    body = json.loads(req["raw"])
    assert req["path"] == "/v1/chat/completions" and req["auth"] == f"Bearer {GOOD_KEY}" and req["type"] == "application/json"
    assert [m["role"] for m in body["messages"]] == ["system", "user"] and body["messages"][1]["content"] == messy
    assert body["temperature"] == 0 and body["response_format"] == {"type": "json_object"} and body["model"]
    assert '"trip_id"' in body["messages"][0]["content"] and "invented" in body["messages"][0]["content"]


@pytest.mark.parametrize("wrap", ["```json\n{}\n```", "Here you go: {}\nHope that helps!", "```\n{}\n```"])
def test_a_code_fence_or_a_sentence_around_the_json_is_tolerated(messy, truth, good_reply, wrap):
    with StandIn([completion(wrap.replace("{}", good_reply))]) as server:
        outcome = parse_messy(messy, config_for(server))
    assert outcome.source == "llm" and outcome.schedule.trips == truth.trips


def test_lines_the_model_could_not_place_go_to_the_review_list_and_the_result_is_not_complete(messy, truth):
    record = schedule_to_dict(truth)
    record["unreadable"] = ["Thanks!"]
    with StandIn([completion(json.dumps(record))]) as server:
        outcome = parse_messy(messy, config_for(server))
    assert outcome.source == "llm" and not outcome.complete and [r.text for r in outcome.review] == ["Thanks!"]


# ---- every way the model path can fail ends in the fallback ------------------------------------------------------------

def mutate(truth, edit):
    record = schedule_to_dict(truth)
    edit(record)
    return json.dumps(record)


def _plus(hhmm, minutes):
    h, m = map(int, hhmm.split(":"))
    total = h * 60 + m + minutes
    return f"{total // 60}:{total % 60:02d}"


def _shift_leg_and_total(record):
    trip = record["trips"][0]
    trip["legs"][0]["block"] = _plus(trip["legs"][0]["block"], 10)
    trip["block_total"] = _plus(trip["block_total"], 10)


BAD_REPLIES = {
    "not json": lambda t: "I could not read that, sorry.",
    "json array": lambda t: "[1, 2, 3]",
    "truncated json": lambda t: json.dumps(schedule_to_dict(t))[:200],
    "missing field": lambda t: mutate(t, lambda r: r["trips"][0].pop("tafb")),
    "wrong type": lambda t: mutate(t, lambda r: r.update(year="2026")),
    "bad seat": lambda t: mutate(t, lambda r: r.update(seat="Captain")),
    "legs do not connect": lambda t: mutate(t, lambda r: r["trips"][0]["legs"][1].update(origin="ZZC")),
    "block total does not add up": lambda t: mutate(t, lambda r: r["trips"][0].update(block_total="9:00")),
    "leg block does not match its times": lambda t: mutate(t, lambda r: r["trips"][0]["legs"][0].update(block="2:45")),
    "leg block and trip total both shifted so they still add up": lambda t: mutate(t, _shift_leg_and_total),
    "invented trip": lambda t: mutate(t, lambda r: r["trips"].append({**r["trips"][0], "trip_id": "TR9999"})),
    "invented flight": lambda t: mutate(t, lambda r: r["trips"][0]["legs"][0].update(flight="LK999")),
    "invented aircraft": lambda t: mutate(t, lambda r: r["trips"][0]["legs"][0].update(reg="N999ZZ")),
    "invented hotel": lambda t: mutate(t, lambda r: r["trips"][1]["layovers"][0].update(hotel="Grand Palace")),
}


@pytest.mark.parametrize("name", sorted(BAD_REPLIES))
def test_a_reply_that_fails_a_check_is_rejected_and_the_rule_parser_takes_over(name, messy, truth):
    with StandIn([completion(BAD_REPLIES[name](truth))]) as server:
        outcome = parse_messy(messy, config_for(server))
    assert outcome.source == "none" and not outcome.complete and outcome.schedule is None
    assert any("model reading rejected" in n for n in outcome.notes)
    assert len(outcome.review) > 20  # the whole messy text is on the manual review list, nothing is guessed


def test_a_reply_cut_off_for_length_is_rejected(messy, good_reply):
    with StandIn([completion(good_reply, finish_reason="length")]) as server:
        outcome = parse_messy(messy, config_for(server))
    assert outcome.source == "none" and any("cut off" in n for n in outcome.notes)


@pytest.mark.parametrize("response,needle", [
    (error(401, "Invalid API Key", "invalid_api_key"), "HTTP 401"),
    (error(429, "Rate limit reached", "tokens"), "HTTP 429"),
    (error(500, "boom", "server_error"), "HTTP 500"),
    (error(400, "bad request"), "HTTP 400"),
    ((200, {"choices": []}), "no choices"),
    ((200, {"nonsense": True}), "no choices"),
    (completion(""), "no JSON"),
])
def test_provider_errors_and_malformed_replies_fall_back_without_raising(messy, response, needle):
    with StandIn([response]) as server:
        outcome = parse_messy(messy, config_for(server))
    assert outcome.source == "none" and any(needle in n for n in outcome.notes)


def test_a_wrong_key_is_refused_by_the_server_and_the_key_is_never_in_any_output(messy):
    with StandIn([completion("{}")]) as server:
        outcome = parse_messy(messy, LlmConfig(api_key="a-wrong-key", base_url=server.base_url, timeout=5))
    text = repr(outcome) + " ".join(outcome.notes)
    assert "HTTP 401" in text and "a-wrong-key" not in text and "a-wrong-key" not in repr(LlmConfig(api_key="a-wrong-key"))


def test_a_slow_server_times_out_and_falls_back(messy, good_reply):
    with StandIn([completion(good_reply)]) as server:
        server.delay = 1.5
        outcome = parse_messy(messy, config_for(server, timeout=0.4))
    assert outcome.source == "none" and any("could not be reached" in n for n in outcome.notes)


def test_a_server_that_is_not_there_falls_back():
    outcome = parse_messy("anything", LlmConfig(api_key="k", base_url="http://127.0.0.1:9/v1", timeout=1))
    assert outcome.source == "none" and any("could not be reached" in n for n in outcome.notes)


# ---- the fallback chain ------------------------------------------------------------------------------------------------

def test_text_in_the_standard_layout_is_read_by_the_rules_when_the_model_fails(schedule_text, truth):
    with StandIn([error(500, "down", "server_error")]) as server:
        outcome = parse_messy(schedule_text, config_for(server))
    assert outcome.source == "rules" and outcome.complete and outcome.schedule.trips == truth.trips


def test_with_no_model_configured_the_rules_run_and_messy_text_goes_to_review(messy, schedule_text):
    assert parse_messy(schedule_text, None).source == "rules"
    outcome = parse_messy(messy, None)
    assert outcome.source == "none" and outcome.review[0].line == 1 and "no model configured" in outcome.notes[0]


def test_rules_that_read_part_of_a_text_report_the_lines_they_could_not_read(schedule_text):
    outcome = parse_messy(schedule_text + "\nsomething odd in the margin\n", None)
    assert outcome.source == "rules" and not outcome.complete
    assert any(r.reason == "UNRECOGNISED_LINE" for r in outcome.review)


# ---- the checks on their own -------------------------------------------------------------------------------------------

def test_the_checks_name_what_is_wrong(truth, messy):
    record = schedule_to_dict(truth)
    assert block_problems(record) == [] and grounding_problems(record, messy) == []
    record["trips"][0]["legs"][0]["block"] = "0:30"
    assert "does not match" in block_problems(record)[0]
    record["trips"][0]["legs"][0]["flight"] = "LK000"
    assert "LK000" in grounding_problems(record, messy)[0]


def test_an_overnight_leg_has_a_block_that_wraps_past_midnight(truth):
    record = schedule_to_dict(truth)
    record["trips"][0]["legs"][0].update(dep="2300", arr="0030", block="1:30")
    assert block_problems(record) == []


def test_extract_json_rejects_text_with_no_object():
    with pytest.raises(LlmError):
        extract_json("no braces here")
    with pytest.raises(LlmError):
        extract_json("{not: json}")


def test_the_environment_config_reads_the_key_and_hides_it(monkeypatch):
    monkeypatch.delenv("STUBMATCH_LLM_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert LlmConfig.from_env() is None
    monkeypatch.setenv("GROQ_API_KEY", "secret-value")
    cfg = LlmConfig.from_env()
    assert cfg.api_key == "secret-value" and "secret-value" not in repr(cfg) and cfg.host == "api.groq.com"


# ---- the command line --------------------------------------------------------------------------------------------------

def test_the_parse_command_sends_nothing_without_llm_and_exits_2_for_unread_text(capsys, data):
    code = main(["parse", str(data / "schedule_messy.txt")])
    out = capsys.readouterr()
    assert code == 2 and "read by: none" in out.out and "manual review" in out.err


def test_the_parse_command_with_llm_needs_a_key(capsys, data, monkeypatch):
    monkeypatch.delenv("STUBMATCH_LLM_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert main(["parse", str(data / "schedule_messy.txt"), "--llm"]) == 2
    assert "needs STUBMATCH_LLM_API_KEY" in capsys.readouterr().err


def test_the_parse_command_with_llm_reads_through_the_stand_in(capsys, data, monkeypatch, good_reply):
    with StandIn([completion(good_reply)]) as server:
        monkeypatch.setenv("STUBMATCH_LLM_API_KEY", GOOD_KEY)
        monkeypatch.setenv("STUBMATCH_LLM_BASE_URL", server.base_url)
        code = main(["parse", str(data / "schedule_messy.txt"), "--llm", "--format", "json"])
    out = capsys.readouterr()
    doc = json.loads(out.out)
    assert code == 0 and doc["source"] == "llm" and len(doc["schedule"]["trips"]) == 7
    assert "sending the pasted text to 127.0.0.1" in out.err and GOOD_KEY not in out.out + out.err
