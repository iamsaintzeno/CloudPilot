"""Load the shared settings when a CloudPilot process starts."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from dotenv import dotenv_values


REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    db_path: Path
    diag_provider: Literal["stub", "ollama"]
    ollama_base_url: str
    ollama_model: str


def load_settings() -> Settings:
    """Read the repository's .env, with process environment values taking precedence."""
    file_values = dotenv_values(REPO_ROOT / ".env", interpolate=False)

    def read_setting(name: str, default: str) -> str:
        value = os.environ.get(name, file_values.get(name, default))
        if value is None or not value.strip():
            raise ValueError(f"{name} must not be empty")
        return value.strip()

    db_value = read_setting("CLOUDPILOT_DB", "data/cloudpilot.db")
    try:
        db_path = (REPO_ROOT / db_value).resolve()
        if db_path.is_dir():
            raise ValueError("Database path is a directory")
    except (OSError, RuntimeError, ValueError):
        raise ValueError("CLOUDPILOT_DB must be a valid database file path") from None

    provider = read_setting("DIAG_PROVIDER", "stub")
    if provider != "stub" and provider != "ollama":
        raise ValueError("DIAG_PROVIDER must be stub or ollama in this scaffold")

    ollama_url = read_setting("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    if provider == "ollama":
        _validate_ollama_url(ollama_url)

    return Settings(
        db_path=db_path,
        diag_provider=provider,
        ollama_base_url=ollama_url,
        ollama_model=read_setting("OLLAMA_MODEL", "qwen2.5:3b"),
    )


def _validate_ollama_url(value: str) -> None:
    error = "OLLAMA_BASE_URL must be a local HTTP(S) URL without credentials, query, or fragment"
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValueError(error) from None

    if (
        any(character.isspace() for character in value)
        or url.scheme not in {"http", "https"}
        or url.hostname not in {"127.0.0.1", "localhost", "::1"}
        or url.username is not None
        or url.password is not None
        or port == 0
        or url.query
        or url.fragment
    ):
        raise ValueError(error)
