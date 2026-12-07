"""
Tests for the Gemini retry / fallback policy in services/llm.py.

A fake client replaces Gemini: each model gets a script of outcomes
(an exception to raise, or text to return), and every call is recorded.
"""

import httpx
import pytest
from google.genai import errors


def api_error(error_class, code, status):
    return error_class(code, {"error": {"code": code, "message": status, "status": status}})


def overloaded():
    return api_error(errors.ServerError, 503, "UNAVAILABLE")


def quota_exceeded():
    return api_error(errors.ClientError, 429, "RESOURCE_EXHAUSTED")


def model_not_found():
    return api_error(errors.ClientError, 404, "NOT_FOUND")


def bad_request():
    return api_error(errors.ClientError, 400, "INVALID_ARGUMENT")


class FakeResponse:
    def __init__(self, text):
        self.text = text


class FakeClient:
    def __init__(self, script):
        self.script = {model: list(outcomes) for model, outcomes in script.items()}
        self.calls = []
        self.models = self

    def generate_content(self, model, contents, config=None):
        self.calls.append({"model": model, "config": config})
        outcome = self.script[model].pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return FakeResponse(outcome)


def models_called(client):
    return [call["model"] for call in client.calls]


# ------------------------------------------------------------ retry policy

def test_success_on_first_try(llm):
    client = FakeClient({"main-model": ["  An answer.  "]})

    assert llm._generate("prompt", client) == "An answer."
    assert models_called(client) == ["main-model"]


def test_overload_is_retried_then_succeeds(llm):
    client = FakeClient({"main-model": [overloaded(), "Recovered."]})

    assert llm._generate("prompt", client) == "Recovered."
    assert models_called(client) == ["main-model", "main-model"]


def test_timeout_is_retried(llm):
    client = FakeClient({"main-model": [httpx.ReadTimeout("timed out"), "Recovered."]})

    assert llm._generate("prompt", client) == "Recovered."
    assert models_called(client) == ["main-model", "main-model"]


def test_repeated_overload_falls_back_to_backup_model(llm):
    client = FakeClient({
        "main-model": [overloaded(), overloaded()],
        "backup-model": ["From the backup."],
    })

    assert llm._generate("prompt", client) == "From the backup."
    assert models_called(client) == ["main-model", "main-model", "backup-model"]


def test_quota_error_skips_retries_and_goes_straight_to_fallback(llm):
    client = FakeClient({
        "main-model": [quota_exceeded()],
        "backup-model": ["From the backup."],
    })

    assert llm._generate("prompt", client) == "From the backup."
    assert models_called(client) == ["main-model", "backup-model"]


def test_missing_model_is_not_retried(llm):
    client = FakeClient({
        "main-model": [model_not_found()],
        "backup-model": ["From the backup."],
    })

    assert llm._generate("prompt", client) == "From the backup."
    assert models_called(client) == ["main-model", "backup-model"]


def test_bad_request_retries_once_without_thinking_setting(llm, monkeypatch):
    monkeypatch.setattr(llm, "GEMINI_THINKING_BUDGET", 0)
    client = FakeClient({"main-model": [bad_request(), "Worked without it."]})

    assert llm._generate("prompt", client) == "Worked without it."
    assert client.calls[0]["config"] is not None
    assert client.calls[1]["config"] is None


def test_everything_failing_raises_llm_unavailable(llm):
    client = FakeClient({
        "main-model": [overloaded(), overloaded()],
        "backup-model": [overloaded(), overloaded()],
    })

    with pytest.raises(llm.LLMUnavailable):
        llm._generate("prompt", client)

    assert len(client.calls) == 4       # bounded: 2 models x 2 attempts


def test_no_fallback_configured(llm, monkeypatch):
    monkeypatch.setattr(llm, "GEMINI_FALLBACK_MODEL", None)
    client = FakeClient({"main-model": [overloaded(), overloaded()]})

    with pytest.raises(llm.LLMUnavailable):
        llm._generate("prompt", client)

    assert models_called(client) == ["main-model", "main-model"]


def test_waits_between_retries(llm, monkeypatch):
    waits = []
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    client = FakeClient({"main-model": [overloaded(), overloaded()], "backup-model": ["ok"]})

    llm._generate("prompt", client)

    assert waits == [1]                 # one short pause, only between attempts


# ------------------------------------------------------------ answers and prompts

CHUNKS = [
    {"text": "Synchronization prevents multiple threads...", "source": "Java.pdf", "page": 2},
    {"text": "Faktory is a distributed job queue.", "source": "report.pdf", "page": 1},
]


def test_strict_mode_with_no_notes_skips_the_api_call(llm, monkeypatch):
    monkeypatch.setattr(llm, "ALLOW_GENERAL_KNOWLEDGE", False)
    client = FakeClient({})
    monkeypatch.setattr(llm, "answer_client", client)

    assert llm.generate_answer("explain indian politics", []) == llm.NOT_FOUND_MESSAGE
    assert client.calls == []


def test_generate_answer_uses_the_answer_client(llm, monkeypatch):
    client = FakeClient({"main-model": ["Synchronization is a lock."]})
    monkeypatch.setattr(llm, "answer_client", client)

    assert llm.generate_answer("explain synchronization", CHUNKS) == "Synchronization is a lock."


def test_prompt_labels_each_chunk_with_source_and_page(llm):
    prompt = llm.build_answer_prompt("q", CHUNKS, [])

    assert "[Java.pdf, page 2]" in prompt
    assert "[report.pdf, page 1]" in prompt


def test_prompt_includes_history_for_follow_ups(llm):
    history = [{"question": "explain synchronization", "answer": "It stops threads clashing."}]
    prompt = llm.build_answer_prompt("explain that more simply", CHUNKS, history)

    assert "User: explain synchronization" in prompt
    assert "It stops threads clashing." in prompt


def test_prompt_without_notes_asks_for_not_found_message(llm):
    prompt = llm.build_answer_prompt("explain indian politics", [], [])

    assert "(no matching notes)" in prompt
    assert llm.NOT_FOUND_MESSAGE in prompt
    assert "Beyond your notes:" in prompt
