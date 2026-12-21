"""Compare cold and warm lexical paths with real PostgreSQL, Redis, Qdrant and local models."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median, quantiles
from uuid import uuid4

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.db.models import SpecDocument, Workspace
from app.db.session import engine
from app.knowledge.indexer import index_blocks
from app.knowledge.parser import Block
from app.knowledge.retriever import search
from app.knowledge.vectors import client, collection


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--samples", type=int, choices=range(8, 65), default=16)
    args = parser.parse_args()
    workspace_id = uuid4()
    tenant = f"benchmark-{workspace_id.hex}"
    with Session(engine()) as db:
        workspace = Workspace(
            id=workspace_id,
            tenant_id=tenant,
            name="Synthetic contract benchmark",
            repo_root_path="benchmark://descriptive-corpus",
            current_tree_hash="0" * 64,
        )
        db.add(workspace)
        db.flush()
        document = SpecDocument(
            id=uuid4(),
            workspace_id=workspace_id,
            tenant_id=tenant,
            title="Synthetic contract rules",
            doc_version="bench-1",
            file_sha256="0" * 64,
            storage_uri="benchmark://generated",
            ingest_status="processing",
            idempotency_key=workspace_id.hex,
        )
        db.add(document)
        db.flush()
        blocks = [
            Block(
                f"Order contract field amount_{i % 200:03d}. Decimal amount uses CNY units.",
                i // 40 + 1,
                metadata={"fields": {"module": "orders"}},
            )
            for i in range(10_000)
        ]
        index_blocks(db, document, blocks)
        document.ingest_status = "ready"
        workspace.bm25_index_version = 1
        db.commit()

    def once(use_cache: bool) -> dict:
        with Session(engine()) as db:
            row = db.get(Workspace, workspace_id)
            result = search(db, row, "amount_042 decimal CNY", {"module": "orders"}, 5, use_cache=use_cache)
            assert result["evidences"]
            return result

    try:
        once(True)
        output = {"evidence_count": 10_000, "concurrency": 4, "samples_per_path": args.samples, "paths": {}}
        with ThreadPoolExecutor(max_workers=4) as pool:
            for cache in (False, True):
                results = list(pool.map(once, [cache] * args.samples))
                times = [result["elapsed_ms"] for result in results]
                output["paths"]["warm" if cache else "cold"] = {
                    "p50_ms": round(median(times), 2),
                    "p95_ms": round(quantiles(times, n=100, method="inclusive")[94], 2),
                    "cache_hits": sum(result["bm25_cache"] != "miss" for result in results),
                }
        report = json.dumps(output, ensure_ascii=False, indent=2)
        print(report)
        if args.output:
            args.output.write_text(report + "\n", encoding="utf-8")
    finally:
        filters = {
            "must": [
                {"key": "workspace_id", "match": {"value": str(workspace_id)}},
                {"key": "tenant_id", "match": {"value": tenant}},
            ]
        }
        for level in ("document", "evidence", "constraint"):
            response = client().post(f"{collection(level)}/points/delete?wait=true", json={"filter": filters})
            if response.status_code != 404:
                response.raise_for_status()
        with Session(engine()) as db:
            db.execute(delete(Workspace).where(Workspace.id == workspace_id, Workspace.tenant_id == tenant))
            db.commit()


if __name__ == "__main__":
    main()
