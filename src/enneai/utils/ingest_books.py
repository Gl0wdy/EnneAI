import argparse
import asyncio
import json
import logging
import multiprocessing
import os
import re
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from qdrant_client import models as qm

from enneai.ai.rag import storage
from enneai.ai.rag.ingest import ingest_one
from enneai.ai.rag.storage import BookMetadata

from enneai.utils.logger import logger

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SUPPORTED_EXTENSIONS = {".pdf", ".docx"}

_worker_loop: asyncio.AbstractEventLoop | None = None


def _slug(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^\w\-]+", "-", text, flags=re.UNICODE)
    return re.sub(r"-{2,}", "-", text).strip("-")


def load_metadata(path: Path) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: metadata.json should contain a JSON object")
    return data


def discover_books_dirs(data_dir: Path) -> list[Path]:
    if not data_dir.exists():
        raise FileNotFoundError(data_dir)
    return [
        typology_dir / "books"
        for typology_dir in sorted(data_dir.iterdir())
        if typology_dir.is_dir() and (typology_dir / "books").is_dir()
    ]


def metadata_from_dict(data: dict[str, Any]) -> BookMetadata:
    return BookMetadata(
        book_id=data.get("book_id"),
        title=data.get("title"),
        author=data.get("author"),
        language=data.get("language"),
        category=data.get("category"),
        about=data.get("about"),
    )


def _collect_dir_jobs(books_dir: Path) -> list[dict[str, Any]]:
    metadata_path = books_dir / "metadata.json"
    if not metadata_path.exists():
        logger.warning("Skipping %s: metadata.json not found", books_dir)
        return []

    metadata = load_metadata(metadata_path)
    jobs = []
    for filename, book_data in metadata.items():
        if not isinstance(book_data, dict):
            logger.warning("Skipping %s: metadata should be a JSON object", filename)
            continue

        book_path = books_dir / filename
        if not book_path.exists():
            logger.warning("File from metadata.json not found: %s", book_path)
            continue

        if book_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            logger.warning("Unsupported format: %s", book_path)
            continue

        book_data = dict(book_data)
        if not book_data.get("book_id"):
            book_data["book_id"] = _slug(book_path.stem)
        jobs.append(
            {
                "typology": books_dir.parent.name,
                "filename": filename,
                "path": str(book_path),
                "book_data": book_data,
            }
        )
    return jobs


async def _filter_existing(jobs: list[dict[str, Any]], replace: bool) -> list[dict[str, Any]]:
    if replace:
        return jobs

    remaining = []
    for job in jobs:
        metadata = metadata_from_dict(job["book_data"])
        if metadata.book_id and await storage.book_exists(metadata.book_id):
            logger.info(
                "Skipping %s / %s: already indexed (use --replace to reindex)",
                job["typology"],
                job["filename"],
            )
            continue
        remaining.append(job)
    return remaining


async def _ingest_job(job: dict[str, Any], *, chunk_size: int, overlap: int, replace: bool) -> int:
    logger.info("-> %s / %s", job["typology"], job["filename"])
    try:
        count = await ingest_one(
            Path(job["path"]),
            metadata=metadata_from_dict(job["book_data"]),
            chunk_size=chunk_size,
            overlap=overlap,
            replace=replace,
        )
    except Exception:
        logger.exception("Failed to ingest %s, skipping", job["path"])
        return 0
    logger.info("Indexed %d chunks for %r (book_id=%s)", count, job["book_data"].get("title"), job["book_data"].get("book_id"))
    return count


def _worker_init(threads: int) -> None:
    global _worker_loop
    import torch

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    for noisy_logger in ("httpx", "httpcore", "huggingface_hub"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)
    torch.set_num_threads(max(1, threads))
    _worker_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(_worker_loop)


def _ingest_job_worker(
    path: str,
    book_data: dict[str, Any],
    chunk_size: int,
    overlap: int,
    replace: bool,
) -> int:
    return _worker_loop.run_until_complete(
        ingest_one(
            Path(path),
            metadata=metadata_from_dict(book_data),
            chunk_size=chunk_size,
            overlap=overlap,
            replace=replace,
        )
    )


def resolve_workers(workers: int | None = None) -> int:
    if workers is None:
        env_workers = os.getenv("RAG_INGEST_WORKERS")
        if env_workers:
            workers = int(env_workers)
    if workers is None:
        cpu_count = os.cpu_count() or 2
        workers = max(1, min(4, cpu_count // 8))
    return max(1, workers)


async def ingest_books_dir(books_dir: Path, *, chunk_size: int, overlap: int, replace: bool) -> int:
    jobs = await _filter_existing(_collect_dir_jobs(books_dir), replace)
    total = 0
    for job in jobs:
        total += await _ingest_job(job, chunk_size=chunk_size, overlap=overlap, replace=replace)
    return total


async def ingest_all(
    *,
    data_dir: Path,
    chunk_size: int,
    overlap: int,
    replace: bool,
    workers: int | None = None,
) -> None:
    books_dirs = discover_books_dirs(data_dir)
    if not books_dirs:
        logger.warning("Skipping %s: no books directories found", data_dir)
        return

    logger.info("Found typologies: %d", len(books_dirs))

    jobs = []
    for books_dir in books_dirs:
        jobs.extend(_collect_dir_jobs(books_dir))
    jobs = await _filter_existing(jobs, replace)

    if not jobs:
        logger.info("All books are already indexed. Use --replace to reindex.")
        return

    await storage.ensure_collection()
    client = await storage.get_client()
    await client.update_collection(
        collection_name=storage.COLLECTION_NAME,
        optimizers_config=qm.OptimizersConfigDiff(indexing_threshold=0),
    )
    worker_count = resolve_workers(workers)
    logger.info("Found %d books to ingest (workers=%d)", len(jobs), min(worker_count, len(jobs)))

    grand_total = 0
    try:
        if worker_count <= 1 or len(jobs) == 1:
            for job in jobs:
                grand_total += await _ingest_job(job, chunk_size=chunk_size, overlap=overlap, replace=replace)
        else:
            threads = max(1, (os.cpu_count() or 1) // worker_count)
            with ProcessPoolExecutor(
                max_workers=min(worker_count, len(jobs)),
                initializer=_worker_init,
                initargs=(threads,),
                mp_context=multiprocessing.get_context("spawn"),
            ) as executor:
                futures = {
                    executor.submit(
                        _ingest_job_worker,
                        job["path"],
                        job["book_data"],
                        chunk_size,
                        overlap,
                        replace,
                    ): job
                    for job in jobs
                }
                for future in as_completed(futures):
                    job = futures[future]
                    try:
                        count = future.result()
                    except Exception:
                        logger.exception("Failed to ingest %s, skipping", job["path"])
                        continue
                    grand_total += count
                    logger.info(
                        "Indexed %d chunks for %s / %s",
                        count,
                        job["typology"],
                        job["filename"],
                    )
    finally:
        await client.update_collection(
            collection_name=storage.COLLECTION_NAME,
            optimizers_config=qm.OptimizersConfigDiff(indexing_threshold=20000),
        )

    logger.info("========== DONE: %d chunks ==========", grand_total)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, default="data")
    parser.add_argument("--chunk-size", type=int, default=800)
    parser.add_argument("--overlap", type=int, default=100)
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    args = parser.parse_args()

    logging.basicConfig(level=getattr(logging, args.log_level), format="%(asctime)s | %(levelname)s | %(message)s")

    asyncio.run(ingest_all(
        data_dir=args.data_dir,
        chunk_size=args.chunk_size,
        overlap=args.overlap,
        replace=args.replace,
        workers=args.workers,
    ))


if __name__ == "__main__":
    main()
