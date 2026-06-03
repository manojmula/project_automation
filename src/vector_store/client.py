from __future__ import annotations

import uuid
from typing import Any

from loguru import logger
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

from src.config import get_settings

COLLECTION_BUG_KNOWLEDGE = "bug_knowledge"
COLLECTION_CODEBASE_INDEX = "codebase_index"
COLLECTION_TEST_RESULTS = "test_results"

EMBEDDING_DIM = 1024   # BGE-M3


class VectorStoreClient:
    """Async Qdrant wrapper for bug knowledge, codebase index, and test results."""

    def __init__(self) -> None:
        settings = get_settings()
        self._client = AsyncQdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key or None,
        )

    async def ensure_collections(self) -> None:
        """Create collections if they don't exist."""
        existing = {c.name for c in (await self._client.get_collections()).collections}

        for name in (COLLECTION_BUG_KNOWLEDGE, COLLECTION_CODEBASE_INDEX, COLLECTION_TEST_RESULTS):
            if name not in existing:
                await self._client.create_collection(
                    collection_name=name,
                    vectors_config=VectorParams(size=EMBEDDING_DIM, distance=Distance.COSINE),
                )
                logger.info(f"Created Qdrant collection '{name}'")

    async def upsert(
        self,
        collection: str,
        point_id: str,
        vector: list[float],
        payload: dict[str, Any],
    ) -> None:
        await self._client.upsert(
            collection_name=collection,
            points=[PointStruct(id=point_id, vector=vector, payload=payload)],
        )

    async def upsert_batch(
        self,
        collection: str,
        items: list[tuple[str, list[float], dict[str, Any]]],
    ) -> None:
        points = [
            PointStruct(id=point_id, vector=vector, payload=payload)
            for point_id, vector, payload in items
        ]
        await self._client.upsert(collection_name=collection, points=points)
        logger.debug(f"Upserted {len(points)} points into '{collection}'")

    async def search(
        self,
        collection: str,
        query_vector: list[float],
        top_k: int = 10,
        filter_payload: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        query_filter = None
        if filter_payload:
            conditions = [
                FieldCondition(key=k, match=MatchValue(value=v))
                for k, v in filter_payload.items()
            ]
            query_filter = Filter(must=conditions)

        results = await self._client.search(
            collection_name=collection,
            query_vector=query_vector,
            limit=top_k,
            query_filter=query_filter,
            with_payload=True,
        )
        return [
            {"id": str(r.id), "score": r.score, **r.payload}
            for r in results
        ]

    async def delete(self, collection: str, point_id: str) -> None:
        from qdrant_client.models import PointIdsList
        await self._client.delete(
            collection_name=collection,
            points_selector=PointIdsList(points=[point_id]),
        )

    async def delete_by_filter(self, collection: str, filter_payload: dict[str, Any]) -> None:
        from qdrant_client.models import FilterSelector
        conditions = [
            FieldCondition(key=k, match=MatchValue(value=v))
            for k, v in filter_payload.items()
        ]
        await self._client.delete(
            collection_name=collection,
            points_selector=FilterSelector(filter=Filter(must=conditions)),
        )

    async def count(self, collection: str) -> int:
        result = await self._client.count(collection_name=collection, exact=True)
        return result.count

    @staticmethod
    def new_id() -> str:
        return str(uuid.uuid4())
