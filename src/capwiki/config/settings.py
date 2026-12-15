from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, Field


class SourceRoot(BaseModel):
    name: str
    path: str
    tier: Literal["hot", "plugin", "warm", "cold", "catalog"] = "hot"
    client: str | None = None
    enabled: bool = True


class SemanticConfig(BaseModel):
    provider: Literal["lexical_only", "local_hash", "local_fastembed", "ollama", "openai_compat"] = "lexical_only"
    model: str | None = None
    endpoint: str | None = None
    api_key_env: str | None = None
    remote_consent_granted: bool = False


class EnrichmentConfig(BaseModel):
    provider: Literal["deterministic", "ollama", "openai_compat", "vertex_carbon"] = "deterministic"
    model: str | None = None
    endpoint: str | None = None
    api_key_env: str | None = None
    remote_consent_granted: bool = False
    vertex_project: str | None = None
    vertex_location: str | None = None


class CapWikiConfig(BaseModel):
    language: Literal["en", "it"] = "en"
    sources: list[SourceRoot] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    semantic: SemanticConfig = Field(default_factory=SemanticConfig)
    enrichment: EnrichmentConfig = Field(default_factory=EnrichmentConfig)
    obsidian_enabled: bool = True
    telemetry_enabled: bool = True

    @classmethod
    def load(cls, path: Path) -> "CapWikiConfig":
        if not path.is_file():
            return cls()
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return cls.model_validate(data)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"language = {json.dumps(self.language)}",
            f"exclusions = {json.dumps(self.exclusions)}",
            f"obsidian_enabled = {'true' if self.obsidian_enabled else 'false'}",
            f"telemetry_enabled = {'true' if self.telemetry_enabled else 'false'}",
        ]
        for section in ("semantic", "enrichment"):
            options = getattr(self, section)
            lines.extend(["", f"[{section}]"])
            for name, value in options.model_dump(exclude_none=True).items():
                lines.append(f"{name} = {json.dumps(value)}")
        for src in self.sources:
            lines.extend(
                [
                    "",
                    "[[sources]]",
                    f"name = {json.dumps(src.name)}",
                    f"path = {json.dumps(src.path)}",
                    f"tier = {json.dumps(src.tier)}",
                    f"enabled = {'true' if src.enabled else 'false'}",
                ]
            )
            if src.client:
                lines.append(f"client = {json.dumps(src.client)}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
