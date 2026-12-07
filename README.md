# BrainyBinder


**Your notes, answered.** BrainyBinder is a personal study assistant: upload your PDFs, then ask questions about them in plain English. Answers come from your own notes, with the exact document and page they came from.

[![Watch the BrainyBinder demo](https://img.youtube.com/vi/s_kXZ-xDktA/maxresdefault.jpg)](https://youtu.be/s_kXZ-xDktA)

**[▶ Watch the demo](https://youtu.be/s_kXZ-xDktA)**


## Features

- **Ask across all your notes.** No need to say which document; BrainyBinder searches everything you've uploaded.
- **Cited answers.** Every answer shows its sources as tabs (document + page). Click a tab to see the exact passage.
- **Full-document summaries.** "Summarize Java.pdf" reads *every* section of the document, not just a few matching passages. Summaries are cached, so asking again is instant.
- **Follow-up questions.** "Explain that more simply" works, because recent conversation is sent with each question.
- **Honest about gaps.** If your notes don't cover a question, it says so. Any general explanation is clearly separated under **"Beyond your notes"**.
- **Resilient to API problems.** Bounded timeouts, controlled retries and an automatic fallback model; if the AI service is busy, you get a clear message instead of a crash.
- **Notebook-style chat UI.** A binder with color-coded document tabs, drag-and-drop PDF upload, and a lined-paper conversation view.

## How it works

```mermaid
flowchart LR
    subgraph Upload
        A[PDF] --> B[Extract text per page<br/>pypdf + cleanup]
        B --> C[Sentence-aware chunks<br/>~900 chars, ~150 overlap]
        C --> D[Embeddings<br/>all-MiniLM-L6-v2]
        D --> E[(ChromaDB<br/>cosine distance)]
    end

    subgraph Ask
        Q[Question] --> R{Summary of a<br/>named document?}
        R -- yes --> S[All chunks of that<br/>document, in order] --> L
        R -- no --> T[Embed question and<br/>search ChromaDB] --> U[Drop weak matches<br/>distance cutoff] --> L
        L[Gemini] --> V[Answer + sources]
    end

    E -.-> S
    E -.-> T
```

1. **Ingestion:** each PDF is read page by page, cleaned (including re-joining words split by line-end hyphens), and split into overlapping chunks on sentence boundaries. Each chunk is embedded and stored in ChromaDB with its file name, chunk number and page.
2. **Questions:** the question is embedded and matched against all chunks. Matches above a distance cutoff are discarded, so unrelated notes never reach the model. The remaining chunks, plus the last few conversation turns, are sent to Gemini with instructions to answer from the notes first.
3. **Summaries:** when a question asks to summarize a named document, BrainyBinder skips search and sends every chunk of that document, in order. Very long documents are summarized section by section, then combined. The result is cached on disk.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | Next.js (App Router), React, TypeScript, Tailwind CSS |
| Backend | Python, FastAPI, Uvicorn |
| Vector store | ChromaDB (persistent, cosine similarity) |
| Embeddings | Sentence Transformers, `all-MiniLM-L6-v2` (384 dimensions, runs locally) |
| LLM | Google Gemini API (`google-genai`) |
| PDF parsing | pypdf |

## Project structure

```
brainybinder/
├── app.py                  # FastAPI app: /query, /upload, /documents
├── config.py               # All settings (models, chunk size, cutoffs, paths)
├── ingest.py               # Re-index every PDF in data/
├── requirements.txt
├── .env.example            # Copy to .env and add your API key
├── services/
│   ├── pdf_loader.py       # Page-by-page text extraction
│   ├── text_cleaner.py     # Whitespace and hyphenation cleanup
│   ├── chunker.py          # Sentence-aware chunking with overlap
│   ├── embedder.py         # Batched sentence-transformer embeddings
│   ├── vector_store.py     # ChromaDB storage and search
│   ├── retriever.py        # Search + relevance cutoff
│   ├── document_matcher.py # Detects named documents and summary requests
│   ├── summarizer.py       # Full-document summaries with caching
│   ├── document_service.py # Indexing pipeline
│   └── llm.py              # Gemini calls, retries, fallback, prompts
└── frontend/
    ├── app/                # page.tsx (chat), layout.tsx (fonts)
    ├── components/         # Binder, MessageCard, Composer, theme
    └── lib/api.ts          # Backend API client
```

Generated at runtime and not committed: `data/` (uploaded PDFs), `vector_store/`, `summaries/`.

## Getting started

### Prerequisites

- Python 3.10+
- Node.js 18+
- A Gemini API key from [Google AI Studio](https://aistudio.google.com/)

### 1. Backend

```bash
git clone https://github.com/shreya106/brainybinder.git
cd brainybinder

python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env              # then put your key in .env
```

Minimal `.env`:

```
GEMINI_API_KEY=your-key-here
GEMINI_MODEL=gemini-flash-latest
GEMINI_FALLBACK_MODEL=gemini-flash-lite-latest
```

Start the API (it runs on http://127.0.0.1:8000):

```bash
python -m uvicorn app:app --reload
```

Optional: to index PDFs you've placed in `data/` directly, run `python ingest.py`.

### 2. Frontend

In a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:3000, add a PDF in the binder, and start asking.

## Configuration

All settings live in `config.py`; the ones you're likely to change can be set in `.env`.

| Setting | Default | What it does |
|---|---|---|
| `GEMINI_MODEL` | (required) | Main model for answers and summaries |
| `GEMINI_FALLBACK_MODEL` | none | Used automatically when the main model is overloaded or out of quota |
| `GEMINI_THINKING_BUDGET` | unset | `0` disables "thinking" on models that support it, for faster answers |
| `LLM_TIMEOUT_SECONDS` | 30 | Max wait for an answer before trying again or falling back |
| `ALLOW_GENERAL_KNOWLEDGE` | true | `false` = answers strictly from your notes |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | 900 / 150 | Characters per chunk and carried-over context |
| `TOP_K` | 5 | Chunks retrieved per question |
| `MAX_DISTANCE` | 0.65 | Relevance cutoff (lower = stricter) |

## API

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/query` | `{ "question": "...", "history": [{ "question", "answer" }] }` → `{ answer, mode, sources }` |
| `POST` | `/upload` | Multipart PDF upload; indexes it immediately |
| `GET` | `/documents` | Lists indexed documents |
| `DELETE` | `/documents/{filename}` | Removes a document, its index entries and its cached summary |

Interactive docs are available at http://127.0.0.1:8000/docs while the backend is running.

## Engineering notes

Problems found while testing, and how they were fixed:

- **2–3 minute responses.** The Gemini SDK was silently retrying "model overloaded" errors. Replaced with a hard timeout, at most two attempts, and an automatic fallback model; quota errors skip straight to the fallback.
- **Redundant chunks.** The old chunker repeated the whole last sentence as overlap. In one paper, the title block (no full stops, so one long "sentence") became chunk 0 and was then repeated at the start of chunk 1, so chunk 0 was fully contained in chunk 1. Overlap is now capped at 150 characters, and over-long sentences are split.
- **Chunks over the size limit.** The test suite found that carried-over overlap plus a long next sentence could make a chunk exceed the limit (1,004 characters with a 900 limit). Overlap is now trimmed so every chunk fits.
- **Incomplete summaries.** Summaries used to come from the top 20 search matches, so whole sections were missing. They now read every chunk in order.
- **Irrelevant context.** Search always returned a fixed number of chunks, however unrelated. A cosine-distance cutoff now filters weak matches, which is also what allows an honest "not in your notes".
- **Broken words from PDFs.** Line-end hyphenation ("pro- cessed") is re-joined before chunking.

## Limitations

- PDFs only, and they need a text layer (scanned images aren't OCR'd yet).
- Broad questions such as "what are the key ideas in my notes?" may not match any single passage; use a document's **Summary** button for overviews.
- Designed as a single-user local app (no accounts or authentication).
- The Gemini free tier has a small daily request limit per model.

## Testing and evaluation

```bash
pip install -r requirements-dev.txt
python -m pytest                          # 64 unit tests, no API calls
python evaluation/run_eval.py             # retrieval metrics on your real index
python evaluation/experiments.py          # compare pipelines, chunk sizes, cutoffs
```

- **Unit tests** (`tests/`) cover text cleaning, chunking (including regression tests for past bugs), summary detection, the relevance cutoff, Gemini retry and fallback rules, and summary caching. They never load the embedding model, touch `vector_store/`, or call Gemini.
- **Evaluation** (`evaluation/`) scores retrieval on a question set with known answers: hit rate, MRR, how often answers are wrongly cut, and how often off-topic questions correctly get "not in your notes". See [evaluation/README.md](evaluation/README.md).

## Roadmap

- [ ] Streaming answers (text appears as it's generated)
- [ ] Answer broad questions from cached document summaries
- [ ] Save typed or pasted text as a note
- [ ] OCR for scanned PDFs
- [x] Retrieval evaluation set with accuracy metrics
- [ ] Deployment with a public demo link

## Author

Built by **Shreya Galurgi**.
