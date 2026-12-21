import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .models import Problem
from .providers import (
    LOOPBACK,
    NAMES,
    PROFILES,
    Target,
    canonical,
    loopback,
    normalize,
    restore,
    validate_endpoint,
)

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".studio"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", extra="ignore", env_file_encoding="utf-8", hide_input_in_errors=True,
        env_ignore_empty=True,
    )
    mongodb_uri: SecretStr = SecretStr("mongodb://127.0.0.1:27017")
    mongodb_database: str = Field("requirements_agent", pattern=r"^[a-zA-Z0-9_-]{1,63}$")
    # Name of the single workspace organization, used when it is first created.
    workspace_name: str = Field("Thought Frameworks", min_length=1, max_length=240)
    workspace_description: str = Field("Local Requirements Studio workspace", max_length=4000)
    # Legacy single-provider configuration. It still selects the active provider and supplies
    # that one provider's endpoint, credential and model.
    llm_provider: Literal["groq", "gemini", "openai", "openrouter", "lmstudio", "ollama", "custom"] = "gemini"
    llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    llm_model: str = Field("gemini-3.5-flash", min_length=1)
    llm_api_key: SecretStr = SecretStr("")
    llm_temperature: float = Field(0.1, ge=0, le=2)
    llm_timeout_seconds: float = Field(120, gt=0, le=600)
    llm_token_budget: int = Field(8192, ge=256, le=65536)
    llm_retries: int = Field(2, ge=0, le=3)
    llm_output_mode: Literal["json_object", "json_schema", "prompt"] = "json_object"
    # Per-provider configuration. An empty value means "not configured here".
    groq_api_key: SecretStr = SecretStr("")
    groq_model: str = ""
    groq_base_url: str = ""
    groq_output_mode: str = ""
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = ""
    gemini_base_url: str = ""
    gemini_output_mode: str = ""
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = ""
    openai_base_url: str = ""
    openai_output_mode: str = ""
    openrouter_api_key: SecretStr = SecretStr("")
    openrouter_model: str = ""
    openrouter_base_url: str = ""
    openrouter_output_mode: str = ""
    lmstudio_api_key: SecretStr = SecretStr("")
    lmstudio_model: str = ""
    lmstudio_base_url: str = ""
    lmstudio_output_mode: str = ""
    ollama_api_key: SecretStr = SecretStr("")
    ollama_model: str = ""
    ollama_base_url: str = ""
    ollama_output_mode: str = ""
    # Reliability budgets. Retries and total retry time stay bounded.
    llm_transient_retries: int = Field(2, ge=0, le=5)
    llm_retry_base_seconds: float = Field(0.5, gt=0, le=10)
    llm_retry_max_seconds: float = Field(8, gt=0, le=60)
    llm_retry_budget_seconds: float = Field(90, gt=0, le=600)
    llm_split_depth: int = Field(2, ge=0, le=4)
    discovery_timeout_seconds: float = Field(8, gt=0, le=60)
    evaluation_timeout_seconds: int = Field(900, ge=30, le=7200)
    persistence_reserve_seconds: int = Field(60, ge=5, le=600)
    chunk_characters: int = Field(10000, ge=2000, le=60000)
    # DeepSeek reasoning control, sent only to the DeepSeek endpoint. "default" sends nothing.
    llm_thinking: Literal["disabled", "enabled", "default"] = "disabled"
    llm_thinking_stages: str = ""  # comma-separated stages that keep thinking on, e.g. "rewrite"
    # Local spending guard for one analysis, rewrite or reevaluation. 0 disables a limit.
    analysis_max_requests: int = Field(120, ge=0)
    analysis_max_tokens: int = Field(600000, ge=0)
    analysis_max_cost_usd: float = Field(0.25, ge=0)
    # What this application may still spend in total. Unset means no cumulative limit.
    llm_spend_allowance_usd: float | None = Field(None, ge=0)
    llm_pricing_file: str = ""
    # Evaluation batching.
    evaluation_batch_size: int = Field(4, ge=1, le=20)
    evaluation_batch_characters: int = Field(32000, ge=4000, le=200000)
    # Local retrieval. The embedding model runs on CPU and is never downloaded while serving.
    rag_enabled: bool = True
    rag_top_k: int = Field(4, ge=0, le=10)
    rag_context_characters: int = Field(3000, ge=0, le=20000)
    rag_min_similarity: float = Field(0.25, ge=-1, le=1)
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_revision: str = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
    embedding_threads: int = Field(2, ge=1, le=8)
    whisper_threads: int = Field(2, ge=1, le=8)
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_beam_size: int = Field(5, ge=1, le=10)
    whisper_vad_filter: bool = True
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    max_upload_size_mb: int = Field(100, ge=1, le=500)
    max_total_upload_size_mb: int = Field(250, ge=1, le=1000)
    max_files_per_analysis: int = Field(10, ge=1, le=50)
    processor_timeout_seconds: int = Field(900, ge=5, le=7200)
    analysis_timeout_seconds: int = Field(3600, ge=30, le=14400)
    # Local single-account authentication. Accounts live in MongoDB as scrypt hashes and are
    # created with `python -m backend.account`; no credential is configured here.
    auth_required: bool = True
    auth_session_hours: float = Field(8, gt=0, le=168)
    auth_max_attempts: int = Field(5, ge=1, le=50)
    auth_lockout_minutes: float = Field(15, gt=0, le=1440)
    # Federated sign-in through Firebase. Disabled until an operator sets the project and the
    # service-account file; the file path must stay outside this repository. Each provider must
    # also be linked to an existing account before it can sign in.
    firebase_auth_enabled: bool = False
    firebase_google_enabled: bool = True
    firebase_microsoft_enabled: bool = False
    firebase_project_id: str = Field("", max_length=200)
    google_application_credentials: str = Field("", max_length=1024)
    microsoft_tenant_id: str = Field("", max_length=200)
    federated_max_auth_age_minutes: float = Field(10, gt=0, le=120)
    # Self-registration. Off by default: an unknown verified Google identity is refused, as in
    # every earlier release. When on, a new account is created as an ordinary member with no
    # administrative rights and no access to anyone else's projects. The allowlist is an
    # optional comma-separated list of addresses or domains for controlled internal testing.
    auth_google_self_registration_enabled: bool = False
    auth_registration_allowlist: str = Field("", max_length=4000)
    # Onboarding policy: whether a pending invitation that is still valid (issuer active and still
    # authorized, scope and role intact) lets an address register although it is not on the
    # allowlist. Off by default, so an invitation alone never widens who may self-register.
    auth_invitations_bypass_allowlist: bool = False
    # Email of the existing administrator that owns projects created before ownership existed.
    # Left empty, the single administrator is used; with several, projects stay unowned.
    auth_migration_owner_email: str = Field("", max_length=254)
    backend_host: Literal["127.0.0.1", "localhost"] = "127.0.0.1"
    backend_port: int = Field(8000, ge=1, le=65535)
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    # Remote demonstration through a forwarded HTTPS address. Off by default. The backend itself
    # stays on loopback; only the web entry on this machine is ever forwarded. The origin and the
    # host must name the same single HTTPS host: no wildcard, no path, no loopback address.
    demo_mode_enabled: bool = False
    demo_public_origin: str = Field("", max_length=300)
    demo_allowed_host: str = Field("", max_length=253)
    # Functional testing. Off by default: when off, its API does not exist and no worker starts.
    # Runs execute against a throwaway application and database; results are kept in a database of
    # their own, never among the product's collections.
    functional_tests_enabled: bool = False
    functional_tests_database: str = Field("", max_length=63, pattern=r"^[a-zA-Z0-9_-]*$")
    functional_tests_timeout_seconds: int = Field(300, ge=30, le=1800)
    # Screenshots, traces and logs are deleted after this many days, or once this many newer runs
    # have evidence. The run's record, verdicts and reviews are kept.
    functional_tests_evidence_days: int = Field(30, ge=1, le=3650)
    functional_tests_evidence_runs: int = Field(100, ge=1, le=10000)
    # Failed runs keep their evidence longer, for investigation, and do not count against the limit above.
    functional_tests_failed_evidence_days: int = Field(90, ge=1, le=3650)
    # The stored PDF report of a run, which outlives its evidence.
    # A recording of a session cannot be searched for secrets; one larger than this is not kept.
    functional_tests_video_max_mb: int = Field(40, ge=1, le=500)
    # Publishing approved defects to Jira. Nothing is contacted until an address is set; the account is a credential
    # reference (FUNCTIONAL_TESTS_CRED_<REF>_USER / _SECRET, the user and an API token), never a value here.
    functional_tests_jira_url: str = ""
    functional_tests_jira_project: str = ""
    functional_tests_jira_credential: str = ""
    functional_tests_jira_allow_loopback: bool = False
    functional_tests_report_days: int = Field(180, ge=1, le=3650)
    # Pause after each browser operation while somebody is watching (visible window or live preview).
    functional_tests_slow_mo_ms: int = Field(250, ge=0, le=2000)
    # Limits for planning one test from an instruction, on top of the application's spend allowance.
    functional_tests_plan_timeout_seconds: int = Field(90, ge=5, le=600)
    functional_tests_plan_max_requests: int = Field(3, ge=1, le=10)
    functional_tests_plan_max_tokens: int = Field(24000, ge=2000, le=200000)
    functional_tests_plan_max_cost_usd: float = Field(0.02, ge=0, le=1)
    # What all planning together may spend, whatever LLM_SPEND_ALLOWANCE_USD says.
    functional_tests_plan_allowance_usd: float = Field(1.0, ge=0)
    # A testing session can also ask the model about each failed scenario, without being asked again.
    # It costs money, so it is off by default; the planning limits and allowances apply either way.
    functional_tests_auto_investigate: bool = False
    # Explicit administrator opt-in, separate from registered scenario execution.
    functional_tests_autonomous: bool = False
    functional_tests_max_actions: int = Field(40, ge=1, le=100)
    functional_tests_max_depth: int = Field(8, ge=1, le=20)
    functional_tests_max_repeats: int = Field(2, ge=1, le=3)
    functional_tests_agent_requests: int = Field(48, ge=1, le=150)
    functional_tests_agent_tokens: int = Field(120000, ge=2000, le=500000)
    functional_tests_agent_cost_usd: float = Field(0.10, gt=0, le=2)
    # The port of the local web entry (the built client and the /api proxy). Loopback only.
    gateway_port: int = Field(5173, ge=1, le=65535)

    @property
    def legacy_provider(self):
        """Which named provider the LLM_* variables configure.

        A custom entry pointing at a canonical endpoint (the existing Groq setup) is recognized
        as that provider, so its key and model carry over without being regenerated.
        """
        if self.llm_provider != "custom":
            return self.llm_provider
        return canonical(self._legacy_url) or "custom"

    @property
    def _legacy_url(self):
        """LLM_BASE_URL only when it was actually configured.

        The field's built-in default is Gemini's endpoint; treating that default as configured
        would send another named provider's requests and credential to Gemini.
        """
        if "llm_base_url" not in self.model_fields_set:
            return ""
        return (self.llm_base_url or "").strip()

    @property
    def _legacy_names(self):
        return {self.llm_provider, self.legacy_provider}

    def _own(self, name, field):
        return (getattr(self, f"{name}_{field}", "") or "").strip()

    def provider_base_url(self, name):
        own = self._own(name, "base_url")
        if own:
            return own
        if name in self._legacy_names and self._legacy_url:
            return self._legacy_url
        return PROFILES[name].base_url

    def provider_key(self, name):
        """A provider's own credential, or the legacy key only for the provider it configures."""
        own = getattr(self, f"{name}_api_key", None)
        if own is not None and own.get_secret_value():
            return own.get_secret_value()
        if name in self._legacy_names:
            return self.llm_api_key.get_secret_value()
        return ""

    def provider_model(self, name):
        own = self._own(name, "model")
        if own:
            return own
        if name in self._legacy_names:
            return self.llm_model.strip()
        return ""

    def provider_output_mode(self, name):
        own = self._own(name, "output_mode")
        return own if own else self.llm_output_mode

    def provider_local(self, name):
        return loopback(self.provider_base_url(name))

    def configured(self, name):
        """Local servers need no credential; remote providers must have their own key."""
        return bool(self.provider_base_url(name)) and (
            self.provider_local(name) or bool(self.provider_key(name))
        )

    @property
    def local_inference(self):
        return self.provider_local(self.legacy_provider)

    @property
    def origins(self):
        return [s.strip() for s in self.cors_origins.split(",")]

    @property
    def functional_results_database(self):
        return self.functional_tests_database or (self.mongodb_database[:60] + "_ft")

    @property
    def demo_origin(self):
        """The one extra browser origin accepted in demonstration mode, or empty."""
        return self.demo_public_origin.strip().rstrip("/").lower() if self.demo_mode_enabled else ""

    @property
    def demo_host(self):
        return self.demo_allowed_host.strip().lower() if self.demo_mode_enabled else ""

    def resolve(self, name=None, model=None):
        name = name or self.legacy_provider
        if name not in PROFILES:
            raise Problem("Unsupported provider.", 422)
        base_url = self.provider_base_url(name)
        if not base_url:
            raise Problem("This provider has no configured endpoint.", 422)
        validate_endpoint(base_url)
        return Target(
            provider=name,
            base_url=base_url,
            model=(model or self.provider_model(name)).strip(),
            output_mode=self.provider_output_mode(name),
            local=loopback(base_url),
            temperature=self.llm_temperature,
            timeout_seconds=self.llm_timeout_seconds,
            token_budget=self.llm_token_budget,
            retries=self.llm_retries,
            transient_retries=self.llm_transient_retries,
            retry_base_seconds=self.llm_retry_base_seconds,
            retry_max_seconds=self.llm_retry_max_seconds,
            retry_budget_seconds=self.llm_retry_budget_seconds,
            split_depth=self.llm_split_depth,
            chunk_characters=self.chunk_characters,
            thinking=self.llm_thinking,
            thinking_stages=self.llm_thinking_stages,
            evaluation_batch_size=self.evaluation_batch_size,
            evaluation_batch_characters=self.evaluation_batch_characters,
        )

    def restore(self, snapshot):
        """Rebuild a queued analysis's own provider configuration from its stored snapshot."""
        name = (snapshot or {}).get("provider") or self.legacy_provider
        if name not in PROFILES:
            name = self.legacy_provider
        return restore(snapshot, self.resolve(name))

    def summaries(self):
        """Non-secret provider descriptions for the settings interface."""
        rows = []
        for name, profile in PROFILES.items():
            base_url = self.provider_base_url(name)
            rows.append(
                {
                    "provider": name,
                    "label": profile.label,
                    "base_url": base_url,
                    "local": self.provider_local(name),
                    "configured": self.configured(name),
                    "model": self.provider_model(name),
                    "output_mode": self.provider_output_mode(name),
                    "discovery": profile.discovery or bool(base_url),
                }
            )
        return rows

    @model_validator(mode="after")
    def endpoints(self):
        for name in NAMES:
            url = self.provider_base_url(name)
            if not url:
                continue
            label = PROFILES[name].label
            validate_endpoint(url, f"{label} base URL")
            # A named provider's endpoint may be overridden server-side, but never pointed at
            # another named provider's canonical endpoint: its credential would go there.
            owner = canonical(url)
            if name != "custom" and owner and owner != name:
                raise ValueError(
                    f"{label} is configured with the {PROFILES[owner].label} endpoint. "
                    "Use that provider's own settings instead."
                )
            if PROFILES[name].local and not loopback(url):
                raise ValueError(f"{label} must use a loopback address.")
        if normalize(self.llm_base_url):
            validate_endpoint(self.llm_base_url)
        if any(urlparse(s).hostname not in LOOPBACK for s in self.origins):
            raise ValueError("CORS origins must use loopback addresses.")
        if self.demo_mode_enabled:
            self._check_demo()
            if self.functional_tests_enabled:
                # Starting browsers and servers must not be reachable through a forwarded address.
                raise ValueError("Functional testing cannot be enabled together with demonstration mode.")
        return self

    def _check_demo(self):
        origin, host = self.demo_public_origin.strip(), self.demo_allowed_host.strip().lower()
        if not origin or not host:
            raise ValueError("Demonstration mode needs DEMO_PUBLIC_ORIGIN and DEMO_ALLOWED_HOST.")
        parsed = urlparse(origin)
        if parsed.scheme != "https":
            raise ValueError("DEMO_PUBLIC_ORIGIN must be an https address.")
        if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment or parsed.username or parsed.password:
            raise ValueError("DEMO_PUBLIC_ORIGIN must be only a scheme and host, with no path or credentials.")
        name = (parsed.hostname or "").lower()
        # Exactly one DNS name. A wildcard, a list, a port or a loopback or numeric address would
        # widen who may be served and which sessions could be fixed from another site.
        if not re.fullmatch(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", name):
            raise ValueError("DEMO_PUBLIC_ORIGIN must name one host, such as a forwarded tunnel address.")
        if parsed.port not in (None, 443):
            raise ValueError("DEMO_PUBLIC_ORIGIN must not carry a port.")
        if host != name:
            raise ValueError("DEMO_ALLOWED_HOST must be exactly the host of DEMO_PUBLIC_ORIGIN.")
        if name in LOOPBACK or name.endswith(".localhost"):
            raise ValueError("Demonstration mode is for a forwarded address, not a loopback one.")


@lru_cache
def settings():
    return Settings()
