from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import SpecConstraint, SpecDocument, SpecEvidence, Workspace
from app.knowledge.comparability import table_constraint
from app.knowledge.models import embed
from app.knowledge.parser import Block, parse
from app.knowledge.vectors import upsert

FILTER_KEYS = ("doc_version", "domain", "module", "api_name", "severity")


def point(item_id: UUID, vector: list[float], payload: dict[str, Any]) -> dict[str, Any]:
    return {"id": str(item_id), "vector": vector, "payload": payload}


def index_blocks(db: Session, doc: SpecDocument, blocks: list[Block]) -> None:
    base = {
        "tenant_id": doc.tenant_id,
        "workspace_id": str(doc.workspace_id),
        "doc_version": doc.doc_version,
        "doc_id": str(doc.id),
    }
    ev_points, rule_points, rule_items = [], [], []
    passages = [
        f"{block.section or ''}\n{block.content}\n{block.metadata.get('row_context', '')}" for block in blocks
    ]
    unique = list(dict.fromkeys(passages))
    vectors = dict(zip(unique, embed(unique), strict=True))
    for i, (block, passage) in enumerate(zip(blocks, passages, strict=True)):
        vector = vectors[passage]
        fields = block.metadata.get("fields", {})
        meta = {**block.metadata, "doc_version": doc.doc_version}
        for key in FILTER_KEYS[1:]:
            if fields.get(key):
                meta[key] = fields[key].strip()
        rule = table_constraint(fields) if block.kind == "table_row" else None
        if rule:
            meta.update({key: str(rule[key]) for key in ("domain", "severity")})
        evidence = SpecEvidence(
            id=uuid5(doc.id, f"evidence:{i}"),
            tenant_id=doc.tenant_id,
            workspace_id=doc.workspace_id,
            doc_id=doc.id,
            evidence_type=block.kind,
            page_number=block.page,
            section_path=block.section,
            table_id=block.table_id,
            row_index=block.row,
            col_index=block.col,
            raw_content=block.content,
            metadata_json=meta,
        )
        db.add(evidence)
        payload = {
            **base,
            **{key: meta[key] for key in FILTER_KEYS if key in meta},
            "evidence_id": str(evidence.id),
        }
        ev_points.append(point(evidence.id, vector, payload))
        if rule:
            item = SpecConstraint(
                id=uuid5(evidence.id, "constraint"),
                tenant_id=doc.tenant_id,
                workspace_id=doc.workspace_id,
                evidence_id=evidence.id,
                **rule,
            )
            rule_items.append(item)
            rule_points.append(point(item.id, vector, {**payload, "subject_key": item.subject_key}))
    db.flush()
    db.add_all(rule_items)
    db.flush()
    upsert("document", [point(doc.id, embed([doc.title])[0], base)])
    upsert("evidence", ev_points)
    upsert("constraint", rule_points)


def finish_ingest(db: Session, doc: SpecDocument) -> None:
    path = Path(doc.storage_uri)
    with path.open("rb") as stream:
        if sha256(stream.read()).hexdigest() != doc.file_sha256:
            raise ValueError("Stored document checksum changed")
    blocks = parse(path)
    index_blocks(db, doc, blocks)
    workspace = db.scalar(
        select(Workspace)
        .where(
            Workspace.tenant_id == doc.tenant_id,
            Workspace.id == doc.workspace_id,
        )
        .with_for_update()
    )
    if workspace is None:
        raise ValueError("Workspace deleted")
    workspace.bm25_index_version += 1
    doc.ingest_status = "ready"
    db.commit()
