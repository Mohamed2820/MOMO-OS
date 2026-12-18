# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Central model and provider configuration for MOMO CELL.

One place for the provider, the default model, the ordered fallback, the
endpoint and the environment variable names. No credentials live here: the API
key is read from the environment by the caller, and this module only names the
variable that carries it.

Two providers are described, both speaking the OpenAI chat-completions shape:

- ``groq`` (default): the model the project runs on. ``openai/gpt-oss-120b``
  reasons before it answers, so a caller that sets a small completion budget
  gets an empty ``content`` with the tokens spent on reasoning.
- ``gemini``: kept for a host that already carries that configuration.

Select with ``MOMO_MODEL_PROVIDER``. Each provider reads its own variables, so a
key for one provider can never be sent to the other's endpoint by accident.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

PROVIDER_ENV = "MOMO_MODEL_PROVIDER"


@dataclass(frozen=True)
class ProviderProfile:
    """One endpoint, its default models and the variables that configure it."""

    name: str
    api_url: str
    default_model: str
    default_fallback_model: str
    model_env: str
    fallback_model_env: str
    api_url_env: str
    api_key_env: str


GROQ = ProviderProfile(
    name="groq",
    api_url="https://api.groq.com/openai/v1/chat/completions",
    default_model="openai/gpt-oss-120b",
    default_fallback_model="openai/gpt-oss-20b",
    model_env="GROQ_MODEL",
    fallback_model_env="GROQ_FALLBACK_MODEL",
    api_url_env="GROQ_API_URL",
    api_key_env="GROQ_API_KEY",
)

GEMINI = ProviderProfile(
    name="gemini",
    api_url="https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    default_model="gemini-3.6-flash",
    default_fallback_model="gemini-3.8-flash",
    model_env="GEMINI_MODEL",
    fallback_model_env="GEMINI_FALLBACK_MODEL",
    api_url_env="GEMINI_API_URL",
    api_key_env="GEMINI_API_KEY",
)

PROFILES: dict[str, ProviderProfile] = {profile.name: profile for profile in (GROQ, GEMINI)}
DEFAULT_PROVIDER = GROQ.name


def active_profile(name: str | None = None) -> ProviderProfile:
    """The provider this process talks to, or a refusal naming what is allowed."""
    chosen = (name or os.environ.get(PROVIDER_ENV, "") or DEFAULT_PROVIDER).strip().lower()
    profile = PROFILES.get(chosen)
    if profile is None:
        allowed = ", ".join(sorted(PROFILES))
        raise ValueError(f"unknown model provider {chosen!r}; expected one of: {allowed}")
    return profile


@dataclass(frozen=True)
class ModelSettings:
    """Resolved model configuration for one process."""

    provider: str
    model: str
    fallback_model: str
    api_url: str
    api_key_env: str

    @property
    def chain(self) -> tuple[str, ...]:
        """Models in the order they may be tried, without duplicates."""
        return tuple(dict.fromkeys((self.model, self.fallback_model)))


def primary_model(default: str | None = None, *, profile: ProviderProfile | None = None) -> str:
    """The configured primary model, falling back to the provider's default."""
    chosen = profile or active_profile()
    fallback = default or chosen.default_model
    return os.environ.get(chosen.model_env, fallback).strip() or fallback


def fallback_model(default: str | None = None, *, profile: ProviderProfile | None = None) -> str:
    """The configured fallback model, falling back to the provider's default."""
    chosen = profile or active_profile()
    fallback = default or chosen.default_fallback_model
    return os.environ.get(chosen.fallback_model_env, fallback).strip() or fallback


def api_url(default: str | None = None, *, profile: ProviderProfile | None = None) -> str:
    chosen = profile or active_profile()
    return os.environ.get(chosen.api_url_env, default or chosen.api_url)


def load_model_settings(model: str | None = None, *, provider: str | None = None) -> ModelSettings:
    """Resolve the model configuration once, using ``model`` as the primary default."""
    chosen = active_profile(provider)
    return ModelSettings(
        provider=chosen.name,
        model=primary_model(model, profile=chosen),
        fallback_model=fallback_model(profile=chosen),
        api_url=api_url(profile=chosen),
        api_key_env=chosen.api_key_env,
    )
