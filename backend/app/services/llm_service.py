import asyncio
import logging
import re
import time
from collections import deque
from typing import AsyncGenerator, Dict, Tuple

from fastapi import HTTPException, status
from groq import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncGroq,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    NotFoundError,
    RateLimitError,
)

from app.config import Settings

logger = logging.getLogger("app.services.llm_service")

FALLBACK_ANSWER = "I couldn't find sufficient information in the uploaded documents to answer this question."


class ProviderQuotaTracker:
    """Shared sliding-window quota tracker for Groq free-tier RPM/TPM limits."""

    def __init__(self, rpm_limit: int = 10, tpm_limit: int = 8000):
        self.rpm_limit = max(1, rpm_limit)
        self.tpm_limit = max(500, tpm_limit)
        self._requests: deque[float] = deque()
        self._tokens: deque[Tuple[float, int]] = deque()
        self._cooldown_until: float = 0.0
        self._lock = asyncio.Lock()

    def _prune(self, now: float) -> None:
        cutoff = now - 60.0
        while self._requests and self._requests[0] < cutoff:
            self._requests.popleft()
        while self._tokens and self._tokens[0][0] < cutoff:
            self._tokens.popleft()

    async def acquire(self, estimated_tokens: int) -> None:
        """Waits briefly if needed to respect provider RPM/TPM limits or Retry-After cooldown."""
        async with self._lock:
            now = time.monotonic()
            if self._cooldown_until > now:
                wait_s = min(self._cooldown_until - now, 15.0)
                if self._cooldown_until - now > 15.0:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail="Groq API rate limit cooldown active. Please wait a moment and try again.",
                    )
                logger.info("Respecting Groq Retry-After cooldown: waiting %.2fs.", wait_s)
                await asyncio.sleep(wait_s)
                now = time.monotonic()

            self._prune(now)

            if len(self._requests) >= self.rpm_limit:
                oldest = self._requests[0]
                wait_s = max(0.0, 60.0 - (now - oldest))
                if wait_s > 10.0:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail="Provider request rate limit reached. Please try again in a few seconds.",
                    )
                if wait_s > 0:
                    logger.info("Approaching Groq RPM limit (%d). Pacing request by %.2fs.", self.rpm_limit, wait_s)
                    await asyncio.sleep(wait_s)
                    now = time.monotonic()
                    self._prune(now)

            used_tokens = sum(t for _, t in self._tokens)
            if used_tokens + estimated_tokens > self.tpm_limit and self._tokens:
                logger.warning(
                    "Estimated TPM (%d + %d) approaches configured limit (%d).",
                    used_tokens,
                    estimated_tokens,
                    self.tpm_limit,
                )

            self._requests.append(now)
            self._tokens.append((now, estimated_tokens))

    async def record_actual_tokens(self, total_tokens: int) -> None:
        async with self._lock:
            now = time.monotonic()
            self._tokens.append((now, max(0, total_tokens)))

    async def set_cooldown(self, seconds: float) -> None:
        async with self._lock:
            self._cooldown_until = max(self._cooldown_until, time.monotonic() + max(0.0, seconds))


class LLMService:
    """Singleton service to handle asynchronous interactions with the Groq Cloud API."""

    _instance = None

    def __new__(cls, settings: Settings):
        if cls._instance is None:
            cls._instance = super(LLMService, cls).__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, settings: Settings):
        if self._initialized:
            return

        self.settings = settings
        self.model = self.settings.GROQ_MODEL or "qwen/qwen3.8-27b"
        self._client: AsyncGroq | None = None
        self._client_api_key: str | None = None
        self.quota_tracker = ProviderQuotaTracker(
            rpm_limit=self.settings.PROVIDER_RPM_LIMIT,
            tpm_limit=self.settings.PROVIDER_TPM_LIMIT,
        )

        if self.settings.has_groq_api_key:
            self._init_client()

        logger.info(
            "LLMService initialized. Provider: %s, Model: %s, Input Budget: %d, Max Output: %d",
            self.settings.LLM_PROVIDER,
            self.model,
            self.settings.LLM_INPUT_TOKEN_BUDGET,
            self.settings.LLM_MAX_TOKENS,
        )
        self._initialized = True

    def _init_client(self) -> AsyncGroq:
        """Initializes or reuses the AsyncGroq client with SDK retries disabled to avoid retry stacking."""
        api_key = (self.settings.GROQ_API_KEY or "").strip()
        if not api_key:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Groq API key is not configured. Please set GROQ_API_KEY in backend/.env.",
            )

        if self._client is None or self._client_api_key != api_key:
            self._client = AsyncGroq(
                api_key=api_key,
                timeout=float(self.settings.LLM_TIMEOUT),
                max_retries=0,  # Custom bounded retry logic handles retries without stacking
            )
            self._client_api_key = api_key
        return self._client

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Conservative token estimate (~4 characters per token)."""
        return max(1, len(text) // 4) if text else 0

    def enforce_input_budget(self, prompt: str) -> str:
        """Trims oversized prompts to stay within LLM_INPUT_TOKEN_BUDGET."""
        budget_chars = self.settings.LLM_INPUT_TOKEN_BUDGET * 4
        if len(prompt) <= budget_chars:
            return prompt
        logger.warning(
            "Prompt length (%d chars) exceeds input budget (%d chars). Trimming.",
            len(prompt),
            budget_chars,
        )
        return prompt[:budget_chars]

    @staticmethod
    def _strip_reasoning(text: str) -> str:
        """Strips any accidental <think>...</think> blocks from model output."""
        if not text:
            return ""
        cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
        return cleaned.strip()

    @staticmethod
    def _extract_retry_after(exc: APIStatusError) -> float | None:
        try:
            headers = getattr(exc.response, "headers", None)
            if headers and "retry-after" in headers:
                return float(headers["retry-after"])
        except (ValueError, TypeError):
            return None
        return None

    def _map_groq_error(self, exc: Exception) -> HTTPException:
        """Maps Groq SDK exceptions to sanitized, user-friendly HTTPExceptions."""
        if isinstance(exc, HTTPException):
            return exc
        if isinstance(exc, AuthenticationError):
            return HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Invalid Groq API key. Please verify GROQ_API_KEY configuration.",
            )
        if isinstance(exc, RateLimitError):
            return HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Groq API rate limit reached. Please wait a moment and try again.",
            )
        if isinstance(exc, APITimeoutError):
            return HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="The AI provider timed out while generating a response. Please try again.",
            )
        if isinstance(exc, APIConnectionError):
            return HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Unable to reach the Groq API service. Check network connectivity.",
            )
        if isinstance(exc, NotFoundError):
            return HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Configured model '{self.model}' is unavailable on Groq.",
            )
        if isinstance(exc, BadRequestError):
            msg = str(exc).lower()
            if "context" in msg or "token" in msg or "length" in msg:
                return HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Input exceeds the configured token budget. Try a shorter question.",
                )
            return HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The AI provider rejected the request parameters.",
            )
        if isinstance(exc, InternalServerError):
            return HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Groq API encountered a temporary server error. Please try again.",
            )
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to generate response from the AI provider.",
        )

    @staticmethod
    def _is_retryable(exc: Exception) -> bool:
        return isinstance(
            exc,
            (RateLimitError, APITimeoutError, APIConnectionError, InternalServerError),
        )

    def _build_request_kwargs(self, prompt: str, stream: bool) -> dict:
        return {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": self.settings.LLM_TEMPERATURE,
            "top_p": self.settings.TOP_P,
            "max_tokens": self.settings.LLM_MAX_TOKENS,
            "reasoning_effort": "none",
            "reasoning_format": "hidden",
            "stream": stream,
        }

    async def generate_response_with_usage(self, prompt: str) -> Tuple[str, Dict[str, int]]:
        """Generates a complete response asynchronously with bounded retries and token accounting."""
        if not prompt or not prompt.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Assembled prompt is empty.",
            )

        client = self._init_client()
        bounded_prompt = self.enforce_input_budget(prompt)
        est_input_tokens = self.estimate_tokens(bounded_prompt)

        await self.quota_tracker.acquire(est_input_tokens)

        max_retries = max(0, self.settings.LLM_MAX_RETRIES)
        start_time = time.time()

        for attempt in range(max_retries + 1):
            try:
                completion = await client.chat.completions.create(
                    **self._build_request_kwargs(bounded_prompt, stream=False)
                )
                raw_text = completion.choices[0].message.content or ""
                text = self._strip_reasoning(raw_text)

                usage = getattr(completion, "usage", None)
                prompt_tokens = getattr(usage, "prompt_tokens", est_input_tokens) if usage else est_input_tokens
                completion_tokens = getattr(usage, "completion_tokens", self.estimate_tokens(text)) if usage else self.estimate_tokens(text)
                await self.quota_tracker.record_actual_tokens(prompt_tokens + completion_tokens)

                elapsed = time.time() - start_time
                if not text:
                    logger.warning("Groq returned empty response text after %.4fs.", elapsed)
                    return FALLBACK_ANSWER, {
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": 0,
                    }

                logger.info(
                    "Groq Execution Complete - Model: %s, Time: %.4fs, Prompt Tokens: %d, Completion Tokens: %d",
                    self.model,
                    elapsed,
                    prompt_tokens,
                    completion_tokens,
                )
                return text, {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                }

            except Exception as exc:
                if isinstance(exc, RateLimitError):
                    retry_after = self._extract_retry_after(exc)
                    if retry_after:
                        await self.quota_tracker.set_cooldown(retry_after)

                if self._is_retryable(exc) and attempt < max_retries:
                    backoff = (
                        self._extract_retry_after(exc)
                        if isinstance(exc, RateLimitError)
                        else None
                    ) or min(8.0, 1.0 * (2 ** attempt))
                    logger.warning(
                        "Retryable Groq error (%s) on attempt %d/%d. Retrying in %.2fs.",
                        type(exc).__name__,
                        attempt + 1,
                        max_retries + 1,
                        backoff,
                    )
                    await asyncio.sleep(backoff)
                    continue

                logger.error("Groq request failed after %.4fs: %s", time.time() - start_time, type(exc).__name__)
                raise self._map_groq_error(exc)

        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to generate response from Groq.",
        )

    async def generate_response(self, prompt: str) -> str:
        """Generates a complete response string asynchronously."""
        text, _ = await self.generate_response_with_usage(prompt)
        return text

    async def stream_response(self, prompt: str) -> AsyncGenerator[dict, None]:
        """Streams response content deltas asynchronously.

        Retries only before the first content token is yielded to prevent duplicate output.
        """
        if not prompt or not prompt.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Assembled prompt is empty.",
            )

        client = self._init_client()
        bounded_prompt = self.enforce_input_budget(prompt)
        est_input_tokens = self.estimate_tokens(bounded_prompt)

        await self.quota_tracker.acquire(est_input_tokens)

        max_retries = max(0, self.settings.LLM_MAX_RETRIES)

        for attempt in range(max_retries + 1):
            emitted_any = False
            in_think_block = False
            prompt_tokens = est_input_tokens
            completion_tokens = 0
            total_chars = 0

            try:
                stream = await client.chat.completions.create(
                    **self._build_request_kwargs(bounded_prompt, stream=True)
                )
                async for chunk in stream:
                    usage = getattr(chunk, "usage", None)
                    if usage is None:
                        x_groq = getattr(chunk, "x_groq", None)
                        usage = getattr(x_groq, "usage", None) if x_groq else None
                    if usage:
                        prompt_tokens = getattr(usage, "prompt_tokens", prompt_tokens) or prompt_tokens
                        completion_tokens = getattr(usage, "completion_tokens", completion_tokens) or completion_tokens

                    if not chunk.choices:
                        continue

                    delta = chunk.choices[0].delta
                    content = getattr(delta, "content", None)
                    if not content:
                        continue

                    # Guard against accidental <think>...</think> tags in content
                    if "<think>" in content.lower():
                        in_think_block = True
                        content = re.sub(r"<think>.*", "", content, flags=re.DOTALL | re.IGNORECASE)
                    if in_think_block:
                        if "</think>" in content.lower():
                            in_think_block = False
                            content = re.sub(r".*</think>", "", content, flags=re.DOTALL | re.IGNORECASE)
                        else:
                            continue

                    if content:
                        emitted_any = True
                        total_chars += len(content)
                        yield {"type": "delta", "content": content}

                if completion_tokens == 0 and total_chars > 0:
                    completion_tokens = max(1, total_chars // 4)
                await self.quota_tracker.record_actual_tokens(prompt_tokens + completion_tokens)

                yield {
                    "type": "usage",
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                }
                return

            except Exception as exc:
                if isinstance(exc, RateLimitError):
                    retry_after = self._extract_retry_after(exc)
                    if retry_after:
                        await self.quota_tracker.set_cooldown(retry_after)

                if not emitted_any and self._is_retryable(exc) and attempt < max_retries:
                    backoff = (
                        self._extract_retry_after(exc)
                        if isinstance(exc, RateLimitError)
                        else None
                    ) or min(8.0, 1.0 * (2 ** attempt))
                    logger.warning(
                        "Retryable Groq stream error (%s) before first token on attempt %d/%d. Retrying in %.2fs.",
                        type(exc).__name__,
                        attempt + 1,
                        max_retries + 1,
                        backoff,
                    )
                    await asyncio.sleep(backoff)
                    continue

                logger.error(
                    "Groq stream error (emitted_any=%s): %s",
                    emitted_any,
                    type(exc).__name__,
                )
                raise self._map_groq_error(exc)
