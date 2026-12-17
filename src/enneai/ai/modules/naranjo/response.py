from enneai.ai.modules.chat import ChatClient
from enneai.ai.rag import retrieve, RagContext

import json


class Naranjo(ChatClient):
    def __init__(
        self,
        model: str | None = None
    ):
        super().__init__(
            prompt="data/prompts/naranjo.txt",
            requery_prompt="data/prompts/naranjo_requery.txt",
            model=model
        )

    def _chunks_for_prompt(self, chunks: list[dict]) -> str:
        lean = [
            {
                "book": c["book_title"],
                "author": c["book_author"],
                "category": c["category"],
                "section": " > ".join(c["headings"]) if c["headings"] else None,
                "text": c["text"],
            }
            for c in chunks
        ]
        return json.dumps(lean, ensure_ascii=False, indent=2)

    async def prepare_messages(
        self,
        query: str,
        history: list[dict],
        rag_query: str | None = None,
        typology: str | None = "null",
        username: str = "",
        typologies: str = "",
        context_override: str | None = None,
        rag_category: str | None = None,
        rag_enabled: bool = True,
        **rag_kwargs,
    ) -> tuple[RagContext, list[dict]]:
        if rag_query != 'None' and rag_enabled:
            category = rag_category if rag_category is not None else typology
            rag_data: RagContext = await retrieve(
                rag_query or query,
                category=category,
                rerank_top_n=25,
                **rag_kwargs,
            )
        else:
            rag_data = RagContext(text="", sources=[], chunks=[])

        prompt = self._build_prompt(
            rag_context=self._chunks_for_prompt(rag_data.chunks),
            context=context_override if context_override is not None else self.get_context(typology),
            username=username,
            typologies=typologies,
        )
        return rag_data, [
            {
                "role": "system",
                "content": prompt,
            }
        ] + history + [
            {
                "role": "user",
                "content": query,
            }
        ]
    
    async def response(
        self,
        query: str,
        history: list[dict],
        rag_query: str,
        typology: str | None = "null",
        username: str = "",
        typologies: str = "",
        context_override: str | None = None,
        rag_category: str | None = None,
        rag_enabled: bool = True,
        stream: bool = False,
        api_key: str | None = None, # - наранхо откуда ключи? - вертолет дает
        model: str | None = None,
        reasoning_effort: str = "medium",
        **kwargs,
    ):
        rag_data, messages = await self.prepare_messages(
            query=query,
            rag_query=rag_query,
            history=history,
            typology=typology,
            username=username,
            typologies=typologies,
            context_override=context_override,
            rag_category=rag_category,
            rag_enabled=rag_enabled,
            **kwargs,
        )

        if stream:
            return rag_data, await self.get_stream(
                messages=messages,
                api_key=api_key,
                model=model,
                reasoning_effort=reasoning_effort
            )

        return rag_data, await self.get_discrete(
            messages=messages,
            api_key=api_key,
            model=model,
            reasoning_effort=reasoning_effort
        )
