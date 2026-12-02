"""Generate the synthetic evaluation files on demand."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from docx import Document as WordDocument

from .dataset import DOCUMENTS


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(text: str, width: int = 82) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines or [""]


def _content_stream(pages: list[list[str]]) -> bytes:
    commands = ["BT", "/F1 11 Tf", "72 720 Td"]
    first = True
    for page_lines in pages:
        for line in page_lines:
            for wrapped in _wrap(line):
                if not first:
                    commands.append("0 -16 Td")
                commands.append(f"({_escape_pdf_text(wrapped)}) Tj")
                first = False
    commands.append("ET")
    return "\n".join(commands).encode("latin-1")


def pdf_bytes(pages: list[list[str]]) -> bytes:
    """Build a small, valid, multi-page PDF without an external PDF library."""
    objects: dict[int, bytes] = {}
    page_ids = []
    content_ids = []
    next_id = 4
    for _ in pages:
        page_ids.append(next_id)
        content_ids.append(next_id + 1)
        next_id += 2

    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode()
    objects[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    for page_id, content_id, lines in zip(page_ids, content_ids, pages):
        objects[page_id] = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            "/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {content_id} 0 R >>"
        ).encode()
        stream = _content_stream([lines])
        objects[content_id] = (
            b"<< /Length "
            + str(len(stream)).encode()
            + b" >>\nstream\n"
            + stream
            + b"\nendstream"
        )

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(output)
        output += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
    xref_offset = len(output)
    size = max(objects) + 1
    output += f"xref\n0 {size}\n".encode()
    output += b"0000000000 65535 f \n"
    for number in range(1, size):
        output += f"{offsets.get(number, 0):010d} 00000 n \n".encode()
    output += (
        f"trailer\n<< /Size {size} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode()
    return bytes(output)


def docx_bytes(blocks) -> bytes:
    document = WordDocument()
    for block in blocks:
        if block[0] == "heading":
            document.add_heading(block[2], level=block[1])
        elif block[0] == "para":
            document.add_paragraph(block[1])
        elif block[0] == "table":
            rows = block[1]
            table = document.add_table(rows=len(rows), cols=len(rows[0]))
            for row_index, row in enumerate(rows):
                for column_index, value in enumerate(row):
                    table.cell(row_index, column_index).text = value
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def build_corpus(directory: str | Path) -> list[dict]:
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    corpus = []
    for index, spec in enumerate(DOCUMENTS, start=1):
        if spec["kind"] == "txt":
            data = spec["content"].encode("utf-8")
        elif spec["kind"] == "pdf":
            data = pdf_bytes(spec["pages"])
        elif spec["kind"] == "docx":
            data = docx_bytes(spec["blocks"])
        else:  # pragma: no cover - dataset is fixed
            raise ValueError(f"Unsupported corpus kind: {spec['kind']}")
        path = root / spec["filename"]
        path.write_bytes(data)
        corpus.append(
            {
                "id": index,
                "key": spec["key"],
                "filename": spec["filename"],
                "title": spec["title"],
                "kind": spec["kind"],
                "data": data,
                "path": path,
            }
        )
    return corpus
