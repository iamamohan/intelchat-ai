import logging
import time
from typing import List
from fastapi import HTTPException
from app.models.response_models import PDFExtractionResponse, ChunkResponse, Chunk
from app.config import settings

logger = logging.getLogger("app.services.chunk_service")


def _split_text_recursive(
    text: str,
    chunk_size: int,
    chunk_overlap: int,
    separators: List[str] | None = None,
) -> List[str]:
    """Pure-Python recursive character text splitter compatible with LangChain's algorithm.

    Avoids native C/Rust extensions (e.g., uuid_utils) that may be blocked by Windows Application Control.
    """
    if separators is None:
        separators = ["\n\n", "\n", " ", ""]

    if len(text) <= chunk_size:
        return [text] if text else []

    separator = separators[-1]
    remaining_separators: List[str] = []
    for idx, sep in enumerate(separators):
        if sep == "" or sep in text:
            separator = sep
            remaining_separators = separators[idx + 1 :]
            break

    splits = list(text) if separator == "" else text.split(separator)

    final_chunks: List[str] = []
    good_splits: List[str] = []
    sep_len = len(separator)

    def _merge_splits(parts: List[str]) -> List[str]:
        docs: List[str] = []
        current: List[str] = []
        total = 0
        for part in parts:
            p_len = len(part)
            added = p_len + (sep_len if current else 0)
            if total + added > chunk_size and current:
                doc = separator.join(current).strip()
                if doc:
                    docs.append(doc)
                while total > chunk_overlap or (total + added > chunk_size and total > 0):
                    removed = current.pop(0)
                    total -= len(removed) + (sep_len if current else 0)
            current.append(part)
            total += p_len + (sep_len if len(current) > 1 else 0)
        if current:
            doc = separator.join(current).strip()
            if doc:
                docs.append(doc)
        return docs

    for s in splits:
        if len(s) < chunk_size:
            good_splits.append(s)
        else:
            if good_splits:
                final_chunks.extend(_merge_splits(good_splits))
                good_splits = []
            if not remaining_separators:
                final_chunks.append(s)
            else:
                final_chunks.extend(_split_text_recursive(s, chunk_size, chunk_overlap, remaining_separators))

    if good_splits:
        final_chunks.extend(_merge_splits(good_splits))

    return final_chunks


class ChunkService:
    """Service that converts extracted PDF pages into structured text chunks.

    Configuration (chunk size & overlap) is read from the application settings.
    """

    def __init__(self):
        self.chunk_size = getattr(settings, "CHUNK_SIZE", 500)
        self.chunk_overlap = getattr(settings, "CHUNK_OVERLAP", 100)
        logger.info(
            f"ChunkService initialized with size={self.chunk_size}, overlap={self.chunk_overlap}"
        )

    def create_chunks(self, extraction: PDFExtractionResponse) -> ChunkResponse:
        start_time = time.time()
        logger.info(
            f"Chunking started for document '{extraction.filename}' with {extraction.total_pages} pages"
        )

        if not extraction.pages:
            logger.error("Empty document: no pages to chunk")
            raise HTTPException(
                status_code=422,
                detail="Document contains no extractable pages."
            )

        chunks: List[Chunk] = []
        chunk_id_counter = 1
        for page in extraction.pages:
            page_text = page.text or ""
            if not page_text.strip():
                logger.warning(
                    f"Page {page.page_number} of '{extraction.filename}' is empty; skipping chunking."
                )
                continue
            page_chunks = _split_text_recursive(page_text, self.chunk_size, self.chunk_overlap)
            for txt in page_chunks:
                chunks.append(
                    Chunk(
                        chunk_id=chunk_id_counter,
                        document_id=extraction.document_id,
                        page_number=page.page_number,
                        document_name=extraction.filename,
                        text=txt,
                        character_count=len(txt),
                    )
                )
                chunk_id_counter += 1

        total_chunks = len(chunks)
        avg_chunk_size = (
            sum(c.character_count for c in chunks) / total_chunks if total_chunks > 0 else 0
        )
        processing_time = time.time() - start_time

        logger.info(
            f"Chunking completed: {total_chunks} chunks created (avg size {avg_chunk_size:.1f} chars) in {processing_time:.2f}s"
        )

        return ChunkResponse(
            success=True,
            filename=extraction.filename,
            document_id=extraction.document_id,
            total_pages=extraction.total_pages,
            total_chunks=total_chunks,
            chunks=chunks,
        )
