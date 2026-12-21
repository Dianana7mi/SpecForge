import io
import os
import time
from uuid import uuid4

import httpx
import pytest
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

from app.auth import Identity, issue_token

pytestmark = pytest.mark.integration


def make_pdf() -> bytes:
    stream = io.BytesIO()
    table = Table(
        [
            ["domain", "subject_key", "constraint_type", "expected_value_json", "api_name"],
            ["api_contract", "order_amount", "type_check", '{"unit":"CNY","type":"decimal"}', "/v1/orders"],
            ["api_contract", "tax_amount", "type_check", '{"unit":"USD","type":"decimal"}', "/v1/orders"],
        ],
        colWidths=[75, 78, 80, 175, 70],
    )
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.7, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    SimpleDocTemplate(stream).build([table])
    return stream.getvalue()


def test_pdf_celery_ingestion_and_filtered_table_cell_recall():
    tenant = f"rag-{uuid4().hex}"
    token = issue_token(Identity(tenant_id=tenant, subject="tester"), 10)
    other = issue_token(Identity(tenant_id=f"other-{uuid4().hex}", subject="tester"), 10)
    with httpx.Client(
        base_url=os.getenv("SF_TEST_API_URL", "http://api:8000"),
        timeout=90,
        headers={"Authorization": f"Bearer {token}"},
        trust_env=False,
    ) as client:
        create = client.post("/api/workspaces", json={"name": "PDF contract integration"})
        assert create.status_code == 201, create.text
        prefix = f"/api/workspaces/{create.json()['id']}"
        source = make_pdf()
        document = client.post(
            f"{prefix}/documents",
            data={"doc_version": "2026.1"},
            files={"file": ("orders.pdf", source, "application/pdf")},
        )
        assert document.status_code == 202, document.text
        doc_id = document.json()["id"]
        location = f"{prefix}/documents/{doc_id}/status"
        deadline = time.monotonic() + 260
        while time.monotonic() < deadline:
            state = client.get(location).json()["ingest_status"]
            if state in {"ready", "failed"}:
                break
            time.sleep(1)
        assert state == "ready", state
        again = client.post(
            f"{prefix}/documents",
            data={"doc_version": "2026.1"},
            files={"file": ("orders.pdf", source, "application/pdf")},
        )
        assert again.json()["id"] == doc_id
        assert client.get(prefix).json()["bm25_index_version"] == 1
        result = client.post(
            f"{prefix}/search",
            json={
                "query": "order_amount decimal currency CNY",
                "top_n": 24,
                "filters": {"doc_version": "2026.1", "api_name": "/v1/orders"},
            },
        )
        assert result.status_code == 200, result.text
        found = result.json()
        hits = [
            item
            for item in found["evidences"]
            if item["evidence_type"] == "table_cell" and "CNY" in item["raw_content"]
        ]
        assert hits and hits[0]["page_number"] == 1 and hits[0]["col_index"] == 3, hits
        assert any(
            item["subject_key"] == "order_amount" and item["expected_value"]["unit"] == "CNY"
            for item in found["constraints"]
        ), found["constraints"]
        assert not client.post(
            f"{prefix}/search",
            json={
                "query": "order_amount",
                "filters": {"doc_version": "wrong"},
            },
        ).json()["evidences"]
        assert client.get(location, headers={"Authorization": f"Bearer {other}"}).status_code == 404
