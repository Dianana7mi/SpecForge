import json
import re
import threading
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from typing import Any, cast
from uuid import UUID

import numpy as np
from rank_bm25 import BM25Okapi
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import SpecConstraint, SpecDocument, SpecEvidence, Workspace
from app.knowledge.comparability import precheck, rule_view
from app.knowledge.models import query_embedding, rerank
from app.knowledge.vectors import dense_search

MAX_CORPUS = 50_000
CORPUS_BYTES = 48 * 1024 * 1024
POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="specforge-dense")
index_lock = threading.Lock()
local_indexes: OrderedDict[str, tuple[BM25Okapi | None, list[list[Any]]]] = OrderedDict()


def terms(content: str) -> list[str]:
    return re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]", content.casefold())


def fuse(*rankings: list[str]) -> list[str]:
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, evidence_id in enumerate(ranking, 1):
            scores[evidence_id] += 1 / (60 + rank)
    return sorted(scores, key=lambda evidence_id: (-scores[evidence_id], evidence_id))


def scope(tenant: str, workspace: UUID):
    return (
        SpecEvidence.tenant_id == tenant,
        SpecEvidence.workspace_id == workspace,
        SpecDocument.tenant_id == tenant,
        SpecDocument.workspace_id == workspace,
        SpecDocument.ingest_status == "ready",
    )


def joined():
    return and_(
        SpecEvidence.doc_id == SpecDocument.id,
        SpecEvidence.tenant_id == SpecDocument.tenant_id,
        SpecEvidence.workspace_id == SpecDocument.workspace_id,
    )


def compile_index(rows: list[list[Any]]) -> tuple[BM25Okapi | None, list[list[Any]]]:
    return (BM25Okapi([row[1] for row in rows]) if rows else None, rows)


def load_corpus(db: Session, workspace: Workspace, use_cache: bool):
    cache_key = f"bm25:{workspace.id}:v{workspace.bm25_index_version}"
    if use_cache:
        with index_lock:
            if cache_key in local_indexes:
                local_indexes.move_to_end(cache_key)
                return local_indexes[cache_key], "local"
        try:
            with Redis.from_url(
                settings().redis_url.get_secret_value(), socket_timeout=2, socket_connect_timeout=2
            ) as redis:
                snapshot = redis.get(cache_key)
            if snapshot:
                result = compile_index(json.loads(snapshot))
                store_local(cache_key, result)
                return result, "redis"
        except RedisError:
            pass
    fetched = db.execute(
        select(SpecEvidence.id, SpecEvidence.raw_content, SpecEvidence.metadata_json)
        .join(SpecDocument, joined())
        .where(*scope(workspace.tenant_id, workspace.id))
        .order_by(SpecEvidence.id)
        .limit(MAX_CORPUS + 1)
    )
    rows: list[list[Any]] = []
    total = 0
    for evidence_id, raw, raw_metadata in fetched:
        metadata = cast(dict[str, Any], raw_metadata)
        passage = f"{raw} {metadata.get('row_context', '')}"
        total += len(passage.encode("utf-8"))
        if len(rows) >= MAX_CORPUS or total > CORPUS_BYTES:
            raise ValueError("Workspace exceeds lexical index limits")
        rows.append(
            [
                str(evidence_id),
                terms(passage) or ["_"],
                {
                    k: metadata[k]
                    for k in (
                        "doc_version",
                        "domain",
                        "module",
                        "api_name",
                        "severity",
                    )
                    if k in metadata
                },
            ]
        )
    result = compile_index(rows)
    if use_cache:
        # A concurrent ingest can change the corpus while this query runs. Never cache it under an old version.
        version = db.scalar(
            select(Workspace.bm25_index_version).where(
                Workspace.tenant_id == workspace.tenant_id,
                Workspace.id == workspace.id,
            )
        )
        if version == workspace.bm25_index_version:
            try:
                with Redis.from_url(
                    settings().redis_url.get_secret_value(), socket_timeout=2, socket_connect_timeout=2
                ) as redis:
                    redis.set(cache_key, json.dumps(rows, ensure_ascii=False, separators=(",", ":")), ex=3600)
            except RedisError:
                pass
            store_local(cache_key, result)
    return result, "miss"


def store_local(key, index) -> None:
    with index_lock:
        local_indexes[key] = index
        local_indexes.move_to_end(key)
        while len(local_indexes) > 4:
            local_indexes.popitem(last=False)


def lexical_search(index, query: str, filters: dict[str, str], limit: int) -> list[str]:
    model, rows = index
    words = terms(query)
    if not model or not words:
        return []
    scores = model.get_scores(words)
    tokens = set(words)
    eligible = [
        i
        for i, (_, doc_terms, fields) in enumerate(rows)
        if tokens.intersection(doc_terms) and all(fields.get(k) == v for k, v in filters.items())
    ]
    return [rows[i][0] for i in sorted(eligible, key=lambda i: -scores[i])[:limit]]


def evidence_view(row: SpecEvidence) -> dict[str, Any]:
    return {
        "id": row.id,
        "doc_id": row.doc_id,
        "evidence_type": row.evidence_type,
        "page_number": row.page_number,
        "section_path": row.section_path,
        "table_id": row.table_id,
        "row_index": row.row_index,
        "col_index": row.col_index,
        "raw_content": row.raw_content,
        "metadata": row.metadata_json,
    }


def search(
    db: Session,
    workspace: Workspace,
    query: str,
    filters: dict[str, str],
    top_n: int,
    *,
    use_cache: bool = True,
) -> dict[str, Any]:
    start = perf_counter()
    tenant, ws = workspace.tenant_id, workspace.id
    limit = max(16, 2 * top_n)
    vector = list(query_embedding(query))
    dense = POOL.submit(
        dense_search, vector, {**filters, "tenant_id": tenant, "workspace_id": str(ws)}, limit
    )
    index, cache = load_corpus(db, workspace, use_cache)
    lexical = lexical_search(index, query, filters, limit)
    candidates = fuse(dense.result(), lexical)[:limit]
    filters_sql = [SpecEvidence.metadata_json[k].astext == v for k, v in filters.items()]
    found = list(
        db.scalars(
            select(SpecEvidence)
            .join(SpecDocument, joined())
            .where(
                *scope(tenant, ws),
                *filters_sql,
                SpecEvidence.id.in_([UUID(value) for value in candidates]),
            )
        )
    )
    by_id = {str(row.id): row for row in found}
    ordered = [by_id[item] for item in candidates if item in by_id]
    if ordered:
        distances = rerank(
            query, [f"{r.raw_content} {r.metadata_json.get('row_context', '')}" for r in ordered]
        )
        order = np.argsort(-np.asarray(distances), kind="stable")[:top_n]
        selected = [ordered[i] for i in order]
    else:
        selected = []
    # Cell hits carry their original row. Link constraints by exact source row, not guessed text.
    source_rows = {(e.doc_id, e.table_id, e.row_index) for e in selected if e.table_id is not None}
    rules: list[SpecConstraint] = []
    if source_rows:
        from sqlalchemy import tuple_

        rule_query = (
            select(SpecConstraint)
            .join(SpecEvidence, SpecConstraint.evidence_id == SpecEvidence.id)
            .join(
                SpecDocument,
                joined(),
            )
            .where(SpecConstraint.tenant_id == tenant, SpecConstraint.workspace_id == ws, *scope(tenant, ws))
        )
        direct = list(
            db.scalars(
                rule_query.where(
                    tuple_(SpecEvidence.doc_id, SpecEvidence.table_id, SpecEvidence.row_index).in_(
                        source_rows
                    )
                )
            )
        )
        if direct:
            rules = list(
                db.scalars(
                    rule_query.where(
                        *filters_sql,
                        tuple_(SpecConstraint.domain, SpecConstraint.subject_key).in_(
                            {(rule.domain, rule.subject_key) for rule in direct}
                        ),
                    )
                )
            )
    return {
        "evidences": [evidence_view(row) for row in selected],
        "constraints": [rule_view(rule) for rule in rules],
        "precheck_issues": precheck(rules),
        "index_version": workspace.bm25_index_version,
        "bm25_cache": cache,
        "elapsed_ms": round((perf_counter() - start) * 1000, 2),
    }
