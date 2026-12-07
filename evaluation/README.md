# Evaluation

Measures how well BrainyBinder finds the right part of your notes, so
choices like chunk size and the 0.65 cutoff are backed by numbers.
No Gemini calls are made unless you ask for them, so no quota is used.

| File | What it does |
|---|---|
| `questions.json` | Test questions with known answers, plus off-topic ones |
| `run_eval.py` | Scores your **real** app: your index, model and cutoff |
| `experiments.py` | Compares settings (old vs new pipeline, chunk sizes, cutoffs) |
| `baselines.py` | The original v1 cleaning and chunking, kept for comparison |
| `results/` | Every run saves a Markdown report (for the write-up) and raw JSON |

## Run it

From the project folder, with the virtual environment active:

```bash
python ingest.py                          # make sure every PDF is indexed
python evaluation/run_eval.py --check     # check the questions file
python evaluation/run_eval.py             # retrieval metrics
python evaluation/experiments.py          # comparison tables
```

Optional: `python evaluation/run_eval.py --with-llm 6` also times 6 full
answers through Gemini (3 answerable, 3 off-topic). This uses 6 requests
of your daily quota.

## Adding your own questions

Each answerable question names the PDF that answers it and one or more
short phrases copied **exactly** from that answer:

```json
{"id": "sd-01", "type": "answerable", "source": "System Design Playbook.pdf",
 "question": "How do you keep a cache consistent with the database?",
 "answer_phrases": ["cache invalidation"]}
```

Off-topic questions have nothing in your notes:

```json
{"id": "off-09", "type": "off_topic", "question": "What is the best pizza topping?"}
```

Tips:
- **Word the question differently from the notes.** That tests search by meaning.
- **Keep phrases short (2–6 words)** and copy them from the PDF text. If
  `--check` says a phrase is split across two chunks, pick a shorter one.
- **Aim for 2–3 questions per document** across your PDFs, plus about 10
  off-topic ones. Off-topic questions must be truly unrelated to *all* of
  your notes (no tech topics if you have tech notes).

## What the numbers mean

| Metric | Meaning |
|---|---|
| Hit@k | Share of questions whose answer chunk is in the top k results |
| MRR | Mean reciprocal rank: 1.0 means the answer is always ranked first |
| Answered | Answer chunk retrieved **and** kept by the cutoff |
| False "not found" | Answer exists, but every chunk was cut |
| Off-topic rejected | Off-topic question correctly got "not in your notes" |
| Balanced | Average of Answered and Off-topic rejected |
