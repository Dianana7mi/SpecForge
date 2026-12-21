from functools import lru_cache
from typing import Any

import httpx

from app.config import settings


@lru_cache
def client() -> httpx.Client:
    return httpx.Client(base_url=settings().qdrant_url, timeout=30, trust_env=False)


def collection(level: str) -> str:
    return f"/collections/specforge_{level}_v1"


def upsert(level: str, points: list[dict[str, Any]]) -> None:
    if not points:
        return
    path = collection(level)
    if client().get(path).status_code == 404:
        response = client().put(
            path, json={"vectors": {"size": len(points[0]["vector"]), "distance": "Cosine"}}
        )
        if response.is_error and not client().get(path).is_success:
            response.raise_for_status()
        for name in ("tenant_id", "workspace_id", "doc_version", "domain", "module", "api_name", "severity"):
            client().put(
                f"{path}/index?wait=true", json={"field_name": name, "field_schema": "keyword"}
            ).raise_for_status()
    for start in range(0, len(points), 128):
        client().put(
            f"{path}/points?wait=true", json={"points": points[start : start + 128]}
        ).raise_for_status()


def dense_search(vector: list[float], filters: dict[str, str], limit: int) -> list[str]:
    response = client().post(
        f"{collection('evidence')}/points/query",
        json={
            "query": vector,
            "filter": {"must": [{"key": k, "match": {"value": v}} for k, v in filters.items()]},
            "limit": limit,
            "with_payload": False,
        },
    )
    if response.status_code == 404:
        return []
    response.raise_for_status()
    return [str(point["id"]) for point in response.json()["result"]["points"]]
