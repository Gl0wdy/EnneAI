import re
from types import SimpleNamespace

from enneai.ai.rag import storage


def _slug(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^\w\-]+", "-", text, flags=re.UNICODE)
    return re.sub(r"-{2,}", "-", text).strip("-") or "file"


def _split_text(text: str, chunk_size: int = 1200, overlap: int = 150) -> list[str]:
    chunks = []
    start = 0
    length = len(text)
    while start < length:
        end = min(start + chunk_size, length)
        if end < length:
            window_start = start + chunk_size // 2
            cut = text.rfind("\n", window_start, end)
            if cut == -1:
                cut = text.rfind(" ", window_start, end)
            if cut != -1:
                end = cut
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= length:
            break
        start = max(end - overlap, start + 1)
    return chunks


def personal_file_book_id(owner_id: int, typology_id: str, filename: str) -> str:
    return f"pt_{owner_id}_{typology_id}_{_slug(filename)}"


async def delete_personal_file(owner_id: int, typology_id: str, filename: str) -> None:
    await storage.delete_book(personal_file_book_id(owner_id, typology_id, filename))


async def ingest_personal_text(
    *,
    text: str,
    filename: str,
    owner_id: int,
    typology_id: str,
    typology_name: str,
    category: str,
) -> int:
    if not text.strip():
        return 0

    chunks = [
        SimpleNamespace(
            text=chunk,
            metadata={"headings": [typology_name], "node_type": "text"},
        )
        for chunk in _split_text(text)
    ]
    book_id = personal_file_book_id(owner_id, typology_id, filename)
    metadata = storage.BookMetadata(
        book_id=book_id,
        title=filename,
        author="Personal typology",
        category=category,
        about=f"Personal typology: {typology_name}",
    )
    return await storage.upsert_document_chunks(
        metadata=metadata,
        source_path=filename,
        raw_chunks=chunks,
        batch_size=32,
    )
