from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from abc import ABC, abstractmethod

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


class SemanticProvider(ABC):
    name: str

    @abstractmethod
    def is_available(self) -> bool: ...

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class LexicalOnlyProvider(SemanticProvider):
    name = "lexical_only"

    def is_available(self) -> bool:
        return False

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[] for _ in texts]


class LocalHashEmbedProvider(SemanticProvider):
    """Zero-dependency deterministic local feature-hashing embedder for offline fallback/CI."""

    name = "local_hash"

    def __init__(self, dim: int = 128) -> None:
        self.dim = dim

    def is_available(self) -> bool:
        return True

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            for tok in _TOKEN_RE.findall(text.casefold()):
                digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
                bucket = int.from_bytes(digest[:4], "little") % self.dim
                sign = 1.0 if (digest[4] & 1) == 0 else -1.0
                vec[bucket] += sign
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


class FastEmbedProvider(SemanticProvider):
    """Optional local ONNX embedding provider using `fastembed` (no external account)."""

    name = "local_fastembed"

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5") -> None:
        self.model = model
        self._embedder = None

    def is_available(self) -> bool:
        try:
            import fastembed  # noqa: F401
            return True
        except ImportError:
            return False

    def embed(self, texts: list[str]) -> list[list[float]]:
        from fastembed import TextEmbedding

        if self._embedder is None:
            self._embedder = TextEmbedding(model_name=self.model)
        return [list(map(float, vec)) for vec in self._embedder.embed(texts)]


class OllamaProvider(SemanticProvider):
    """Local Ollama embeddings provider (default http://127.0.0.1:11434)."""

    name = "ollama"

    def __init__(self, model: str = "nomic-embed-text", endpoint: str = "http://127.0.0.1:11434", timeout: float = 2.0, remote_consent_granted: bool = False) -> None:
        self.model = model
        self.endpoint = endpoint.rstrip("/")
        self.timeout = timeout
        self.remote_consent_granted = remote_consent_granted

    def _local_endpoint(self) -> bool:
        try:
            url = urlsplit(self.endpoint)
            if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
                return False
            if url.hostname == "localhost":
                return True
            return ipaddress.ip_address(url.hostname).is_loopback
        except ValueError:
            return False

    def _endpoint_allowed(self) -> bool:
        try:
            url = urlsplit(self.endpoint)
            if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
                return False
        except ValueError:
            return False
        return self.remote_consent_granted or self._local_endpoint()

    def _open(self, request, timeout):
        if self.remote_consent_granted:
            return urllib.request.urlopen(request, timeout=timeout)

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None

        # No proxy or redirect can silently turn local-only requests into remote ones.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        return opener.open(request, timeout=timeout)

    def is_available(self) -> bool:
        if not self._endpoint_allowed():
            return False
        try:
            req = urllib.request.Request(f"{self.endpoint}/api/tags", method="GET")
            with self._open(req, self.timeout) as resp:
                return resp.status == 200
        except (urllib.error.URLError, OSError):
            return False

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not self._endpoint_allowed():
            raise PermissionError("Remote Ollama endpoint requires explicit remote consent")
        out: list[list[float]] = []
        for text in texts:
            body = json.dumps({"model": self.model, "prompt": text}).encode("utf-8")
            req = urllib.request.Request(
                f"{self.endpoint}/api/embeddings",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self._open(req, max(self.timeout, 10.0)) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                out.append([float(x) for x in payload["embedding"]])
        return out


class OpenAICompatProvider(SemanticProvider):
    """Remote OpenAI-compatible embeddings provider; requires explicit remote_consent_granted=True."""

    name = "openai_compat"

    def __init__(
        self,
        *,
        endpoint: str,
        model: str,
        api_key_env: str = "OPENAI_API_KEY",
        remote_consent_granted: bool = False,
        timeout: float = 10.0,
    ) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.model = model
        self.api_key_env = api_key_env
        self.remote_consent_granted = remote_consent_granted
        self.timeout = timeout

    def is_available(self) -> bool:
        return bool(self.remote_consent_granted and os.environ.get(self.api_key_env, "").strip())

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.remote_consent_granted:
            raise PermissionError("Remote semantic provider requires explicit remote_consent_granted=True.")
        api_key = os.environ.get(self.api_key_env, "").strip()
        if not api_key:
            raise RuntimeError(f"Missing API key environment variable: {self.api_key_env}")
        body = json.dumps({"model": self.model, "input": texts}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.endpoint}/embeddings",
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return [[float(x) for x in item["embedding"]] for item in payload["data"]]
