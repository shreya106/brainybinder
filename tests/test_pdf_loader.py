import pytest

from services.pdf_loader import extract_pages


def test_damaged_pdf_raises_a_clear_error(tmp_path):
    """A cut-off PDF must not crash ingest.py or the upload endpoint."""
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n")  # no end marker

    with pytest.raises(ValueError, match="broken.pdf could not be read"):
        extract_pages(str(broken))


def test_not_a_pdf_raises_a_clear_error(tmp_path):
    fake = tmp_path / "notes.pdf"
    fake.write_text("just some text, not a PDF")

    with pytest.raises(ValueError, match="notes.pdf could not be read"):
        extract_pages(str(fake))
