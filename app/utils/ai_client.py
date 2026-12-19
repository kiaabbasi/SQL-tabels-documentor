import json
from collections.abc import Iterator

import httpx

from app.core.config import settings
from app.core.logging_config import logger

LLM_SERVER_ID = 2
LLM_TIMEOUT_SECONDS = 180


def query_llm_stream(
    system_prompt: str,
    query: str,
    server_id: int = LLM_SERVER_ID,
) -> Iterator[str]:
    """POST one prompt to the streaming endpoint and yield text chunks."""
    if not settings.AI_X_API_KEY:
        raise ValueError("AI_X_API_KEY is not set in app/.env")

    logger.info(f"LLM stream query to server {server_id},char lenth = {len(system_prompt)+len(query)}")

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
def query_llm_unified(
    system_prompt: str,
    query: str,
    server_id: int = LLM_SERVER_ID,
) -> str:
    """Send a prompt to the unified LLM endpoint and return the complete response."""

    if not settings.AI_X_API_KEY:
        raise ValueError("AI_X_API_KEY is not set in app/.env")

    logger.info(
        "LLM unified query to server %s, char length = %s",
        server_id,
        len(system_prompt) + len(query),
    )

    try:
        response = httpx.post(
            "https://fumllm.um.ac.ir/llm/query_unified",
            json={
                "query": query,
                "system_prompt": system_prompt,
                "server_id": server_id,
            },
            headers={
                "X-API-Key": settings.AI_X_API_KEY,
            },
            timeout=LLM_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        raw = response.text.strip()

        # The endpoint wraps the model answer in an envelope:
        # {"response": "...", "model": "..."}. Return the inner text only.
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return raw

        if isinstance(payload, dict) and isinstance(payload.get("response"), str):
            return payload["response"].strip()

        return raw

    except httpx.HTTPStatusError:
        logger.exception("LLM unified HTTP error")
        raise

    except httpx.RequestError:
        logger.exception("LLM unified connection error")
        raise

    except Exception:
        logger.exception("LLM unified request failed")
        raise