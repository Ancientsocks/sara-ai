"""Local text embeddings for document retrieval.

Uses the locally running fastembed model (BAAI/bge-small-en-v1.5, 384
dimensions, no API key and no provider cost). If the model cannot be loaded
(for example on an offline machine), a deterministic hashed embedding is used
instead so lexical search still works and nothing crashes.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
import threading
from typing import Iterable, List, Optional

from core.config import settings

logger = logging.getLogger("sara.embeddings")

HASH_MODEL_NAME = "local-hash-384"
HASH_DIMENSIONS = 384

_model = None
_model_name: Optional[str] = None
_model_failed = False
_lock = threading.Lock()

_TOKEN = re.compile(r"[a-z0-9][a-z0-9'-]*")


def model_name() -> str:
    """Name of the embedding model that is (or would be) used right now."""

    global _model_name
    if _model is not None and _model_name:
        return _model_name
    if _model_failed:
        return HASH_MODEL_NAME
    return settings.document_embedding_model


def _get_model():  # noqa: ANN202 - fastembed object
    global _model, _model_name, _model_failed
    if _model is not None:
        return _model
    if _model_failed:
        return None
    with _lock:
        if _model is not None:
            return _model
        if _model_failed:
            return None
        try:
            from fastembed import TextEmbedding

            _model = TextEmbedding(model_name=settings.document_embedding_model)
            _model_name = settings.document_embedding_model
            logger.info("Loaded local embedding model %s", _model_name)
            return _model
        except Exception as exc:  # noqa: BLE001 - fall back to hashed vectors
            logger.warning(
                "Local embedding model unavailable (%s); using hashed embeddings",
                exc.__class__.__name__,
            )
            _model_failed = True
            _model_name = HASH_MODEL_NAME
            return None


def _hashed_vector(text: str) -> List[float]:
    vector = [0.0] * HASH_DIMENSIONS
    lowered = (text or "").lower()
    tokens = _TOKEN.findall(lowered)
    features: List[str] = list(tokens)
    features += [f"{a}_{b}" for a, b in zip(tokens, tokens[1:])]
    for token in tokens:
        if len(token) >= 4:
            for index in range(len(token) - 3):
                features.append("#" + token[index : index + 4])
    for feature in features:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        bucket = value % HASH_DIMENSIONS
        sign = 1.0 if (value >> 8) & 1 else -1.0
        weight = 2.0 if feature.startswith("#") else 1.0
        vector[bucket] += sign * weight
    norm = math.sqrt(sum(item * item for item in vector)) or 1.0
    return [round(item / norm, 5) for item in vector]


def _embed_sync(texts: Iterable[str], *, query: bool) -> List[List[float]]:
    items = [str(text or "") for text in texts]
    if not items:
        return []
    model = _get_model()
    if model is not None:
        try:
            if query and hasattr(model, "query_embed"):
                raw = list(model.query_embed(items))
            elif hasattr(model, "passage_embed") and not query:
                raw = list(model.passage_embed(items))
            else:
                raw = list(model.embed(items))
            return [[round(float(value), 5) for value in vector] for vector in raw]
        except Exception as exc:  # noqa: BLE001 - keep the fallback alive
            logger.warning("Embedding call failed (%s); using hashed embeddings", exc.__class__.__name__)
    return [_hashed_vector(item) for item in items]


async def embed_texts(texts: Iterable[str], *, query: bool = False) -> List[List[float]]:
    """Embed texts without blocking the event loop."""

    items = list(texts)
    if not items:
        return []
    return await asyncio.to_thread(_embed_sync, items, query=query)


def cosine_similarity(left: Optional[List[float]], right: Optional[List[float]]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a, b in zip(left, right):
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm <= 0 or right_norm <= 0:
        return 0.0
    return dot / math.sqrt(left_norm * right_norm)
