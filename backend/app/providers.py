"""Provider profiles, server-side endpoint resolution and non-secret session snapshots.

Credentials never appear in a Target, a snapshot or an API response. They are resolved from
server-side configuration at the moment a request is made, by provider name only.
"""

import re
from dataclasses import asdict, dataclass, replace
from urllib.parse import urlparse

from .models import Problem

LOOPBACK = {"localhost", "127.0.0.1", "::1"}
MODEL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@ -]{0,199}$")
OUTPUT_MODES = ("json_object", "json_schema", "prompt")


@dataclass(frozen=True)
class Profile:
    name: str
    label: str
    base_url: str
    local: bool = False
    discovery: bool = True


PROFILES = {
    profile.name: profile
    for profile in (
        Profile("groq", "Groq", "https://api.groq.com/openai/v1"),
        Profile("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/"),
        Profile("openai", "OpenAI", "https://api.openai.com/v1"),
        Profile("openrouter", "OpenRouter", "https://openrouter.ai/api/v1"),
        Profile("lmstudio", "LM Studio", "http://127.0.0.1:1234/v1", local=True),
        Profile("ollama", "Ollama", "http://127.0.0.1:11434/v1", local=True),
        Profile("custom", "Custom OpenAI-compatible", "", discovery=False),
    )
}
NAMES = tuple(PROFILES)


def normalize(url):
    return (url or "").strip().rstrip("/")


def loopback(url):
    return urlparse(url).hostname in LOOPBACK


def canonical(base_url):
    """The named provider owning this endpoint, so a custom entry migrates without losing keys."""
    target = normalize(base_url)
    for profile in PROFILES.values():
        if profile.base_url and normalize(profile.base_url) == target:
            return profile.name
    return None


def validate_endpoint(url, label="provider base URL"):
    """Server-side only. A remote endpoint must use HTTPS; local inference stays on loopback."""
    endpoint = urlparse(url or "")
    if (
        not endpoint.hostname
        or endpoint.username
        or endpoint.password
        or endpoint.query
        or endpoint.fragment
        or endpoint.scheme not in {"http", "https"}
    ):
        raise ValueError(f"Set a valid {label} without credentials.")
    if endpoint.scheme != "https" and endpoint.hostname not in LOOPBACK:
        raise ValueError(f"A remote {label} requires HTTPS.")
    return url


def validate_model(model):
    if not model or not MODEL_PATTERN.fullmatch(model):
        raise Problem("Enter a valid model identifier for this provider.", 422)
    return model


@dataclass(frozen=True)
class Target:
    """One resolved, immutable provider configuration. Never holds a credential."""

    provider: str
    base_url: str
    model: str
    output_mode: str
    local: bool
    temperature: float
    timeout_seconds: float
    token_budget: int
    retries: int
    transient_retries: int
    retry_base_seconds: float
    retry_max_seconds: float
    retry_budget_seconds: float
    split_depth: int
    chunk_characters: int
    thinking: str = "disabled"
    thinking_stages: str = ""
    evaluation_batch_size: int = 4
    evaluation_batch_characters: int = 32000

    @property
    def label(self):
        return PROFILES[self.provider].label if self.provider in PROFILES else self.provider

    def snapshot(self):
        return asdict(self)

    def using(self, **changes):
        return replace(self, **changes)


def restore(snapshot, fallback):
    """Rebuild a Target from a stored session snapshot, ignoring later settings changes.

    Older sessions stored only a model, so anything absent falls back to current configuration.
    """
    values = asdict(fallback)
    for key in values:
        if isinstance(snapshot, dict) and snapshot.get(key) is not None:
            values[key] = snapshot[key]
    values["local"] = loopback(values["base_url"])
    return Target(**values)


DEEPSEEK_HOSTS = {"api.deepseek.com"}


def deepseek(target):
    return urlparse(getattr(target, "base_url", "")).hostname in DEEPSEEK_HOSTS


def thinking_mode(target, stage):
    """The thinking setting to send for this stage, or None to send no DeepSeek parameter."""
    if not deepseek(target):
        return None
    if stage in {item.strip() for item in target.thinking_stages.split(",") if item.strip()}:
        return "enabled"
    return None if target.thinking == "default" else target.thinking


def sized(target, tokens):
    """The same target with a smaller output allowance, never a larger one.

    Reasoning shares the allowance with the answer, so a thinking request keeps the full budget.
    """
    if not hasattr(target, "using") or (deepseek(target) and target.thinking != "disabled"):
        return target
    return target.using(token_budget=max(256, min(target.token_budget, int(tokens))))


def model_name(target):
    """Accepts a Target or a bare model string, so test doubles stay simple."""
    return getattr(target, "model", target)


def provider_name(target, default=None):
    return getattr(target, "provider", default)
