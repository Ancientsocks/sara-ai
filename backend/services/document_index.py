"""Document indexing and hybrid retrieval.

Uploads are processed once: pages are extracted (with OCR fallback for scanned
PDFs), split into chunks that keep page and section metadata, embedded locally
and stored in the ``document_chunks`` table. Chat turns retrieve only relevant
chunks with hybrid search (BM25 keyword score + local embedding cosine
similarity) and never send a whole document.

Every query filters on the file owner, so one user's chunks can never enter
another user's context.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from models import DocumentChunk, UploadedFile
from services import document_service, embeddings, file_service

logger = logging.getLogger("sara.documents.index")

MAX_INDEXED_CHARS = 200_000
MAX_CHUNKS = 400
EMBED_BATCH_SIZE = 16
_WORD = re.compile(r"[a-z0-9][a-z0-9'-]{1,}")
_STOPWORDS = {
    "the", "and", "for", "are", "but", "not", "you", "with", "this", "that",
    "from", "have", "has", "was", "were", "its", "can", "could", "would",
    "should", "what", "which", "who", "when", "where", "why", "how", "does",
    "did", "about", "into", "there", "their", "they", "them", "then", "than",
    "also", "will", "just", "your", "our", "please", "tell", "give", "show",
    "explain", "me", "my", "is", "it", "in", "on", "of", "to", "a", "an",
    "be", "as", "by", "or", "if", "at", "so", "we", "i",
}


def _terms(value: str) -> List[str]:
    tokens = _WORD.findall((value or "").lower())
    return [token for token in tokens if token not in _STOPWORDS]


async def index_document(session: AsyncSession, row: UploadedFile) -> Dict[str, Any]:
    """Extract, chunk, embed and store one uploaded document."""

    await session.execute(delete(DocumentChunk).where(DocumentChunk.file_id == row.id))
    path = file_service.resolve_stored_path(row.stored_name)
    if path is None:
        row.extracted_text = None
        row.extraction_message = "The stored file could not be read."
        row.extraction_method = "none"
        row.page_count = None
        await session.flush()
        return {"ok": False, "message": row.extraction_message, "page_count": 0, "chunk_count": 0}

    try:
        data = await asyncio.to_thread(path.read_bytes)
    except OSError:
        row.extracted_text = None
        row.extraction_message = "The stored file could not be read."
        row.extraction_method = "none"
        row.page_count = None
        await session.flush()
        return {"ok": False, "message": row.extraction_message, "page_count": 0, "chunk_count": 0}

    extracted = await asyncio.to_thread(
        document_service.extract_document_bytes, data, row.filename, row.content_type
    )
    row.page_count = extracted.page_count
    row.extraction_method = extracted.method

    if not extracted.pages or extracted.error:
        message = extracted.error or "No text could be extracted from this file."
        row.extracted_text = None
        row.extraction_message = message[:255]
        await session.flush()
        logger.info(
            "Document extraction failed id=%s name=%s method=%s reason=%s",
            row.id,
            row.filename,
            extracted.method,
            message,
        )
        return {"ok": False, "message": message, "page_count": extracted.page_count, "chunk_count": 0}

    row.extracted_text = extracted.text[:MAX_INDEXED_CHARS]
    row.extraction_message = (extracted.warning or "")[:255] or None

    chunks = (await asyncio.to_thread(document_service.chunk_pages, extracted.pages))[:MAX_CHUNKS]
    if not chunks:
        row.extracted_text = None
        row.extraction_message = "No readable text could be extracted from this file."
        await session.flush()
        return {"ok": False, "message": row.extraction_message, "page_count": extracted.page_count, "chunk_count": 0}

    vectors: List[List[float]] = []
    for start in range(0, len(chunks), EMBED_BATCH_SIZE):
        batch = chunks[start : start + EMBED_BATCH_SIZE]
        vectors.extend(
            await embeddings.embed_texts([chunk["content"] for chunk in batch])
        )
    model_name = embeddings.model_name()
    for chunk, vector in zip(chunks, vectors):
        session.add(
            DocumentChunk(
                file_id=row.id,
                owner_id=row.owner_id,
                chunk_index=chunk["chunk_index"],
                page_number=chunk["page_number"],
                section=chunk["section"],
                content=chunk["content"],
                embedding=vector,
                embedding_model=model_name,
            )
        )
    await session.flush()
    logger.info(
        "Indexed document id=%s name=%s pages=%d chunks=%d method=%s embedding=%s",
        row.id,
        row.filename,
        extracted.page_count,
        len(chunks),
        extracted.method,
        model_name,
    )
    return {
        "ok": True,
        "message": extracted.warning,
        "page_count": extracted.page_count,
        "chunk_count": len(chunks),
        "method": extracted.method,
    }


async def _chunk_count(session: AsyncSession, file_id) -> int:
    count = await session.scalar(
        select(func.count()).select_from(DocumentChunk).where(DocumentChunk.file_id == file_id)
    )
    return int(count or 0)


async def ensure_indexed(session: AsyncSession, row: UploadedFile) -> Dict[str, Any]:
    """Make sure a document has chunks; old uploads are processed on demand."""

    if await _chunk_count(session, row.id) > 0:
        return {"ok": True, "page_count": row.page_count, "chunk_count": None}
    return await index_document(session, row)


def _bm25_scores(contents: Sequence[str], query_terms: Sequence[str]) -> List[float]:
    if not query_terms or not contents:
        return [0.0] * len(contents)
    tokenized = [_terms(content) for content in contents]
    lengths = [len(tokens) or 1 for tokens in tokenized]
    average = sum(lengths) / len(lengths)
    total = len(contents)
    query_set = list(dict.fromkeys(query_terms))
    document_frequency = {
        term: sum(1 for tokens in tokenized if term in tokens) for term in query_set
    }
    k1, b = 1.5, 0.75
    scores: List[float] = []
    for tokens, length in zip(tokenized, lengths):
        counts: Dict[str, int] = {}
        for token in tokens:
            counts[token] = counts.get(token, 0) + 1
        score = 0.0
        for term in query_set:
            tf = counts.get(term, 0)
            if not tf:
                continue
            df = document_frequency.get(term, 0)
            idf = math.log(1 + (total - df + 0.5) / (df + 0.5))
            score += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * length / average))
        scores.append(score)
    return scores


async def retrieve_context(
    session: AsyncSession,
    rows: Sequence[UploadedFile],
    query: str,
    *,
    max_chars: Optional[int] = None,
    max_chunks: int = 8,
    page_number: Optional[int] = None,
) -> Dict[str, Any]:
    """Return the most relevant document passages for one owner-scoped query."""

    budget = max(1000, int(max_chars or settings.document_max_context_chars))
    if not rows:
        return {
            "context": "",
            "files": 0,
            "chunks": 0,
            "total_chunks": 0,
            "chars": 0,
            "errors": [],
            "sources": [],
        }

    errors: List[str] = []
    for row in rows:
        result = await ensure_indexed(session, row)
        if not result.get("ok"):
            errors.append(f"{row.filename}: {result.get('message') or 'extraction failed'}")

    file_ids = [row.id for row in rows]
    owner_ids = {row.owner_id for row in rows}
    result = await session.execute(
        select(DocumentChunk)
        .where(
            DocumentChunk.file_id.in_(file_ids),
            DocumentChunk.owner_id.in_(owner_ids),
        )
        .order_by(DocumentChunk.file_id, DocumentChunk.chunk_index)
    )
    chunks = list(result.scalars().all())
    if not chunks:
        return {
            "context": "",
            "files": len(rows),
            "chunks": 0,
            "total_chunks": 0,
            "chars": 0,
            "errors": errors,
            "sources": [],
        }

    names = {row.id: row.filename for row in rows}
    contents = [chunk.content for chunk in chunks]
    query_terms = _terms(query)
    lexical = await asyncio.to_thread(_bm25_scores, contents, query_terms)
    max_lexical = max(lexical) or 1.0

    semantic = [0.0] * len(chunks)
    current_model = embeddings.model_name()
    if any((chunk.embedding_model or "") == current_model for chunk in chunks) and query.strip():
        query_vector = (await embeddings.embed_texts([query], query=True))[0]
        for index, chunk in enumerate(chunks):
            if (chunk.embedding_model or "") != current_model:
                continue
            semantic[index] = max(0.0, embeddings.cosine_similarity(query_vector, chunk.embedding or []))
    max_semantic = max(semantic) or 0.0

    lowered_query = (query or "").strip().lower()
    query_phrase = lowered_query if len(lowered_query) >= 4 else ""
    overview = any(hint in lowered_query for hint in document_service.OVERVIEW_HINTS)
    # "Chapter 2" or "page 12" asks for one place in the document, not a
    # whole-document overview, so do not load every file's opening pages.
    if overview and re.search(r"\b(?:chapter|section|part|page)\s+\d+", lowered_query):
        overview = False
    if overview:
        budget = max(budget, 16_000)

    scored: List[Tuple[float, int]] = []
    for index, chunk in enumerate(chunks):
        lexical_score = lexical[index] / max_lexical if max_lexical > 0 else 0.0
        semantic_score = semantic[index] / max_semantic if max_semantic > 0 else 0.0
        if any(semantic):
            score = 0.55 * semantic_score + 0.45 * lexical_score
        else:
            score = lexical_score
        content_lower = chunk.content.lower()
        if query_phrase and query_phrase in content_lower:
            score += 0.15
        if chunk.section and any(term in chunk.section.lower() for term in query_terms):
            score += 0.05
        filename_lower = names.get(chunk.file_id, "").lower()
        if filename_lower and any(term in filename_lower for term in query_terms):
            # The user named this file (for example "my notebook"), so its
            # passages rank ahead of other attached files.
            score += 1.0
        if page_number is not None and chunk.page_number == page_number:
            score += 5.0
        if overview and chunk.chunk_index < 3:
            score += 1.0 - chunk.chunk_index * 0.1
        scored.append((score, index))
    scored.sort(key=lambda item: item[0], reverse=True)

    order: List[int] = [index for _score, index in scored]
    if overview:
        # Overview questions need the opening pages (title and table of
        # contents) first, then the best matching passages. When the user names
        # a file ("topics in my notebook"), load that file's opening pages first.
        matched_rows = [
            row
            for row in rows
            if any(term in row.filename.lower() for term in query_terms)
        ]
        overview_rows = matched_rows or list(rows)
        opening: List[int] = []
        for row in overview_rows:
            opening.extend(
                index
                for index, chunk in enumerate(chunks)
                if chunk.file_id == row.id and chunk.chunk_index < 14
            )
        if matched_rows:
            # Keep the named file's passages first; other files follow only
            # when they score well.
            order = [index for index in order if chunks[index].file_id in {row.id for row in matched_rows}]
        opening.extend(order)
        order = list(dict.fromkeys(opening))

    selected: List[DocumentChunk] = []
    per_file: Dict[Any, int] = {}
    used = 0
    for index in order:
        chunk = chunks[index]
        if per_file.get(chunk.file_id, 0) >= 5 and len(rows) > 1:
            continue
        header = f"[File: {names.get(chunk.file_id, 'document')} | Page: {chunk.page_number or '?'}"
        if chunk.section:
            header += f" | Section: {chunk.section}"
        header += "]"
        block = f"{header}\n{chunk.content}"
        if selected and used + len(block) > budget:
            continue
        selected.append(chunk)
        used += len(block)
        per_file[chunk.file_id] = per_file.get(chunk.file_id, 0) + 1
        if len(selected) >= (max_chunks + 4 if overview else max_chunks) or used >= budget:
            break

    blocks: List[str] = []
    for chunk in selected:
        header = f"[File: {names.get(chunk.file_id, 'document')} | Page: {chunk.page_number or '?'}"
        if chunk.section:
            header += f" | Section: {chunk.section}"
        header += "]"
        blocks.append(f"{header}\n{chunk.content}")
    context = "\n\n".join(blocks)
    sources = [
        {
            "file_id": str(chunk.file_id),
            "filename": names.get(chunk.file_id, "document"),
            "page": chunk.page_number,
            "section": chunk.section,
        }
        for chunk in selected
    ]
    logger.info(
        "Retrieved %d/%d chunks for %d file(s), %d chars%s",
        len(selected),
        len(chunks),
        len(rows),
        len(context),
        " (overview)" if overview else "",
    )
    return {
        "context": context,
        "files": len(rows),
        "chunks": len(selected),
        "total_chunks": len(chunks),
        "chars": len(context),
        "errors": errors,
        "sources": sources,
    }
