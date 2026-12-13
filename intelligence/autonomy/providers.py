"""Central model and provider configuration for MOMO CELL.

One place for the default model, the ordered fallback, the endpoint and the
environment variable names. No credentials live here: the API key is read from
the environment by the caller, and this module only names the variable.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_MODEL = "gemini-3.6-flash"
DEFAULT_FALLBACK_MODEL = "gemini-3.8-flash"
DEFAULT_API_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"

MODEL_ENV = "GEMINI_MODEL"
FALLBACK_MODEL_ENV = "GEMINI_FALLBACK_MODEL"
API_URL_ENV = "GEMINI_API_URL"
API_KEY_ENV = "GEMINI_API_KEY"


@dataclass(frozen=True)
class ModelSettings:
    """Resolved model configuration for one process."""

    model: str
    fallback_model: str
    api_url: str

    @property
    def chain(self) -> tuple[str, ...]:
        """Models in the order they may be tried, without duplicates."""
        return tuple(dict.fromkeys((self.model, self.fallback_model)))


def primary_model(default: str = DEFAULT_MODEL) -> str:
    """The configured primary model, falling back to ``default`` when unset."""
    return os.environ.get(MODEL_ENV, default).strip() or default


def fallback_model(default: str = DEFAULT_FALLBACK_MODEL) -> str:
    """The configured fallback model, falling back to ``default`` when unset."""
    return os.environ.get(FALLBACK_MODEL_ENV, default).strip() or default


def api_url(default: str = DEFAULT_API_URL) -> str:
    return os.environ.get(API_URL_ENV, default)


def load_model_settings(model: str | None = None) -> ModelSettings:
    """Resolve the model configuration once, using ``model`` as the primary default."""
    resolved_primary = primary_model(model or DEFAULT_MODEL)
    return ModelSettings(
        model=resolved_primary,
        fallback_model=fallback_model(),
        api_url=api_url(),
    )
