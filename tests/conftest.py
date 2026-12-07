"""
Shared setup for the BrainyBinder tests.

The tests never load the real embedding model, never open your real
vector_store/ folder and never call Gemini. Before any test imports the
app's code, the embedding and vector-store modules are swapped for small
in-memory stand-ins, and Gemini calls go to a fake client defined in the
tests themselves.

Run from the project folder:   python -m pytest
"""

import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# Dummy values so services/llm.py can be imported. No real request is
# ever sent: every test replaces the Gemini client with a fake one.
os.environ.setdefault("GEMINI_API_KEY", "test-key")
os.environ.setdefault("GEMINI_MODEL", "main-model")


def _install_fake_module(name, **attributes):
    module = types.ModuleType(name)
    module.__dict__.update(attributes)
    sys.modules[name] = module


_install_fake_module(
    "services.embedder",
    generate_embedding=lambda text: [0.0, 0.0, 0.0],
    generate_embeddings=lambda chunks: [[0.0, 0.0, 0.0] for _ in chunks],
)

_install_fake_module(
    "services.vector_store",
    search=lambda query_embedding, top_k=5, file_name=None: {
        "documents": [[]], "metadatas": [[]], "distances": [[]]
    },
    list_documents=lambda: [],
    get_document_chunks=lambda file_name: [],
    delete_document=lambda file_name: None,
    store_chunks=lambda file_name, chunks, embeddings: None,
)


@pytest.fixture
def llm(monkeypatch):
    """services.llm with predictable settings and no real waiting."""

    from services import llm as module

    monkeypatch.setattr(module, "GEMINI_MODEL", "main-model")
    monkeypatch.setattr(module, "GEMINI_FALLBACK_MODEL", "backup-model")
    monkeypatch.setattr(module, "LLM_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(module, "GEMINI_THINKING_BUDGET", None)
    monkeypatch.setattr(module, "ALLOW_GENERAL_KNOWLEDGE", True)
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)

    return module
