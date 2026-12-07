"""
Evaluate BrainyBinder's retrieval against your real index.

Uses the same embedding model, the same ChromaDB collection and the same
distance cutoff as the app, so the numbers describe what the app does.
By default it makes NO Gemini calls (no quota used).

Run from the project folder (after `python ingest.py`):

    python evaluation/run_eval.py                 # retrieval metrics
    python evaluation/run_eval.py --check         # only check your questions file
    python evaluation/run_eval.py --with-llm 6    # also time 6 full answers (uses quota)

Results are printed and saved to evaluation/results/.
"""

import argparse
import os
import statistics
import sys
import time

# Run from the project folder whatever the current directory is, so the
# relative paths in config.py (data/, vector_store/) point at your real index.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from evaluation.common import (                                    # noqa: E402
    DEFAULT_QUESTIONS, load_questions, markdown_table, normalize, num, pct,
    save_results, score, summarize,
)

import config                                                     # noqa: E402
from services.embedder import generate_embedding                  # noqa: E402
from services.vector_store import get_document_chunks, list_documents, search   # noqa: E402


def retrieve_all(question_text, top_k):
    """Top-k chunks WITHOUT the cutoff, so ranks of dropped chunks are visible too.
    The cutoff is then applied in summarize(), exactly as retriever.retrieve() does."""

    results = search(generate_embedding(question_text), top_k=top_k)

    return [
        {"text": text, "source": meta["source"], "page": meta.get("page"), "distance": distance}
        for text, meta, distance in zip(
            results["documents"][0], results["metadatas"][0], results["distances"][0]
        )
    ]


# ------------------------------------------------------------------ --check

def check_questions(questions, indexed):
    """Flags questions that can never score a hit, so they don't distort the results."""

    problems = []

    for q in questions:

        if q["type"] != "answerable":
            continue

        if q["source"] not in indexed:
            problems.append((q["id"], f"{q['source']} is not in the index (run python ingest.py?)"))
            continue

        chunks = get_document_chunks(q["source"])
        whole = normalize(" ".join(chunks))

        for phrase in q["answer_phrases"]:
            p = normalize(phrase)
            if p not in whole:
                problems.append((q["id"], f'phrase not found in {q["source"]}: "{phrase}"'))
            elif not any(p in normalize(c) for c in chunks):
                problems.append((q["id"], f'phrase is split across two chunks, use a shorter one: "{phrase}"'))

    return problems


# ------------------------------------------------------------------ optional LLM run

def run_llm(questions, count, delay):
    """Full answers through Gemini: end-to-end time, and whether it said 'not found'."""

    from services.llm import NOT_FOUND_MESSAGE, LLMUnavailable, generate_answer
    from services.retriever import retrieve

    answerable = [q for q in questions if q["type"] == "answerable"]
    off_topic = [q for q in questions if q["type"] == "off_topic"]
    picked = answerable[: (count + 1) // 2] + off_topic[: count // 2]

    rows = []

    for i, q in enumerate(picked):

        if i:
            time.sleep(delay)            # stay under the free tier's per-minute limit

        started = time.perf_counter()

        try:
            answer = generate_answer(q["question"], retrieve(q["question"]))
            seconds = time.perf_counter() - started
            said_not_found = answer.strip().startswith(NOT_FOUND_MESSAGE)
            correct = said_not_found if q["type"] == "off_topic" else not said_not_found
            rows.append({"id": q["id"], "type": q["type"], "seconds": seconds,
                         "said_not_found": said_not_found, "correct": correct, "error": None})
        except LLMUnavailable as error:
            rows.append({"id": q["id"], "type": q["type"], "seconds": time.perf_counter() - started,
                         "said_not_found": None, "correct": None, "error": str(error)[:120]})

    return rows


# ------------------------------------------------------------------ main

def main():

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--questions", default=DEFAULT_QUESTIONS)
    parser.add_argument("--top-k", type=int, default=config.TOP_K)
    parser.add_argument("--check", action="store_true", help="only validate the questions file")
    parser.add_argument("--with-llm", type=int, default=0, metavar="N",
                        help="also run N full answers through Gemini (uses quota)")
    parser.add_argument("--llm-delay", type=float, default=6.0, help="seconds between Gemini calls")
    args = parser.parse_args()

    questions = load_questions(args.questions)
    indexed = set(list_documents())

    if not indexed:
        sys.exit("Your index is empty. Run `python ingest.py` from the project folder first.")

    problems = check_questions(questions, indexed)

    if args.check:
        if problems:
            print("Problems found:")
            for qid, message in problems:
                print(f"  {qid}: {message}")
        else:
            print(f"All {len(questions)} questions look good.")
        return

    skipped = {qid for qid, message in problems if "not in the index" in message}
    for qid, message in problems:
        print(f"WARNING {qid}: {message}")

    questions = [q for q in questions if q["id"] not in skipped]

    generate_embedding("warm-up")                       # first call is slower; don't time it

    records, timings = [], []

    for q in questions:
        started = time.perf_counter()
        retrieved = retrieve_all(q["question"], args.top_k)
        timings.append((time.perf_counter() - started) * 1000)
        records.append(score(q, retrieved))

    m = summarize(records, cutoff=config.MAX_DISTANCE, ks=(1, 3, args.top_k))
    timings.sort()
    p95 = timings[min(len(timings) - 1, int(round(0.95 * (len(timings) - 1))))]

    lines = [
        "# BrainyBinder retrieval evaluation",
        "",
        f"- Documents in index: {len(indexed)}",
        f"- Questions: {m['answerable']} answerable, {m['off_topic']} off-topic"
        + (f" ({len(skipped)} skipped: document not indexed)" if skipped else ""),
        f"- Settings: top_k={args.top_k}, cutoff={config.MAX_DISTANCE}, "
        f"chunk_size={config.CHUNK_SIZE}, overlap={config.CHUNK_OVERLAP}",
        "",
        "## Results",
        "",
        markdown_table(["Metric", "Value", "Meaning"], [
            ["Hit@1", pct(m["hit@1"]), "answer chunk ranked first"],
            ["Hit@3", pct(m["hit@3"]), "answer chunk in the top 3"],
            [f"Hit@{args.top_k}", pct(m[f"hit@{args.top_k}"]), f"answer chunk in the top {args.top_k}"],
            ["MRR", num(m["mrr"]), "1.0 = always ranked first"],
            ["Answered", pct(m["answered"]), "answer chunk retrieved and kept by the cutoff"],
            ["False 'not found'", pct(m["false_not_found"]), "answerable, but every chunk was cut"],
            ["Off-topic rejected", pct(m["offtopic_rejected"]), "correctly said 'not in your notes'"],
            ["Avg chunks sent to LLM", num(m["avg_kept"], 1), "for answerable questions"],
            ["Retrieval time (median)", f"{statistics.median(timings):.0f} ms", "embed question + search"],
            ["Retrieval time (p95)", f"{p95:.0f} ms", ""],
        ]),
        "",
        "## Distances (why the cutoff sits where it does)",
        "",
        markdown_table(["", "Value"], [
            ["Answer chunk distance, median", num(m["hit_distance_median"])],
            ["Answer chunk distance, worst", num(m["hit_distance_max"])],
            ["Off-topic closest chunk, median", num(m["offtopic_top_distance_median"])],
            ["Off-topic closest chunk, nearest", num(m["offtopic_top_distance_min"])],
        ]),
        "",
        "Answer chunks should sit below the cutoff and off-topic questions above it.",
    ]

    misses = []
    for r in records:
        if r["type"] == "answerable" and r["first_hit_rank"] is None:
            misses.append([r["id"], "answer chunk not in top k", r["top_source"], num(r["distances"][0] if r["distances"] else None)])
        elif r["type"] == "answerable" and r["hit_distance"] > config.MAX_DISTANCE:
            misses.append([r["id"], f"found at rank {r['first_hit_rank']} but cut (distance {num(r['hit_distance'])})", r["top_source"], num(r["distances"][0])])
        elif r["type"] == "off_topic" and r["distances"] and r["distances"][0] <= config.MAX_DISTANCE:
            misses.append([r["id"], "off-topic, but a chunk passed the cutoff", r["top_source"], num(r["distances"][0])])

    lines += ["", "## Questions to look at", ""]
    lines.append(markdown_table(["Question", "Problem", "Top chunk from", "Top distance"], misses)
                 if misses else "None. Every question behaved as expected.")

    llm_rows = []
    if args.with_llm:
        llm_rows = run_llm(questions, args.with_llm, args.llm_delay)
        ok = [r for r in llm_rows if r["error"] is None]
        lines += ["", "## Full answers through Gemini", ""]
        lines.append(markdown_table(
            ["Question", "Type", "Time", "Said 'not found'", "Correct"],
            [[r["id"], r["type"], f"{r['seconds']:.1f} s",
              "error" if r["error"] else ("yes" if r["said_not_found"] else "no"),
              "n/a" if r["error"] else ("yes" if r["correct"] else "no")] for r in llm_rows],
        ))
        if ok:
            lines += ["", f"Median end-to-end time: {statistics.median(r['seconds'] for r in ok):.1f} s "
                          f"({len(llm_rows) - len(ok)} of {len(llm_rows)} calls failed)"]

    markdown = "\n".join(lines) + "\n"
    print(markdown)

    path = save_results("eval", markdown, {"metrics": m, "records": records,
                                           "retrieval_ms": timings, "llm": llm_rows})
    print(f"Saved to {path}")


if __name__ == "__main__":
    main()
