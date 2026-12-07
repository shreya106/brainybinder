import pytest

from services import retriever


def fake_search_results(rows):
    """rows: list of (text, source, chunk, page, distance), closest first."""
    return {
        "documents": [[r[0] for r in rows]],
        "metadatas": [[{"source": r[1], "chunk": r[2], "page": r[3]} for r in rows]],
        "distances": [[r[4] for r in rows]],
    }


@pytest.fixture
def search_calls(monkeypatch):
    calls = []

    def fake_search(query_embedding, top_k=5, file_name=None):
        calls.append({"top_k": top_k, "file_name": file_name})
        return fake_search_results([
            ("Synchronization prevents...", "Java.pdf", 3, 2, 0.31),
            ("The volatile keyword...", "Java.pdf", 4, 2, 0.52),
            ("Exactly at the cutoff", "Java.pdf", 5, 2, 0.65),
            ("RNN hidden state...", "deep_learning.pdf", 76, 12, 0.71),
            ("Polaris cache...", "System Design Playbook.pdf", 16, 4, 0.88),
        ])

    monkeypatch.setattr(retriever, "search", fake_search)
    monkeypatch.setattr(retriever, "MAX_DISTANCE", 0.65)
    return calls


def test_drops_chunks_beyond_the_cutoff(search_calls):
    matches = retriever.retrieve("explain synchronization")

    assert [m["distance"] for m in matches] == [0.31, 0.52, 0.65]
    assert all(m["source"] == "Java.pdf" for m in matches)


def test_match_fields_for_citations(search_calls):
    first = retriever.retrieve("explain synchronization")[0]

    assert first == {
        "text": "Synchronization prevents...",
        "source": "Java.pdf",
        "chunk": 3,
        "page": 2,
        "distance": 0.31,
    }


def test_passes_top_k_and_document_filter(search_calls):
    retriever.retrieve("explain threads", top_k=3, file_name="Java.pdf")

    assert search_calls == [{"top_k": 3, "file_name": "Java.pdf"}]


def test_off_topic_question_returns_nothing(monkeypatch):
    monkeypatch.setattr(retriever, "MAX_DISTANCE", 0.65)
    monkeypatch.setattr(retriever, "search", lambda *a, **k: fake_search_results([
        ("Java threads...", "Java.pdf", 3, 2, 0.82),
        ("Faktory queue...", "report.pdf", 2, 1, 0.86),
    ]))

    assert retriever.retrieve("explain indian politics") == []


def test_empty_index(monkeypatch):
    monkeypatch.setattr(retriever, "search", lambda *a, **k: fake_search_results([]))

    assert retriever.retrieve("anything") == []
