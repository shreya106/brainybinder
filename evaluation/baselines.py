"""
The ORIGINAL (v1) text cleaning and chunking, kept unchanged so the
experiments can compare it with the current pipeline, and the tests can
show the bug it had.

v1 pipeline:
  - all pages joined into one string with no separator
  - whitespace collapsed (no re-joining of words split by line-end hyphens)
  - 500-character chunks, overlap = the whole last sentence
  - no page numbers
"""

import re

from pypdf import PdfReader


def old_clean_text(text):

    return re.sub(r"\s+", " ", text).strip()


def old_extract_text(pdf_path):

    text = ""

    for page in PdfReader(pdf_path).pages:
        extracted = page.extract_text()
        if extracted:
            text += extracted

    return old_clean_text(text)


def old_chunk_text(text, chunk_size=500, overlap_sentences=1):

    sentences = re.split(r"(?<=[.!?])\s+", text)

    chunks = []
    current_sentences = []
    current_length = 0

    for sentence in sentences:

        if current_length + len(sentence) <= chunk_size:
            current_sentences.append(sentence)
            current_length += len(sentence)

        else:
            chunks.append(" ".join(current_sentences))
            current_sentences = current_sentences[-overlap_sentences:]
            current_length = sum(len(s) for s in current_sentences)
            current_sentences.append(sentence)
            current_length += len(sentence)

    if current_sentences:
        chunks.append(" ".join(current_sentences))

    return chunks
