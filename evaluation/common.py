"""
Shared helpers for the evaluation and experiments scripts:
loading questions, deciding whether a retrieved chunk is a hit, and
turning per-question results into metrics and Markdown tables.

How a "hit" is decided
----------------------
Each answerable question names the document that answers it ("source")
and one or more short phrases copied from the answer ("answer_phrases").
A retrieved chunk is a hit when it comes from that document and contains
any of the phrases (ignoring case and extra spaces). This works for any
chunk size, so the same questions can compare different chunking setups.
"""

import json
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS_FOLDER = os.path.join(ROOT, "evaluation", "results")
DEFAULT_QUESTIONS = os.path.join(ROOT, "evaluation", "questions.json")


def add_project_to_path():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)


# ------------------------------------------------------------------ questions

def load_questions(path=DEFAULT_QUESTIONS):

    with open(path, encoding="utf-8") as handle:
        questions = json.load(handle)

    seen = set()

    for q in questions:

        if q.get("id") in seen:
            raise ValueError(f"Duplicate question id: {q.get('id')}")
        seen.add(q.get("id"))

        if q.get("type") not in ("answerable", "off_topic"):
            raise ValueError(f"{q.get('id')}: type must be 'answerable' or 'off_topic'")

        if not q.get("question"):
            raise ValueError(f"{q.get('id')}: missing 'question'")

        if q["type"] == "answerable" and (not q.get("source") or not q.get("answer_phrases")):
            raise ValueError(f"{q['id']}: answerable questions need 'source' and 'answer_phrases'")

    return questions


def normalize(text):

    text = text.lower().replace("’", "'").replace("“", '"').replace("”", '"')

    return " ".join(text.split())


def is_hit(chunk, question):

    if chunk["source"] != question.get("source"):
        return False

    text = normalize(chunk["text"])

    return any(normalize(phrase) in text for phrase in question["answer_phrases"])


# ------------------------------------------------------------------ scoring

def score(question, retrieved):
    """
    retrieved: chunks closest first, each {"text", "source", "distance"}.
    Returns the per-question record used by summarize().
    """

    first_hit_rank = None
    hit_distance = None

    if question["type"] == "answerable":
        for rank, chunk in enumerate(retrieved, start=1):
            if is_hit(chunk, question):
                first_hit_rank = rank
                hit_distance = float(chunk["distance"])
                break

    return {
        "id": question["id"],
        "type": question["type"],
        "question": question["question"],
        "source": question.get("source"),
        "first_hit_rank": first_hit_rank,
        "hit_distance": hit_distance,
        "distances": [round(float(chunk["distance"]), 4) for chunk in retrieved],
        "top_source": retrieved[0]["source"] if retrieved else None,
    }


def _rate(count, total):
    return count / total if total else None


def summarize(records, cutoff=None, ks=(1, 3, 5)):
    """
    Metrics over all questions.

    Ranking (answerable questions):
      hit@k       share whose answer chunk is in the top k
      mrr         mean of 1/rank of the first answer chunk (0 if missing)

    With a cutoff (chunks with distance > cutoff are dropped, as in the app):
      answered          answer chunk retrieved AND kept by the cutoff
      false_not_found   nothing kept, so the app would wrongly say "not in your notes"
      offtopic_rejected off-topic questions where nothing was kept (correct "not found")
      avg_kept          average chunks that reach the LLM
    """

    answerable = [r for r in records if r["type"] == "answerable"]
    off_topic = [r for r in records if r["type"] == "off_topic"]

    metrics = {"answerable": len(answerable), "off_topic": len(off_topic)}

    for k in ks:
        metrics[f"hit@{k}"] = _rate(
            sum(1 for r in answerable if r["first_hit_rank"] and r["first_hit_rank"] <= k),
            len(answerable),
        )

    metrics["mrr"] = (
        sum(1 / r["first_hit_rank"] for r in answerable if r["first_hit_rank"]) / len(answerable)
        if answerable else None
    )

    hit_distances = [r["hit_distance"] for r in answerable if r["hit_distance"] is not None]
    offtopic_top = [r["distances"][0] for r in off_topic if r["distances"]]

    metrics["hit_distance_median"] = statistics.median(hit_distances) if hit_distances else None
    metrics["hit_distance_max"] = max(hit_distances) if hit_distances else None
    metrics["offtopic_top_distance_min"] = min(offtopic_top) if offtopic_top else None
    metrics["offtopic_top_distance_median"] = statistics.median(offtopic_top) if offtopic_top else None

    if cutoff is not None:

        def kept(r):
            return [d for d in r["distances"] if d <= cutoff]

        metrics["cutoff"] = cutoff
        metrics["answered"] = _rate(
            sum(1 for r in answerable if r["hit_distance"] is not None and r["hit_distance"] <= cutoff),
            len(answerable),
        )
        metrics["false_not_found"] = _rate(sum(1 for r in answerable if not kept(r)), len(answerable))
        metrics["offtopic_rejected"] = _rate(sum(1 for r in off_topic if not kept(r)), len(off_topic))
        metrics["avg_kept"] = (
            sum(len(kept(r)) for r in answerable) / len(answerable) if answerable else None
        )

        if metrics["answered"] is not None and metrics["offtopic_rejected"] is not None:
            metrics["balanced"] = (metrics["answered"] + metrics["offtopic_rejected"]) / 2

    return metrics


# ------------------------------------------------------------------ formatting

def pct(value):
    return "n/a" if value is None else f"{value * 100:.0f}%"


def num(value, digits=3):
    return "n/a" if value is None else f"{value:.{digits}f}"


def markdown_table(headers, rows):

    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]

    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")

    return "\n".join(lines)


def save_results(name, markdown, data):
    """Writes evaluation/results/<name>_<timestamp>.md and .json; returns the .md path."""

    from datetime import datetime

    os.makedirs(RESULTS_FOLDER, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    base = os.path.join(RESULTS_FOLDER, f"{name}_{stamp}")

    with open(base + ".md", "w", encoding="utf-8") as handle:
        handle.write(markdown)

    with open(base + ".json", "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, default=float)

    return base + ".md"
