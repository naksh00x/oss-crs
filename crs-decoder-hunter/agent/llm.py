import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path


class LLMError(RuntimeError):
    pass


class BudgetExceeded(LLMError):
    pass


@dataclass
class Reply:
    text: str
    prompt_tokens: int
    completion_tokens: int


class Client:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 600, retries: int = 3):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.retries = retries

    @classmethod
    def from_env(cls, model: str) -> "Client | None":
        base_url = os.environ.get("OSS_CRS_LLM_API_URL")
        if not base_url:
            return None
        key = os.environ.get("OSS_CRS_LLM_API_KEY", "")
        key_file = os.environ.get("OSS_CRS_LLM_API_KEY_FILE")
        if key_file and Path(key_file).is_file():
            key = Path(key_file).read_text().strip()
        return cls(base_url, key, model)

    def complete(self, messages: list[dict], temperature: float = 0.4, max_tokens: int = 4096) -> Reply:
        body = json.dumps(
            {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        ).encode()
        payload = self._post(body)
        try:
            text = payload["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"unexpected response shape: {str(payload)[:300]}") from exc
        usage = payload.get("usage") or {}
        return Reply(text, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)))

    def _post(self, body: bytes) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        delay = 2.0
        for attempt in range(self.retries + 1):
            request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="replace")[:500]
                if "budget" in detail.lower():
                    raise BudgetExceeded(detail) from exc
                retryable = exc.code == 429 or exc.code >= 500
                if not retryable or attempt == self.retries:
                    raise LLMError(f"HTTP {exc.code} from {self.url}: {detail}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if attempt == self.retries:
                    raise LLMError(f"cannot reach {self.url}: {exc}") from exc
            time.sleep(delay)
            delay *= 2
        raise LLMError(f"no attempts made against {self.url}")
