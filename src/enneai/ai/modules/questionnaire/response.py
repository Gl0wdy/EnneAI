import asyncio
import json
import re

from enneai.ai.llm.keys_rotation import KeyRotator
from enneai.ai.modules.chat import ChatClient
from enneai.ai.rag import RagContext
from enneai.ai.rag.query import retrieve_many
from enneai.utils.logger import logger


DIRECT_QUESTIONNAIRE_LIMIT = 45_000
MAX_QUESTIONNAIRE_CHARS = 150_000
CHUNK_SIZE = 12_000
CHUNK_OVERLAP = 500
MAX_CHUNKS = 14
EXTRACT_CONCURRENCY = 3
MAX_RAG_QUERIES = 4
RAG_RERANK_TOP_N = 8
RAG_CONTEXT_MAX_CHARS = 20_000


def _parse_json(raw: str):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Модель вернула пустой ответ.")
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?", "", raw).strip()
    raw = re.sub(r"```$", "", raw).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end > start:
            return json.loads(raw[start : end + 1])
        raise


def _result_content(result: dict) -> str:
    if "error" in result:
        logger.error("LLM error response: %s", result)
        raise Exception(result["error"])
    choices = result.get("choices") or []
    if not choices:
        logger.error("LLM response without choices: %s", result)
        raise Exception("Модель не вернула ответ.")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part)
            for part in content
        )
    if not isinstance(content, str) or not content.strip():
        finish_reason = choices[0].get("finish_reason")
        logger.error(
            "LLM response has empty content (finish_reason=%r, model=%r)",
            finish_reason,
            result.get("model"),
        )
        raise Exception("Модель вернула пустой ответ. Попробуйте ещё раз.")
    return content


class QuestionnaireExtractor(ChatClient):
    def __init__(self, model: str | None = None):
        super().__init__(
            prompt="data/prompts/questionnaire_extract.txt",
            model=model,
        )

    async def extract(self, chunk: str, *, api_key: str | None = None) -> str:
        prompt = self.prompt.substitute(FRAGMENT=chunk)
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": "Return the structured notes for this fragment."},
        ]
        result = await self.get_discrete(
            messages,
            api_key=api_key,
            reasoning=False,
            max_tokens=1500,
        )
        return _result_content(result).strip()


class QuestionnaireHypothesis(ChatClient):
    def __init__(self, model: str | None = None):
        super().__init__(
            prompt="data/prompts/questionnaire_hypothesis.txt",
            model=model,
        )

    async def propose(
        self,
        questionnaire: str,
        typology: str | None,
        username: str = "",
        typologies: str = "",
        context_override: str | None = None,
        *,
        api_key: str | None = None,
    ) -> tuple[list[dict], list[str]]:
        prompt = self.prompt.substitute(
            CONTEXT=context_override if context_override is not None else self.get_context(typology),
            USERNAME=username or "Not specified",
            TYPOLOGIES=typologies or "Not specified",
            QUESTIONNAIRE=questionnaire,
        )
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": "Return the JSON with candidate types and retrieval queries."},
        ]
        result = await self.get_discrete(
            messages,
            api_key=api_key,
            reasoning=False,
            max_tokens=2000,
        )
        data = _parse_json(_result_content(result))

        candidates = [
            item
            for item in data.get("candidates", [])
            if isinstance(item, dict) and str(item.get("type") or "").strip()
        ]
        if not candidates:
            raise ValueError("Не удалось определить предполагаемые типы по опроснику.")

        queries = []
        for candidate in candidates[:3]:
            query = " ".join(str(candidate.get("rag_query") or "").split())
            if not query:
                type_name = str(candidate.get("type") or "").strip()
                evidence = " ".join(
                    str(point)
                    for point in (candidate.get("evidence") or [])
                    if isinstance(point, str)
                )
                query = " ".join(f"{type_name} {evidence[:300]}".split())
            if query:
                queries.append(query)

        comparison_query = " ".join(str(data.get("comparison_query") or "").split())
        if comparison_query:
            queries.append(comparison_query)

        unique_queries = []
        seen = set()
        for query in queries:
            key = query.lower()
            if key in seen:
                continue
            seen.add(key)
            unique_queries.append(query)
            if len(unique_queries) >= MAX_RAG_QUERIES:
                break

        if not unique_queries:
            raise ValueError("Не удалось сформировать поисковые запросы для RAG.")

        return candidates, unique_queries


class Questionnaire(ChatClient):
    def __init__(self, model: str | None = None):
        super().__init__(
            prompt="data/prompts/questionnaire.txt",
            model=model,
        )

    def prepare_messages(
        self,
        questionnaire: str,
        rag_data: RagContext,
        typology: str | None = "null",
        username: str = "",
        typologies: str = "",
        context_override: str | None = None,
    ) -> list[dict]:
        prompt = self._build_prompt(
            rag_context=rag_data.text or "No retrieved sources.",
            context=context_override if context_override is not None else self.get_context(typology),
            username=username,
            typologies=typologies,
            questionnaire=questionnaire,
        )
        return [
            {"role": "system", "content": prompt},
            {"role": "user", "content": "Analyze the questionnaire and produce the typing report."},
        ]

    async def response(
        self,
        questionnaire: str,
        rag_data: RagContext,
        typology: str | None = "null",
        username: str = "",
        typologies: str = "",
        context_override: str | None = None,
        stream: bool = False,
        api_key: str | None = None,
        model: str | None = None,
        reasoning_effort: str = "medium",
        **kwargs,
    ):
        messages = self.prepare_messages(
            questionnaire=questionnaire,
            rag_data=rag_data,
            typology=typology,
            username=username,
            typologies=typologies,
            context_override=context_override,
        )
        if stream:
            return await self.get_stream(
                messages=messages,
                api_key=api_key,
                model=model,
                reasoning_effort=reasoning_effort,
            )
        return await self.get_discrete(
            messages=messages,
            api_key=api_key,
            model=model,
            reasoning_effort=reasoning_effort,
        )


extractor = QuestionnaireExtractor()
hypothesis = QuestionnaireHypothesis()
questionnaire = Questionnaire()


def _split_text(text: str, size: int, overlap: int) -> list[str]:
    chunks = []
    start = 0
    length = len(text)
    while start < length:
        end = min(start + size, length)
        if end < length:
            window_start = start + max(size // 2, 1)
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


async def condense_questionnaire(
    text: str,
    keychain: KeyRotator,
    preferred_key: str | None = None,
) -> str:
    if len(text) > MAX_QUESTIONNAIRE_CHARS:
        logger.warning("Questionnaire text truncated from %d chars", len(text))
        text = text[:MAX_QUESTIONNAIRE_CHARS].rsplit(None, 1)[0]
        text += "\n\n[The questionnaire was truncated because it exceeded the processing limit.]"

    if len(text) <= DIRECT_QUESTIONNAIRE_LIMIT:
        return text

    chunks = _split_text(text, CHUNK_SIZE, CHUNK_OVERLAP)
    if len(chunks) > MAX_CHUNKS:
        chunks = chunks[:MAX_CHUNKS]
        logger.warning("Questionnaire chunk count limited to %d", MAX_CHUNKS)

    semaphore = asyncio.Semaphore(EXTRACT_CONCURRENCY)

    async def extract_chunk(index: int, chunk: str) -> str:
        async with semaphore:
            notes = await keychain.rotate(
                extractor.extract,
                chunk,
                preferred_key=preferred_key,
            )
            return f"### Fragment {index}/{len(chunks)}\n{notes}"

    notes = await asyncio.gather(
        *(extract_chunk(index, chunk) for index, chunk in enumerate(chunks, start=1))
    )
    return "\n\n".join(notes)


async def hypothesize_questionnaire(
    content: str,
    *,
    keychain: KeyRotator,
    typology: str | None,
    username: str = "",
    typologies: str = "",
    preferred_key: str | None = None,
    context_override: str | None = None,
) -> tuple[list[dict], list[str]]:
    return await keychain.rotate(
        hypothesis.propose,
        content,
        typology=typology,
        username=username,
        typologies=typologies,
        context_override=context_override,
        preferred_key=preferred_key,
    )


async def retrieve_questionnaire_context(
    queries: list[str],
    typology: str | None,
    *,
    rag_category: str | None = None,
    deep: bool = False,
) -> RagContext:
    if rag_category is not None:
        category = rag_category
    else:
        category = None if not typology or typology == "auto" else typology
    return await retrieve_many(
        queries,
        category=category,
        rerank_top_n=12 if deep else RAG_RERANK_TOP_N,
        max_context_chars=30000 if deep else RAG_CONTEXT_MAX_CHARS,
    )
