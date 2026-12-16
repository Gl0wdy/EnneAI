import io
import re
from pathlib import Path

import aiohttp
import pymupdf
from docx import Document
from trafilatura import extract as extract_html

from enneai.utils.logger import logger


SUPPORTED_DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".txt", ".md"}
MAX_DOCUMENT_BYTES = 20_000_000
MAX_GOOGLE_DOC_BYTES = 15_000_000
GOOGLE_DOCS_TIMEOUT = 30.0

GOOGLE_DOCS_URL_RE = re.compile(r"https?://docs\.google\.com/document/[^\s<>]+")
GOOGLE_DOCS_ID_RE = re.compile(r"/document/d/(?!e/)([A-Za-z0-9_-]+)")

HEADERS = {
    "User-Agent": "EnneAI/0.1, +https://github.com/Gl0wdy/EnneAI"
}


class QuestionnaireReadError(ValueError):
    pass


def normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    for encoding in ("utf-8-sig", "cp1251", "koi8-r"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _extract_pdf(data: bytes) -> str:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        logger.exception("Failed to open questionnaire PDF")
        raise QuestionnaireReadError("Не удалось открыть PDF-файл.") from exc
    try:
        parts = [page.get_text() for page in doc]
    finally:
        doc.close()
    return "\n\n".join(part for part in parts if part.strip())


def _extract_docx(data: bytes) -> str:
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        logger.exception("Failed to open questionnaire DOCX")
        raise QuestionnaireReadError("Не удалось открыть DOCX-файл.") from exc

    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n\n".join(parts)


def extract_questionnaire_text(filename: str, data: bytes) -> str:
    if len(data) > MAX_DOCUMENT_BYTES:
        raise QuestionnaireReadError("Файл слишком большой. Максимальный размер — 20 МБ.")

    suffix = Path(filename or "").suffix.lower()
    if suffix not in SUPPORTED_DOCUMENT_EXTENSIONS:
        raise QuestionnaireReadError(
            "Неподдерживаемый формат файла. Поддерживаются PDF, DOCX, TXT и MD."
        )

    if suffix == ".pdf":
        text = _extract_pdf(data)
    elif suffix == ".docx":
        text = _extract_docx(data)
    else:
        text = _decode_text(data)

    text = normalize_text(text)
    if not text:
        raise QuestionnaireReadError("В файле не найден текст опросника.")
    return text


def find_google_docs_url(text: str | None) -> str | None:
    if not text:
        return None
    match = GOOGLE_DOCS_URL_RE.search(text)
    if not match:
        return None
    return match.group(0).rstrip(".,;:!?)]}>\"'")


async def _fetch_google_docs_text(url: str) -> str:
    timeout = aiohttp.ClientTimeout(total=GOOGLE_DOCS_TIMEOUT)
    async with aiohttp.ClientSession(timeout=timeout, headers=HEADERS) as session:
        id_match = GOOGLE_DOCS_ID_RE.search(url)
        if id_match:
            doc_id = id_match.group(1)
            export_url = f"https://docs.google.com/document/d/{doc_id}/export?format=txt"
            async with session.get(export_url, allow_redirects=True) as response:
                if response.status != 200:
                    raise QuestionnaireReadError(
                        "Не удалось получить доступ к Google Docs. "
                        "Откройте доступ по ссылке или загрузите файл."
                    )
                body = await response.content.read(MAX_GOOGLE_DOC_BYTES + 1)
                if len(body) > MAX_GOOGLE_DOC_BYTES:
                    raise QuestionnaireReadError("Документ Google Docs слишком большой.")
                content_type = response.content_type or ""
                text = _decode_text(body)
                if "html" in content_type or text.lstrip().lower().startswith(("<!doctype html", "<html")):
                    raise QuestionnaireReadError(
                        "Не удалось получить доступ к Google Docs. "
                        "Откройте доступ по ссылке или загрузите файл."
                    )
                return text

        async with session.get(url, allow_redirects=True) as response:
            if response.status != 200:
                raise QuestionnaireReadError(
                    "Не удалось открыть документ Google Docs. "
                    "Проверьте ссылку и доступ к документу."
                )
            body = await response.content.read(MAX_GOOGLE_DOC_BYTES + 1)
            if len(body) > MAX_GOOGLE_DOC_BYTES:
                raise QuestionnaireReadError("Документ Google Docs слишком большой.")
            html = body.decode(response.charset or "utf-8", errors="replace")

    parsed = extract_html(html, favor_precision=True, deduplicate=True, include_tables=True)
    if not parsed:
        raise QuestionnaireReadError(
            "Не удалось извлечь текст из Google Docs. "
            "Откройте доступ по ссылке или загрузите файл."
        )
    return parsed


async def read_google_docs_questionnaire(text: str) -> str:
    url = find_google_docs_url(text)
    if not url:
        raise QuestionnaireReadError("В сообщении не найдена ссылка на Google Docs.")

    try:
        raw_text = await _fetch_google_docs_text(url)
    except aiohttp.ClientError as exc:
        logger.exception("Failed to fetch Google Docs questionnaire")
        raise QuestionnaireReadError("Не удалось открыть Google Docs. Проверьте ссылку.") from exc

    normalized = normalize_text(raw_text)
    if not normalized:
        raise QuestionnaireReadError("В документе Google Docs не найден текст опросника.")
    return normalized
