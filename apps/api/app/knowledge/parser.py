from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc import DocItem, TableItem

from app.config import MAX_UPLOAD


@dataclass
class Block:
    content: str
    page: int
    kind: str = "text_chunk"
    section: str | None = None
    table_id: str | None = None
    row: int | None = None
    col: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


# Adapted from PaperMind's Docling table and paragraph traversal (MIT).
@lru_cache
def converter() -> DocumentConverter:
    return DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.DOCX, InputFormat.MD],
        format_options={
            InputFormat.PDF: PdfFormatOption(
                backend=PyPdfiumDocumentBackend,
                pipeline_options=PdfPipelineOptions(do_ocr=False, do_table_structure=True),
            )
        },
    )


def parse(path: Path) -> list[Block]:
    if path.suffix == ".docx":
        with ZipFile(path) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > 80 * 1024 * 1024:
                raise ValueError("Expanded DOCX exceeds 80 MiB")
    result = converter().convert(path, max_num_pages=150, max_file_size=MAX_UPLOAD)
    document = result.document
    blocks: list[Block] = []
    section = None
    for item, _ in document.iterate_items():
        if not isinstance(item, DocItem):
            continue
        label = item.label.value
        page = item.prov[0].page_no if item.prov else 0
        content = getattr(item, "text", "")
        if label in ("title", "section_header"):
            section = content
        if isinstance(item, TableItem):
            table_id = item.self_ref
            rows: dict[int, dict[int, str]] = {}
            headers: dict[int, str] = {}
            for cell in item.data.table_cells:
                r, c = cell.start_row_offset_idx, cell.start_col_offset_idx
                rows.setdefault(r, {})[c] = cell.text
                if cell.column_header:
                    headers[c] = cell.text
            if rows:
                headers = {**rows[min(rows)], **headers}
            for r, cells in sorted(rows.items()):
                values = {headers.get(c, str(c)).strip().casefold(): v for c, v in cells.items()}
                context = " | ".join(f"{k}: {v}" for k, v in values.items())
                blocks.append(
                    Block(context, page, "table_row", section, table_id, r, metadata={"fields": values})
                )
                for c, value in cells.items():
                    blocks.append(
                        Block(
                            value,
                            page,
                            "table_cell",
                            section,
                            table_id,
                            r,
                            c,
                            {"column": headers.get(c), "row_context": context, "fields": values},
                        )
                    )
        elif content.strip():
            for start in range(0, len(content), 1600):
                blocks.append(Block(content[start : start + 1800], page, section=section))
        if len(blocks) > 30_000:
            raise ValueError("Document contains more than 30,000 evidence blocks")
    if not blocks:
        raise ValueError("No text or table evidence extracted")
    return blocks
