from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".studio"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", extra="ignore", env_file_encoding="utf-8", hide_input_in_errors=True
    )
    mongodb_uri: SecretStr = SecretStr("mongodb://127.0.0.1:27017")
    mongodb_database: str = Field("requirements_agent", pattern=r"^[a-zA-Z0-9_-]{1,63}$")
    llm_provider: Literal["gemini", "lmstudio", "openai", "openrouter", "custom"] = "gemini"
    llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    llm_model: str = Field("gemini-3.5-flash", min_length=1)
    llm_api_key: SecretStr = SecretStr("")
    llm_temperature: float = Field(0.1, ge=0, le=2)
    llm_timeout_seconds: float = Field(120, gt=0, le=600)
    llm_token_budget: int = Field(8192, ge=256, le=65536)
    llm_retries: int = Field(2, ge=0, le=3)
    llm_output_mode: Literal["json_object", "json_schema", "prompt"] = "json_object"
    chunk_characters: int = Field(10000, ge=2000, le=60000)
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
    backend_host: Literal["127.0.0.1", "localhost"] = "127.0.0.1"
    backend_port: int = Field(8000, ge=1, le=65535)
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def local_inference(self):
        return urlparse(self.llm_base_url).hostname in {"localhost", "127.0.0.1", "::1"}

    @property
    def origins(self):
        return [s.strip() for s in self.cors_origins.split(",")]

    @model_validator(mode="after")
    def endpoints(self):
        endpoint = urlparse(self.llm_base_url)
        if (
            not endpoint.hostname
            or endpoint.username
            or endpoint.password
            or endpoint.query
            or endpoint.fragment
        ):
            raise ValueError("Set a valid provider base URL without credentials.")
        if endpoint.scheme != "https" and not (endpoint.scheme == "http" and self.local_inference):
            raise ValueError("A remote provider requires HTTPS.")
        if any(urlparse(s).hostname not in {"localhost", "127.0.0.1", "::1"} for s in self.origins):
            raise ValueError("CORS origins must use loopback addresses.")
        return self


@lru_cache
def settings():
    return Settings()
