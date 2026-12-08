"""
BrainyBinder retrieval evaluation.

Run from the repo root, with the backend's virtual environment active:

    python eval/evaluate.py                          # current settings from config.py
    python eval/evaluate.py --chunk-sizes 500,700,900,1200
    python eval/evaluate.py --llm 6                  # also time full answers with Gemini (uses API quota)

The script builds its own in-memory index from the PDFs in data/, so the
app's vector_store/ folder is never touched. Results are printed and saved
to eval/results.md and eval/results.json.

What it measures
  Hit@1, Hit@5, MRR   is the passage that answers the question ranked 1st / in the top 5?
  Answered            in-notes questions where the right passage survives the distance cutoff
  Correctly refused   off-topic questions where NOTHING survives the cutoff
  Balanced score      average of the two above (used to pick the best cutoff)
  Latency             embed + search time per question (p50 / p95), ingestion time per PDF
"""

import argparse
import json
import os
import re
import statistics
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from config import CHUNK_OVERLAP, CHUNK_SIZE, DATA_FOLDER, MAX_DISTANCE, TOP_K  # noqa: E402
from services.chunker import chunk_pages  # noqa: E402
from services.pdf_loader import extract_pages  # noqa: E402

CUTOFFS = [round(0.30 + 0.05 * i, 2) for i in range(13)]  # 0.30 ... 0.90


def norm(text):
    return re.sub(r"\s+", " ", text).strip().lower()


def percentile(values, pct):
    if not values:
        return 0.0
    return float(np.percentile(np.array(values), pct))


# ---------------------------------------------------------------- index

class Index:
    """ChromaDB in memory when installed (same as the app), else exact NumPy cosine search."""

    def __init__(self, chunks, embeddings, name):
        self.chunks = chunks
        self.matrix = np.array(embeddings, dtype=np.float32)
        self.collection = None
        try:
            import chromadb
            client = chromadb.EphemeralClient()
            self.collection = client.create_collection(name=name, metadata={"hnsw:space": "cosine"})
            self.collection.add(
                ids=[str(i) for i in range(len(chunks))],
                embeddings=embeddings,
                documents=[c["text"] for c in chunks],
            )
        except ImportError:
            pass

    @property
    def backend(self):
        return "chromadb" if self.collection is not None else "numpy"

    def search(self, query_vector, top_k):
        top_k = min(top_k, len(self.chunks))
        if self.collection is not None:
            result = self.collection.query(query_embeddings=[query_vector], n_results=top_k)
            return [(int(i), float(d)) for i, d in zip(result["ids"][0], result["distances"][0])]
        distances = 1.0 - self.matrix @ np.array(query_vector, dtype=np.float32)
        order = np.argsort(distances)[:top_k]
        return [(int(i), float(distances[i])) for i in order]


def build_index(pdfs, chunk_size, overlap, embed_many):
    chunks, ingest = [], []
    for file_name, path in pdfs:
        started = time.perf_counter()
        pages = extract_pages(path)
        file_chunks = chunk_pages(pages, chunk_size=chunk_size, overlap=overlap)
        vectors = embed_many([c["text"] for c in file_chunks])
        ingest.append({"file": file_name, "pages": len(pages), "chunks": len(file_chunks),
                       "seconds": time.perf_counter() - started})
        for position, (chunk, vector) in enumerate(zip(file_chunks, vectors)):
            chunks.append({"text": chunk["text"], "source": file_name, "page": chunk["page"],
                           "chunk": position, "vector": vector})
    index = Index([{k: v for k, v in c.items() if k != "vector"} for c in chunks],
                  [c["vector"] for c in chunks], name=f"eval_{chunk_size}_{overlap}")
    return index, ingest


# ---------------------------------------------------------------- evaluation

def evaluate(index, questions, embed_one, top_k):
    in_notes, off_topic, latencies = [], [], []

    for item in questions["in_notes"]:
        started = time.perf_counter()
        results = index.search(embed_one(item["q"]), top_k)
        latencies.append((time.perf_counter() - started) * 1000)
        rank, best_distance = None, None
        for position, (i, distance) in enumerate(results, start=1):
            chunk = index.chunks[i]
            if chunk["source"] == item["source"] and norm(item["expect"]) in norm(chunk["text"]):
                rank, best_distance = position, distance
                break
        in_notes.append({"q": item["q"], "rank": rank, "distance": best_distance,
                         "nearest": results[0][1] if results else None})

    for q in questions["off_topic"]:
        started = time.perf_counter()
        results = index.search(embed_one(q), top_k)
        latencies.append((time.perf_counter() - started) * 1000)
        off_topic.append({"q": q, "nearest": results[0][1] if results else None})

    n_in, n_off = len(in_notes), len(off_topic)
    hit1 = sum(1 for r in in_notes if r["rank"] == 1) / n_in
    hit5 = sum(1 for r in in_notes if r["rank"] is not None) / n_in
    mrr = sum(1 / r["rank"] for r in in_notes if r["rank"]) / n_in

    sweep = []
    for cutoff in CUTOFFS:
        answered = sum(1 for r in in_notes if r["rank"] and r["distance"] <= cutoff) / n_in
        refused = sum(1 for r in off_topic if r["nearest"] is None or r["nearest"] > cutoff) / n_off
        sweep.append({"cutoff": cutoff, "answered": answered, "refused": refused,
                      "balanced": (answered + refused) / 2})

    correct_distances = [r["distance"] for r in in_notes if r["distance"] is not None]
    off_distances = [r["nearest"] for r in off_topic if r["nearest"] is not None]

    return {
        "hit1": hit1, "hit5": hit5, "mrr": mrr,
        "sweep": sweep,
        "best": max(sweep, key=lambda s: (s["balanced"], s["answered"])),
        "current": min(sweep, key=lambda s: abs(s["cutoff"] - MAX_DISTANCE)),
        "median_correct_distance": statistics.median(correct_distances) if correct_distances else None,
        "max_correct_distance": max(correct_distances) if correct_distances else None,
        "min_offtopic_distance": min(off_distances) if off_distances else None,
        "median_offtopic_distance": statistics.median(off_distances) if off_distances else None,
        "latency_p50_ms": percentile(latencies, 50),
        "latency_p95_ms": percentile(latencies, 95),
        "misses": [r["q"] for r in in_notes if r["rank"] is None],
        "details_in": in_notes, "details_off": off_topic,
    }


def run_llm(index, questions, embed_one, cutoff, count):
    """Times full answers through Gemini and checks the honest-refusal message end to end."""
    from services.llm import NOT_FOUND_MESSAGE, LLMUnavailable, generate_answer

    def matches_for(question):
        out = []
        for i, distance in index.search(embed_one(question), TOP_K):
            if distance <= cutoff:
                c = index.chunks[i]
                out.append({"text": c["text"], "source": c["source"], "chunk": c["chunk"],
                            "page": c["page"], "distance": distance})
        return out

    times, wrong_refusals, right_refusals, failures = [], 0, 0, 0
    sample_in = [q["q"] for q in questions["in_notes"][:count]]
    sample_off = questions["off_topic"][:count]
    for question, should_refuse in [(q, False) for q in sample_in] + [(q, True) for q in sample_off]:
        started = time.perf_counter()
        try:
            answer = generate_answer(question, matches_for(question), [])
        except LLMUnavailable:
            failures += 1
            continue
        times.append(time.perf_counter() - started)
        refused = answer.strip().startswith(NOT_FOUND_MESSAGE)
        if should_refuse and refused:
            right_refusals += 1
        if not should_refuse and refused:
            wrong_refusals += 1
    return {
        "answers_timed": len(times),
        "p50_seconds": percentile(times, 50), "p95_seconds": percentile(times, 95),
        "off_topic_refused": f"{right_refusals}/{len(sample_off)}",
        "in_notes_wrongly_refused": f"{wrong_refusals}/{len(sample_in)}",
        "api_failures": failures,
    }


# ---------------------------------------------------------------- report

def pct(x):
    return f"{x * 100:.0f}%"


def to_markdown(runs, llm):
    lines = ["# BrainyBinder retrieval evaluation", ""]
    lines.append("| Chunk size / overlap | Chunks | Hit@1 | Hit@5 | MRR | Answered @ current cutoff | "
                 "Refused @ current cutoff | Best cutoff | Answered @ best | Refused @ best | Search p50 / p95 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for run in runs:
        m, cur, best = run["metrics"], run["metrics"]["current"], run["metrics"]["best"]
        lines.append(
            f"| {run['chunk_size']} / {run['overlap']} | {run['total_chunks']} | {pct(m['hit1'])} | "
            f"{pct(m['hit5'])} | {m['mrr']:.2f} | {pct(cur['answered'])} | {pct(cur['refused'])} | "
            f"{best['cutoff']:.2f} | {pct(best['answered'])} | {pct(best['refused'])} | "
            f"{m['latency_p50_ms']:.0f} / {m['latency_p95_ms']:.0f} ms |")
    base = runs[0]["metrics"]
    lines += ["", f"Current cutoff in config.py: {MAX_DISTANCE}. Backend: {runs[0]['backend']}.", "",
              "## Distances (first configuration)", "",
              f"- Correct passage: median {base['median_correct_distance']:.3f}, worst {base['max_correct_distance']:.3f}",
              f"- Off-topic nearest chunk: closest {base['min_offtopic_distance']:.3f}, "
              f"median {base['median_offtopic_distance']:.3f}",
              "", "## Cutoff sweep (first configuration)", "",
              "| Cutoff | Answered | Refused | Balanced |", "| --- | --- | --- | --- |"]
    for s in base["sweep"]:
        lines.append(f"| {s['cutoff']:.2f} | {pct(s['answered'])} | {pct(s['refused'])} | {pct(s['balanced'])} |")
    lines += ["", "## Ingestion (first configuration)", "", "| File | Pages | Chunks | Seconds |",
              "| --- | --- | --- | --- |"]
    for row in runs[0]["ingest"]:
        lines.append(f"| {row['file']} | {row['pages']} | {row['chunks']} | {row['seconds']:.2f} |")
    if base["misses"]:
        lines += ["", "## Questions whose passage was not in the top 5", ""] + [f"- {q}" for q in base["misses"]]
    if llm:
        lines += ["", "## End-to-end answers with Gemini", "",
                  f"- Answers timed: {llm['answers_timed']} (API failures: {llm['api_failures']})",
                  f"- Latency: p50 {llm['p50_seconds']:.1f} s, p95 {llm['p95_seconds']:.1f} s",
                  f"- Off-topic questions refused: {llm['off_topic_refused']}",
                  f"- In-notes questions wrongly refused: {llm['in_notes_wrongly_refused']}"]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--chunk-sizes", default=str(CHUNK_SIZE),
                        help="comma-separated chunk sizes to compare, e.g. 500,700,900,1200")
    parser.add_argument("--overlap", type=int, default=CHUNK_OVERLAP)
    parser.add_argument("--llm", type=int, default=0,
                        help="also send this many in-notes and off-topic questions to Gemini")
    parser.add_argument("--questions", default=os.path.join(ROOT, "eval", "questions.json"))
    args = parser.parse_args()

    from services.embedder import generate_embedding, generate_embeddings

    with open(args.questions, encoding="utf-8") as f:
        questions = json.load(f)

    folder = os.path.join(ROOT, DATA_FOLDER)
    pdfs = [(name, os.path.join(folder, name)) for name in sorted(os.listdir(folder))
            if name.lower().endswith(".pdf")]
    wanted = {q["source"] for q in questions["in_notes"]}
    missing = wanted - {name for name, _ in pdfs}
    if missing:
        sys.exit(f"These PDFs are named in questions.json but are not in {folder}: {sorted(missing)}")

    runs = []
    for size in [int(s) for s in args.chunk_sizes.split(",")]:
        index, ingest = build_index(pdfs, size, args.overlap, generate_embeddings)
        metrics = evaluate(index, questions, generate_embedding, TOP_K)
        runs.append({"chunk_size": size, "overlap": args.overlap, "total_chunks": len(index.chunks),
                     "backend": index.backend, "ingest": ingest, "metrics": metrics})
        print(f"chunk {size}: hit@1 {pct(metrics['hit1'])}, hit@5 {pct(metrics['hit5'])}, "
              f"best cutoff {metrics['best']['cutoff']:.2f} "
              f"(answered {pct(metrics['best']['answered'])}, refused {pct(metrics['best']['refused'])})")

    llm = None
    if args.llm:
        index, _ = build_index(pdfs, runs[0]["chunk_size"], args.overlap, generate_embeddings)
        llm = run_llm(index, questions, generate_embedding, MAX_DISTANCE, args.llm)

    report = to_markdown(runs, llm)
    print("\n" + report)
    out_dir = os.path.join(ROOT, "eval")
    with open(os.path.join(out_dir, "results.md"), "w", encoding="utf-8") as f:
        f.write(report)
    with open(os.path.join(out_dir, "results.json"), "w", encoding="utf-8") as f:
        json.dump({"runs": runs, "llm": llm}, f, indent=2, default=str)
    print("Saved eval/results.md and eval/results.json")


if __name__ == "__main__":
    main()
