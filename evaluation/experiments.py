"""
Experiments for the BrainyBinder report: change one setting at a time and
measure retrieval with the same question set.

  A. Original (v1) pipeline vs current (v2) pipeline
  B. Chunk size: 500 / 700 / 900 / 1200 characters
  C. Distance cutoff: 0.40 to 0.80

Everything runs in memory with your real embedding model. Your vector_store/
folder is never touched, and no Gemini calls are made. Each setup re-chunks
and re-embeds every PDF in data/, so expect a few minutes for many PDFs.

Run from the project folder:

    python evaluation/experiments.py
    python evaluation/experiments.py --docs Java.pdf report.pdf

Search here is exact (every chunk is compared), while ChromaDB uses an
approximate index (HNSW). At this scale the two return the same results.
"""

import argparse
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from evaluation.baselines import old_chunk_text, old_extract_text     # noqa: E402
from evaluation.common import (                                        # noqa: E402
    DEFAULT_QUESTIONS, load_questions, markdown_table, num, pct,
    save_results, score, summarize,
)

import config                                                         # noqa: E402
from services.chunker import chunk_pages                              # noqa: E402
from services.pdf_loader import extract_pages                         # noqa: E402

TOP_K = 5
CHUNK_SIZES = [500, 700, 900, 1200]
CUTOFFS = [0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80]


# ------------------------------------------------------------------ model

def load_model():
    from services.embedder import model      # the same model the app uses
    return model


def embed(model, texts):
    """Raw (un-normalized) embeddings; each setup normalizes itself if it needs to."""

    if not texts:
        return np.zeros((0, 1), dtype=np.float32)

    vectors = model.encode(texts, batch_size=32, normalize_embeddings=False, show_progress_bar=False)

    return np.asarray(vectors, dtype=np.float32)


def over_model_limit(model, texts):
    """How many chunks are longer than the model reads (the rest is silently ignored)."""

    try:
        limit = model.max_seq_length
        return sum(1 for t in texts if len(model.tokenizer(t)["input_ids"]) > limit)
    except Exception:
        return None


# ------------------------------------------------------------------ search

def _unit(matrix):
    norms = np.linalg.norm(matrix, axis=-1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


def search_all(query_vectors, chunk_vectors, metric, top_k=TOP_K):
    """Top-k (index, distance) per query. cosine: 1 - cosine similarity.
    l2: squared straight-line distance (ChromaDB's default) on raw vectors."""

    if metric == "cosine":
        distances = 1.0 - _unit(query_vectors) @ _unit(chunk_vectors).T
    else:
        distances = (
            (query_vectors ** 2).sum(1)[:, None]
            + (chunk_vectors ** 2).sum(1)[None, :]
            - 2 * query_vectors @ chunk_vectors.T
        )

    results = []
    for row in distances:
        order = np.argsort(row)[:top_k]
        results.append([(int(i), float(row[i])) for i in order])

    return results


# ------------------------------------------------------------------ building a setup

def build_v1(docs):
    chunks = []
    for name in docs:
        for text in old_chunk_text(old_extract_text(os.path.join(config.DATA_FOLDER, name))):
            chunks.append({"source": name, "text": text})
    return chunks


def build_v2(docs, chunk_size, overlap, pages_cache):
    chunks = []
    for name in docs:
        for chunk in chunk_pages(pages_cache[name], chunk_size=chunk_size, overlap=overlap):
            chunks.append({"source": name, "text": chunk["text"]})
    return chunks


def redundant(chunks):
    """Chunks that are an exact copy of, or fully contained in, another chunk."""

    count = 0
    for i, chunk in enumerate(chunks):
        text = chunk["text"]
        # Copies come from overlap, so only neighbouring chunks of the same
        # document need checking (keeps this fast for thousands of chunks).
        neighbours = [
            chunks[j]["text"] for j in range(max(0, i - 2), min(len(chunks), i + 3))
            if j != i and chunks[j]["source"] == chunk["source"]
        ]
        if not text.strip() or any(text in other for other in neighbours):
            count += 1
    return count


def evaluate(questions, query_vectors, chunks, chunk_vectors, metric):

    records = []
    for q, hits in zip(questions, search_all(query_vectors, chunk_vectors, metric)):
        retrieved = [dict(chunks[i], distance=d) for i, d in hits]
        records.append(score(q, retrieved))
    return records


# ------------------------------------------------------------------ main

def main():

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--questions", default=DEFAULT_QUESTIONS)
    parser.add_argument("--docs", nargs="*", help="PDF names in data/ (default: all of them)")
    args = parser.parse_args()

    docs = args.docs or sorted(f for f in os.listdir(config.DATA_FOLDER) if f.lower().endswith(".pdf"))
    if not docs:
        sys.exit(f"No PDFs found in {config.DATA_FOLDER}/")

    questions = [
        q for q in load_questions(args.questions)
        if q["type"] == "off_topic" or q["source"] in docs
    ]
    answerable = sum(q["type"] == "answerable" for q in questions)
    print(f"{len(docs)} documents, {answerable} answerable and {len(questions) - answerable} off-topic questions")

    print("Loading the embedding model...")
    model = load_model()
    query_vectors = embed(model, [q["question"] for q in questions])

    pages_cache = {name: extract_pages(os.path.join(config.DATA_FOLDER, name)) for name in docs}

    norms = np.linalg.norm(query_vectors, axis=1)
    already_unit = bool(np.allclose(norms, 1.0, atol=1e-3))

    # ---------------- A. original vs current pipeline
    print("A. Comparing the original and current pipelines...")

    v1_chunks = build_v1(docs)
    v1_vectors = embed(model, [c["text"] for c in v1_chunks])
    v2_chunks = build_v2(docs, config.CHUNK_SIZE, config.CHUNK_OVERLAP, pages_cache)
    v2_vectors = embed(model, [c["text"] for c in v2_chunks])

    setups = [
        ("v1 original: 500 chars, 1-sentence overlap, no hyphen fix, L2", v1_chunks, v1_vectors, "l2"),
        ("v1 chunks + cosine", v1_chunks, v1_vectors, "cosine"),
        (f"v2 chunks ({config.CHUNK_SIZE}/{config.CHUNK_OVERLAP}) + L2", v2_chunks, v2_vectors, "l2"),
        (f"v2 current: {config.CHUNK_SIZE}/{config.CHUNK_OVERLAP} + cosine", v2_chunks, v2_vectors, "cosine"),
    ]

    table_a, data_a = [], []
    current_records = None
    for label, chunks, vectors, metric in setups:
        records = evaluate(questions, query_vectors, chunks, vectors, metric)
        m = summarize(records)
        table_a.append([label, len(chunks), redundant(chunks),
                        num(over_model_limit(model, [c["text"] for c in chunks]), 0),
                        pct(m["hit@1"]), pct(m["hit@3"]), pct(m["hit@5"]), num(m["mrr"])])
        data_a.append({"setup": label, "chunks": len(chunks), "metrics": m})
        if label.startswith("v2 current"):
            current_records = records

    # ---------------- B. chunk size
    print("B. Trying chunk sizes...")

    table_b, data_b = [], []
    for size in CHUNK_SIZES:
        if size == config.CHUNK_SIZE:
            chunks, vectors = v2_chunks, v2_vectors
        else:
            chunks = build_v2(docs, size, config.CHUNK_OVERLAP, pages_cache)
            vectors = embed(model, [c["text"] for c in chunks])
        records = evaluate(questions, query_vectors, chunks, vectors, "cosine")
        m = summarize(records, cutoff=config.MAX_DISTANCE)
        table_b.append([size, len(chunks), num(over_model_limit(model, [c["text"] for c in chunks]), 0),
                        pct(m["hit@1"]), pct(m["hit@5"]), num(m["mrr"]),
                        pct(m["answered"]), pct(m["offtopic_rejected"])])
        data_b.append({"chunk_size": size, "chunks": len(chunks), "metrics": m})

    # ---------------- C. cutoff
    print("C. Trying cutoffs...")

    sweeps = [summarize(current_records, cutoff=c) for c in CUTOFFS]
    best = max(sweeps, key=lambda m: (m.get("balanced") or 0, -abs(m["cutoff"] - config.MAX_DISTANCE)))
    table_c = [
        [num(m["cutoff"], 2) + (" (current)" if abs(m["cutoff"] - config.MAX_DISTANCE) < 1e-9 else "")
         + (" ← best" if m is best else ""),
         pct(m["answered"]), pct(m["false_not_found"]), pct(m["offtopic_rejected"]),
         num(m["avg_kept"], 1), pct(m["balanced"])]
        for m in sweeps
    ]
    dist = summarize(current_records)

    # ---------------- report
    lines = [
        "# BrainyBinder retrieval experiments",
        "",
        f"- Documents: {len(docs)}",
        f"- Questions: {answerable} answerable, {len(questions) - answerable} off-topic",
        "- Embedding model: all-MiniLM-L6-v2; exact search; top 5",
        f"- Model output already unit length: {'yes' if already_unit else 'no'} "
        f"(mean norm {norms.mean():.3f})",
        "",
        "## A. Original vs current pipeline",
        "",
        markdown_table(
            ["Setup", "Chunks", "Redundant chunks", "Over model limit", "Hit@1", "Hit@3", "Hit@5", "MRR"],
            table_a,
        ),
        "",
        "The original app sent the top 3 chunks, so Hit@3 is its effective recall. "
        "It had no cutoff, so off-topic questions always received chunks (0% rejected). "
        + ("Because the model's vectors are already unit length, L2 and cosine rank chunks "
           "identically; cosine's value is a distance scale where one fixed cutoff makes sense."
           if already_unit else
           "The model's vectors are not unit length, so L2 and cosine can rank chunks differently."),
        "",
        "## B. Chunk size (overlap {}, cutoff {})".format(config.CHUNK_OVERLAP, config.MAX_DISTANCE),
        "",
        markdown_table(
            ["Chunk size", "Chunks", "Over model limit", "Hit@1", "Hit@5", "MRR", "Answered", "Off-topic rejected"],
            table_b,
        ),
        "",
        "\"Over model limit\" counts chunks longer than the embedding model reads; the extra text "
        "is ignored, so that part of the notes cannot be found.",
        "",
        "## C. Distance cutoff (current chunking)",
        "",
        markdown_table(
            ["Cutoff", "Answered", "False 'not found'", "Off-topic rejected", "Avg chunks to LLM", "Balanced"],
            table_c,
        ),
        "",
        f"Answer chunks: median distance {num(dist['hit_distance_median'])}, worst {num(dist['hit_distance_max'])}. "
        f"Off-topic questions: closest chunk at median {num(dist['offtopic_top_distance_median'])}, "
        f"nearest {num(dist['offtopic_top_distance_min'])}.",
        "",
        "Balanced = average of 'Answered' and 'Off-topic rejected'. A lower cutoff rejects more "
        "off-topic questions but also cuts real answers; a higher one does the opposite.",
    ]

    markdown = "\n".join(lines) + "\n"
    print()
    print(markdown)

    path = save_results("experiments", markdown, {
        "documents": docs, "pipelines": data_a, "chunk_sizes": data_b,
        "cutoffs": sweeps, "model_output_unit_length": already_unit,
    })
    print(f"Saved to {path}")


if __name__ == "__main__":
    main()
