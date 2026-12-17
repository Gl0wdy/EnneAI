import asyncio
import time

import aiohttp


OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
MODELS_CACHE_TTL = 600

_cache_models: list[dict] = []
_cache_time = 0.0
_cache_lock = asyncio.Lock()


def _is_zero(value) -> bool:
    if value is None:
        return True
    try:
        return float(value) == 0.0
    except (TypeError, ValueError):
        return False


def _is_free_text_model(model: dict) -> bool:
    pricing = model.get("pricing") or {}
    if not _is_zero(pricing.get("prompt")) or not _is_zero(pricing.get("completion")):
        return False
    if pricing.get("request") not in (None, "", "0", 0) and not _is_zero(pricing.get("request")):
        return False
    architecture = model.get("architecture") or {}
    input_modalities = architecture.get("input_modalities") or []
    output_modalities = architecture.get("output_modalities") or []
    if "text" not in input_modalities or "text" not in output_modalities:
        return False
    endpoints = model.get("endpoints") or []
    if endpoints and "/api/v1/chat/completions" not in endpoints:
        return False
    return True


async def fetch_free_models(*, force: bool = False) -> list[dict]:
    global _cache_models, _cache_time
    if not force and _cache_models and time.monotonic() - _cache_time < MODELS_CACHE_TTL:
        return _cache_models

    async with _cache_lock:
        if not force and _cache_models and time.monotonic() - _cache_time < MODELS_CACHE_TTL:
            return _cache_models
        timeout = aiohttp.ClientTimeout(total=15, connect=8, sock_connect=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(OPENROUTER_MODELS_URL) as response:
                if response.status != 200:
                    raise RuntimeError(f"OpenRouter models API returned {response.status}")
                payload = await response.json()

        free_models = []
        for model in payload.get("data", []):
            if not isinstance(model, dict) or not model.get("id"):
                continue
            if _is_free_text_model(model):
                free_models.append(model)
        free_models.sort(key=lambda item: (item.get("name") or item["id"]).lower())
        _cache_models = free_models
        _cache_time = time.monotonic()
        return _cache_models


def format_context_length(value) -> str:
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "неизвестно"
