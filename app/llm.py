"""LLM Client provider with connection pooling, strict latency budgets, and graceful fallback."""

import json
import logging
import os
import re
from typing import Any, Dict, Optional
import httpx

from app.config import settings, _PLACEHOLDER_KEYS

logger = logging.getLogger(__name__)


class LLMClient:
    def __init__(self, enable_llm: Optional[bool] = None):
        self.api_key = (settings.llm_api_key or "").strip()
        self.base_url = settings.llm_base_url.rstrip("/")
        self.model = settings.llm_model
        self.timeout = settings.llm_timeout_sec
        # Disable live external LLM calls during pytest runs unless explicitly enabled
        if enable_llm is not None:
            self._enabled = enable_llm
        elif os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("VERA_ENABLE_LLM_IN_TESTS") != "1":
            self._enabled = False
        else:
            self._enabled = True
        self._client: Optional[httpx.Client] = None

    def is_available(self) -> bool:
        if not self._enabled:
            return False
        key = (self.api_key or "").strip()
        if not key or key.lower() in _PLACEHOLDER_KEYS or len(key) < 12:
            return False
        return True

    def _get_client(self, timeout_sec: Optional[float] = None) -> httpx.Client:
        t = timeout_sec or self.timeout
        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(
                timeout=httpx.Timeout(t, connect=2.5),
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
        return self._client

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        timeout_sec: Optional[float] = None,
        temperature: float = 0.2,
    ) -> Optional[Dict[str, Any]]:
        """Invokes LLM with bounded timeout and expects JSON response."""
        if not self.is_available():
            return None

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if "openrouter" in self.base_url:
            headers["HTTP-Referer"] = "https://magicpin.com"
            headers["X-Title"] = "Vera Merchant AI"

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": 450,
            "response_format": {"type": "json_object"},
        }

        try:
            client = self._get_client(timeout_sec)
            resp = client.post(url, headers=headers, json=payload, timeout=timeout_sec or self.timeout)
            if resp.status_code == 200:
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                try:
                    return json.loads(content)
                except json.JSONDecodeError:
                    match = re.search(r"\{[\s\S]*\}", content)
                    if match:
                        return json.loads(match.group())
                    return None
            else:
                logger.warning("LLM call failed with status %s: %s", resp.status_code, resp.text[:200])
                return None
        except Exception as e:
            logger.warning("LLM call exception: %s", e)
            return None
