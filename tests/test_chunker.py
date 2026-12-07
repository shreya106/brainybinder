import os
import re

import pytest

from evaluation.baselines import old_chunk_text
from services.chunker import chunk_pages

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# A title block with no full stops, like the start of report.pdf: the
# sentence splitter sees it as one long "sentence".
TITLE_BLOCK = (
    "Exploring Chess Conversations Across Reddit and 4chan Data Collection "
    "System Implementation Dev Desai Binghamton University Binghamton NY USA "
    "Dev Nagi Binghamton University Binghamton NY USA Abstract We implemented "
    "a continuously operating data collection system to gather chess related "
    "discussions from Reddit and 4chan using a distributed job queue that runs "
    "around the clock without manual intervention"
)
BODY = " ".join(
    f"Sentence {i} explains one small idea about the collection system." for i in range(30)
)


def texts(chunks):
    return [chunk["text"] for chunk in chunks]


# ------------------------------------------------------------ the original bug

def test_old_chunker_repeated_the_title_block():
    """
    Documents the v1 bug: the overlap repeated the whole last "sentence",
    so the title block was a chunk on its own AND the start of the next
    chunk, which made chunk 0 a redundant copy contained in chunk 1.
    """
    long_next_sentence = (
        "Our system uses a distributed job queue to manage self-perpetuating data "
        "collection jobs that run all day and all night without manual intervention, "
        "and it collected over fifty thousand posts during development."
    )
    chunks = old_chunk_text(f"{TITLE_BLOCK}. {long_next_sentence} {BODY}", chunk_size=500)

    assert chunks[0].startswith("Exploring Chess")
    assert chunks[0] in chunks[1]           # chunk 0 is fully repeated inside chunk 1


def test_new_chunker_never_repeats_a_whole_chunk():
    chunks = texts(chunk_pages([(1, TITLE_BLOCK + ". " + BODY)], chunk_size=500, overlap=150))

    for i, chunk in enumerate(chunks):
        for j, other in enumerate(chunks):
            if i != j:
                assert chunk not in other, f"chunk {i} is contained in chunk {j}"


# ------------------------------------------------------------ size limits

@pytest.mark.parametrize("chunk_size", [300, 500, 900, 1200])
def test_chunks_never_exceed_chunk_size(chunk_size):
    long_sentence = ("word " * 250).strip() + "."
    text = f"{BODY} {long_sentence} {BODY} {TITLE_BLOCK}"

    for chunk in texts(chunk_pages([(1, text)], chunk_size=chunk_size, overlap=150)):
        assert len(chunk) <= chunk_size


def test_overlap_plus_long_sentence_stays_within_limit():
    """
    Regression test: carried-over overlap followed by a long sentence used
    to produce a 1,004-character chunk with chunk_size=900.
    """
    short = " ".join(f"Short sentence number {i} here." for i in range(40))
    long_sentence = ("word " * 176).strip() + "."
    pages = [(1, f"{short} {long_sentence} {short}")]

    assert max(len(c) for c in texts(chunk_pages(pages, chunk_size=900, overlap=150))) <= 900


def test_oversized_sentence_is_split_on_word_boundaries():
    words = [f"word{i}" for i in range(200)]
    chunks = texts(chunk_pages([(1, " ".join(words))], chunk_size=300, overlap=0))

    # Every word survives intact; none is cut in half.
    joined_words = " ".join(chunks).split()
    assert joined_words == words


# ------------------------------------------------------------ content

def test_every_sentence_appears_whole_in_some_chunk():
    sentences = re.split(r"(?<=[.!?])\s+", BODY)
    chunks = texts(chunk_pages([(1, BODY)], chunk_size=400, overlap=100))

    for sentence in sentences:
        assert any(sentence in chunk for chunk in chunks)


def test_overlap_carries_end_of_previous_chunk():
    chunks = texts(chunk_pages([(1, BODY)], chunk_size=400, overlap=100))

    assert len(chunks) > 1
    for previous, current in zip(chunks, chunks[1:]):
        last_sentence = re.split(r"(?<=[.!?])\s+", previous)[-1]
        assert current.startswith(last_sentence)


def test_page_number_is_the_page_a_chunk_starts_on():
    pages = [(1, BODY), (2, BODY.replace("Sentence", "Line")), (3, "Final page text.")]
    chunks = chunk_pages(pages, chunk_size=400, overlap=0)

    assert chunks[0]["page"] == 1
    assert chunks[-1]["page"] in (2, 3)
    assert [c["page"] for c in chunks] == sorted(c["page"] for c in chunks)


def test_no_pages_gives_no_chunks():
    assert chunk_pages([]) == []


# ------------------------------------------------------------ real sample PDF

@pytest.mark.parametrize("name", ["report.pdf", "Java.pdf"])
def test_sample_pdfs_have_no_redundant_chunks(name):
    path = os.path.join(ROOT, "data", name)
    if not os.path.exists(path):
        pytest.skip(f"data/{name} not present")

    from services.pdf_loader import extract_pages

    chunks = texts(chunk_pages(extract_pages(path)))

    assert all(len(chunk) <= 900 for chunk in chunks)
    assert len(chunks) == len(set(chunks))
    for i, chunk in enumerate(chunks):
        assert not any(chunk in other for j, other in enumerate(chunks) if j != i)
