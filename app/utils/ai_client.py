import json
from collections.abc import Iterator

import httpx

from app.core.config import settings
from app.core.logging_config import logger

LLM_SERVER_ID = 1
LLM_TIMEOUT_SECONDS = 60


def query_llm_stream(
    system_prompt: str,
    query: str,
    server_id: int = LLM_SERVER_ID,
) -> Iterator[str]:
    """POST one prompt to the streaming endpoint and yield text chunks."""
    if not settings.AI_X_API_KEY:
        raise ValueError("AI_X_API_KEY is not set in app/.env")

    logger.info(f"LLM stream query to server {server_id}")

    with httpx.stream(
        "POST",
        "https://fumllm.um.ac.ir/llm/query_stream",
        json={"query": query, "system_prompt": system_prompt, "server_id": server_id},
        headers={"X-API-Key": settings.AI_X_API_KEY},
        timeout=LLM_TIMEOUT_SECONDS,
    ) as response:
        response.raise_for_status()

        for line in response.iter_lines():
            line = line.removeprefix("data:").strip()
            if not line:
                continue
            if line == "[DONE]":
                return

            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                yield line
                continue

            if isinstance(data, dict):
                data = data.get("token") or data.get("text") or data.get("response")
            if isinstance(data, str) and data:
                yield data
