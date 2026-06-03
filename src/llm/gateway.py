from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import ollama
from loguru import logger
from pydantic import BaseModel

from src.config import get_settings


class Message(BaseModel):
    role: str   # "system" | "user" | "assistant"
    content: str


class LLMResponse(BaseModel):
    content: str
    model_used: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLMGateway:
    """
    Unified interface to local Ollama models.

    Usage:
        gateway = LLMGateway()
        response = await gateway.chat([Message(role="user", content="...")])
        structured = await gateway.chat_json([...], schema=MyModel)
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client = ollama.AsyncClient(host=self._settings.ollama_base_url)
        self._primary = self._settings.primary_model
        self._fallbacks = self._settings.fallback_model_list
        self._timeout = self._settings.ollama_timeout

    # ── Core chat ─────────────────────────────────────────────────────────────

    async def chat(
        self,
        messages: list[Message],
        *,
        model: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        models_to_try = [model] if model else [self._primary, *self._fallbacks]

        last_error: Exception | None = None
        for model_name in models_to_try:
            try:
                logger.debug(f"LLM request → {model_name} ({len(messages)} messages)")
                response = await asyncio.wait_for(
                    self._client.chat(
                        model=model_name,
                        messages=[{"role": m.role, "content": m.content} for m in messages],
                        options={"temperature": temperature, "num_predict": max_tokens},
                    ),
                    timeout=self._timeout,
                )
                content = response["message"]["content"]
                logger.debug(f"LLM response received ({len(content)} chars) from {model_name}")
                return LLMResponse(
                    content=content,
                    model_used=model_name,
                    prompt_tokens=response.get("prompt_eval_count", 0),
                    completion_tokens=response.get("eval_count", 0),
                )
            except asyncio.TimeoutError:
                logger.warning(f"Timeout from {model_name} after {self._timeout}s")
                last_error = asyncio.TimeoutError(f"Timeout from {model_name}")
            except Exception as e:
                logger.warning(f"Error from {model_name}: {e}")
                last_error = e

        raise RuntimeError(
            f"All models failed. Last error: {last_error}. "
            f"Tried: {models_to_try}"
        )

    # ── Structured JSON output ────────────────────────────────────────────────

    async def chat_json(
        self,
        messages: list[Message],
        schema: type[BaseModel],
        *,
        model: str | None = None,
        max_retries: int = 3,
    ) -> Any:
        """
        Chat and parse the response as a Pydantic model.
        Automatically appends a JSON instruction and retries on parse failure.
        """
        json_instruction = Message(
            role="system",
            content=(
                f"You MUST respond with a single valid JSON object that matches this schema:\n"
                f"{json.dumps(schema.model_json_schema(), indent=2)}\n"
                "Do not include any text before or after the JSON."
            ),
        )
        augmented = [json_instruction, *messages]

        for attempt in range(1, max_retries + 1):
            response = await self.chat(augmented, model=model, temperature=0.0)
            try:
                raw = response.content.strip()
                # Strip markdown code fences if present
                if raw.startswith("```"):
                    raw = raw.split("```")[1]
                    if raw.startswith("json"):
                        raw = raw[4:]
                    raw = raw.strip()
                return schema.model_validate_json(raw)
            except Exception as e:
                logger.warning(f"JSON parse attempt {attempt}/{max_retries} failed: {e}")
                if attempt == max_retries:
                    raise ValueError(
                        f"Could not parse LLM output as {schema.__name__} after {max_retries} attempts.\n"
                        f"Raw output:\n{response.content}"
                    ) from e
                augmented.append(Message(role="assistant", content=response.content))
                augmented.append(
                    Message(
                        role="user",
                        content=f"Your response was not valid JSON. Error: {e}. Please respond with only valid JSON.",
                    )
                )

    # ── Streaming ─────────────────────────────────────────────────────────────

    async def stream(
        self,
        messages: list[Message],
        *,
        model: str | None = None,
        temperature: float = 0.1,
    ) -> AsyncIterator[str]:
        model_name = model or self._primary
        async for chunk in await self._client.chat(
            model=model_name,
            messages=[{"role": m.role, "content": m.content} for m in messages],
            options={"temperature": temperature},
            stream=True,
        ):
            delta = chunk.get("message", {}).get("content", "")
            if delta:
                yield delta

    # ── Embeddings ────────────────────────────────────────────────────────────

    async def embed(self, text: str) -> list[float]:
        response = await self._client.embeddings(
            model=self._settings.embedding_model,
            prompt=text,
        )
        return response["embedding"]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        results = await asyncio.gather(*[self.embed(t) for t in texts])
        return list(results)

    # ── Availability check ────────────────────────────────────────────────────

    async def health_check(self) -> dict[str, bool]:
        status: dict[str, bool] = {}
        models = [self._primary, *self._fallbacks, self._settings.embedding_model]
        for model_name in models:
            try:
                await asyncio.wait_for(
                    self._client.show(model_name),
                    timeout=10,
                )
                status[model_name] = True
            except Exception:
                status[model_name] = False
                logger.warning(f"Model not available: {model_name}")
        return status
