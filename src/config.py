from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

import yaml
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Bugzilla
    bugzilla_url: str = ""
    bugzilla_username: str = ""
    bugzilla_password: str = ""
    bugzilla_api_key: str = ""
    bugzilla_project: str = ""
    bugzilla_assigned_user: str = ""

    # Git
    git_repo_url: str = ""
    git_base_branch: str = "dev"
    git_local_clone_path: str = "~/repos/banking-app"
    git_remote_name: str = "origin"
    git_token: str = ""

    # LLM
    ollama_base_url: str = "http://localhost:11434"
    primary_model: str = "qwen2.5-coder:72b"
    fallback_models: str = "deepseek-coder-v2,codestral,llama3.3"
    embedding_model: str = "bge-m3"
    ollama_timeout: int = 300

    # Vector DB
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str = ""

    # Thresholds
    max_bundle_delta_percent: float = 2.0
    max_perf_degradation_percent: float = 5.0
    max_verification_loops: int = 20
    min_rca_confidence: int = 80

    # Angular
    angular_port: int = 4201

    @field_validator("git_local_clone_path", mode="before")
    @classmethod
    def expand_path(cls, v: str) -> str:
        return str(Path(v).expanduser())

    @property
    def fallback_model_list(self) -> list[str]:
        return [m.strip() for m in self.fallback_models.split(",") if m.strip()]

    @property
    def clone_path(self) -> Path:
        return Path(self.git_local_clone_path)


class YamlConfig:
    """Loads static thresholds and non-secret config from config/settings.yaml."""

    def __init__(self, path: str = "config/settings.yaml") -> None:
        config_path = Path(path)
        if not config_path.exists():
            self._data: dict = {}
            return
        with open(config_path) as f:
            self._data = yaml.safe_load(f) or {}

    def get(self, *keys: str, default=None):
        node = self._data
        for key in keys:
            if not isinstance(node, dict):
                return default
            node = node.get(key, default)
        return node


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


@lru_cache(maxsize=1)
def get_yaml_config() -> YamlConfig:
    return YamlConfig()
