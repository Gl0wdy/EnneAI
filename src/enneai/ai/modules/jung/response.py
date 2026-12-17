from dataclasses import dataclass

from enneai.ai.modules.chat import ChatClient


@dataclass(slots=True)
class WebContext:
    text: str


class Jung(ChatClient):
    def __init__(
        self,
        model: str | None = None,
    ):
        super().__init__(
            prompt="data/prompts/jung.txt",
            requery_prompt="data/prompts/jung_requery.txt",
            corr="data/prompts/correlations.txt",
            model=model
        )

    async def prepare_messages(
        self,
        query: str,
        web_text: str,
        history: list[dict],
        typology: str | None = "null",
        username: str = "",
        typologies: str = "",
        context_override: str | None = None,
    ) -> tuple[WebContext, list[dict]]:
        prompt = self.prompt.substitute(
            SUBJECT=web_text or "None",
            CONTEXT=context_override if context_override is not None else self.get_context(typology),
            CORR=self.corr,
            USERNAME=username or "Not specified",
            TYPOLOGIES=typologies or "Not specified",
        )

        return WebContext(text=(web_text or "None")), [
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
        web_text: str,
        history: list[dict],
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
        web_data, messages = await self.prepare_messages(
            query=query,
            web_text=web_text,
            history=history,
            typology=typology,
            username=username,
            typologies=typologies,
            context_override=context_override,
            **kwargs,
        )

        if stream:
            return web_data, await self.get_stream(
                messages=messages,
                api_key=api_key,
                model=model,
                reasoning_effort=reasoning_effort
            )

        return web_data, await self.get_discrete(
            messages=messages,
            api_key=api_key,
            model=model,
            reasoning_effort=reasoning_effort
        )