import pytest

from services import summarizer


@pytest.fixture
def fake_summaries(monkeypatch, tmp_path):
    """Summaries go to a temporary folder; Gemini calls are recorded, not made."""

    calls = {"summarize": [], "combine": []}
    chunks = {"Java.pdf": ["Chunk one.", "Chunk two.", "Chunk three."]}

    def summarize_text(text, file_name, partial=False):
        calls["summarize"].append({"text": text, "partial": partial})
        return f"summary {len(calls['summarize'])}"

    def combine_summaries(partials, file_name):
        calls["combine"].append(partials)
        return "combined summary"

    monkeypatch.setattr(summarizer, "SUMMARY_FOLDER", str(tmp_path))
    monkeypatch.setattr(summarizer, "summarize_text", summarize_text)
    monkeypatch.setattr(summarizer, "combine_summaries", combine_summaries)
    monkeypatch.setattr(summarizer, "get_document_chunks", lambda name: chunks.get(name, []))

    return calls


def test_summary_uses_every_chunk_in_order(fake_summaries):
    summarizer.get_summary("Java.pdf")

    assert fake_summaries["summarize"][0]["text"] == "Chunk one.\nChunk two.\nChunk three."


def test_second_request_is_served_from_cache(fake_summaries):
    first = summarizer.get_summary("Java.pdf")
    second = summarizer.get_summary("Java.pdf")

    assert first == second
    assert len(fake_summaries["summarize"]) == 1


def test_deleting_the_summary_forces_a_fresh_one(fake_summaries):
    summarizer.get_summary("Java.pdf")
    summarizer.delete_summary("Java.pdf")
    summarizer.get_summary("Java.pdf")

    assert len(fake_summaries["summarize"]) == 2


def test_unknown_document_returns_none(fake_summaries):
    assert summarizer.get_summary("missing.pdf") is None
    assert fake_summaries["summarize"] == []


def test_long_document_is_summarized_in_sections_then_combined(fake_summaries, monkeypatch):
    monkeypatch.setattr(summarizer, "SINGLE_CALL_LIMIT", 20)
    monkeypatch.setattr(summarizer, "SECTION_SIZE", 15)

    assert summarizer.get_summary("Java.pdf") == "combined summary"
    assert all(call["partial"] for call in fake_summaries["summarize"])
    assert len(fake_summaries["summarize"]) == 3          # 34 characters / 15 per section
    assert len(fake_summaries["combine"]) == 1
