from __future__ import annotations

import os
from abc import ABC, abstractmethod

import requests


class AiClient(ABC):
    @abstractmethod
    def generate(self, field_name: str, source_text: str, row_context: dict[str, object]) -> str:
        raise NotImplementedError


class MockAiClient(AiClient):
    def generate(self, field_name: str, source_text: str, row_context: dict[str, object]) -> str:
        text = source_text.strip()
        if not text:
            return ""

        if field_name == "title":
            text = " ".join(text.split())
            return text[:200]

        if field_name == "bullets":
            lines = [line.strip(" -*\u2022") for line in text.splitlines() if line.strip()]
            normalized = [f"- {line}" for line in lines[:5]]
            return "\n".join(normalized)

        if field_name == "description":
            paragraphs = [part.strip() for part in text.split("\n\n") if part.strip()]
            return "\n\n".join(paragraphs[:3])

        return text


class OpenAICompatibleClient:
    def __init__(self) -> None:
        self.api_key = os.getenv("OPENAI_API_KEY")
        self.base_url = os.getenv("OPENAI_BASE_URL")
        self.model = os.getenv("OPENAI_MODEL")

        missing = [
            name
            for name, value in (
                ("OPENAI_API_KEY", self.api_key),
                ("OPENAI_BASE_URL", self.base_url),
                ("OPENAI_MODEL", self.model),
            )
            if not value
        ]
        if missing:
            raise ValueError(f"missing environment variables: {', '.join(missing)}")

    def generate(self, prompt: str) -> str:
        endpoint = self._build_endpoint(self.base_url or "")
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        try:
            response = requests.post(endpoint, json=payload, headers=headers, timeout=10)
            response.raise_for_status()
        except requests.Timeout as exc:
            raise Exception("request timeout") from exc
        except requests.RequestException as exc:
            raise Exception(f"request failed: {exc}") from exc

        try:
            data = response.json()
        except ValueError as exc:
            raise Exception("invalid json response") from exc

        text = self._extract_text(data)
        if not text:
            raise Exception("empty response text")
        return text

    def _build_endpoint(self, base_url: str) -> str:
        trimmed = base_url.rstrip("/")
        if trimmed.endswith("/chat/completions"):
            return trimmed
        if trimmed.endswith("/v1"):
            return f"{trimmed}/chat/completions"
        return f"{trimmed}/v1/chat/completions"

    def _extract_text(self, data: dict) -> str:
        choices = data.get("choices")
        if not choices:
            return ""

        first_choice = choices[0] or {}
        message = first_choice.get("message") or {}
        content = message.get("content")

        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            text_parts = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    text_parts.append(str(item.get("text", "")))
            return "".join(text_parts).strip()

        text = first_choice.get("text")
        if isinstance(text, str):
            return text.strip()
        return ""


def get_ai_client(provider: str):
    normalized = provider.strip().lower()
    if normalized == "mock":
        return MockAiClient()
    if normalized == "openai":
        return OpenAICompatibleClient()
    raise ValueError(f"unsupported ai provider: {provider}")
