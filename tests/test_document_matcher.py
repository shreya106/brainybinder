import pytest

from services import document_matcher

DOCUMENTS = ["Java.pdf", "Java Advanced.pdf", "System Design Playbook.pdf", "deep_learning.pdf"]


@pytest.fixture(autouse=True)
def uploaded_documents(monkeypatch):
    monkeypatch.setattr(document_matcher, "list_documents", lambda: list(DOCUMENTS))


@pytest.mark.parametrize("question, expected", [
    ("Summarize Java.pdf", "Java.pdf"),
    ("summarize java", "Java.pdf"),
    ("give me an overview of system design playbook", "System Design Playbook.pdf"),
    ("summary of deep-learning notes", "deep_learning.pdf"),
    ("summarize DEEP LEARNING", "deep_learning.pdf"),
    ("What is a HashMap?", None),
])
def test_detect_document(question, expected):
    assert document_matcher.detect_document(question) == expected


def test_longer_document_name_wins():
    assert document_matcher.detect_document("summarize java advanced") == "Java Advanced.pdf"


@pytest.mark.parametrize("question", [
    "Summarize Java.pdf",
    "summarise my notes",
    "Give me a summary of report.pdf",
    "overview of the system design playbook",
    "What are the main points of Java.pdf?",
    "key points from deep learning",
    "what is report.pdf about",
    "explain the document",
])
def test_summary_requests_are_detected(question):
    assert document_matcher.is_summary_request(question)


@pytest.mark.parametrize("question", [
    "What is synchronization?",
    "Explain threads in Java.pdf",
    "How does HashMap work?",
    "explain that more simply",
])
def test_normal_questions_are_not_summaries(question):
    assert not document_matcher.is_summary_request(question)


def test_known_limitation_unusual_wording_is_missed():
    """Keyword matching misses phrasings like this; an LLM intent check would not."""
    assert not document_matcher.is_summary_request("tl;dr of java.pdf")
