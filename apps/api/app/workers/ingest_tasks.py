import logging
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models import SpecDocument
from app.db.session import engine
from app.workers.celery_app import celery

logger = logging.getLogger(__name__)


@celery.task(name="specforge.ingest", acks_late=True, reject_on_worker_lost=True)
def ingest(tenant_id: str, document_id: str) -> str:
    doc_id = UUID(document_id)
    lock_id = int.from_bytes(doc_id.bytes[:8], "big", signed=True)
    # Use a dedicated physical connection so a worker crash releases its database lock.
    with engine().connect() as connection:
        held: bool = connection.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_id}
        ).scalar_one()
        connection.commit()
        if not held:
            return "processing"
        try:
            with Session(connection, expire_on_commit=False) as db:
                query = select(SpecDocument).where(
                    SpecDocument.tenant_id == tenant_id, SpecDocument.id == doc_id
                )
                doc = db.scalar(query)
                if doc is None:
                    return "not_found"
                if doc.ingest_status == "ready":
                    return "ready"
                doc.ingest_status = "processing"
                db.commit()
                try:
                    from app.knowledge.indexer import finish_ingest

                    finish_ingest(db, doc)
                except Exception:
                    db.rollback()
                    doc = db.scalar(query)
                    if doc is not None:
                        doc.ingest_status = "failed"
                        db.commit()
                    logger.exception("Spec document ingestion failed (document_id=%s)", doc_id)
                    raise
                return "ready"
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_id})
            connection.commit()
