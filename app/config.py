"""Configuration management for Vera Bot."""

import os
from pydantic import BaseModel, Field

_PLACEHOLDER_KEYS = {"", "sk-none", "none", "null", "fake", "test", "your_key_here", "placeholder"}


def _resolve_api_key() -> str:
    for var in ("LLM_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY"):
        val = (os.environ.get(var) or "").strip()
        if val and val.lower() not in _PLACEHOLDER_KEYS:
            return val
    return ""


def _resolve_base_url(api_key: str) -> str:
    explicit = (os.environ.get("LLM_BASE_URL") or "").strip()
    if explicit:
        return explicit
    if api_key.startswith("sk-or-"):
        return "https://openrouter.ai/api/v1"
    if api_key.startswith("gsk_"):
        return "https://api.groq.com/openai/v1"
    if api_key.startswith("AIza"):
        return "https://generativelanguage.googleapis.com/v1beta/openai"
    if os.environ.get("OPENROUTER_API_KEY", "").strip().lower() not in _PLACEHOLDER_KEYS and api_key == os.environ.get("OPENROUTER_API_KEY", "").strip():
        return "https://openrouter.ai/api/v1"
    return "https://api.openai.com/v1"


def _resolve_llm_model(base_url: str) -> str:
    explicit = (os.environ.get("LLM_MODEL") or "").strip()
    if explicit:
        return explicit
    if "openrouter" in base_url:
        return "openai/gpt-4o-mini"
    if "groq" in base_url:
        return "llama-3.1-8b-instant"
    if "generativelanguage.googleapis.com" in base_url:
        return "gemini-2.0-flash"
    return "gpt-4o-mini"


class Settings(BaseModel):
    port: int = Field(default_factory=lambda: int(os.environ.get("PORT", "8080")))
    host: str = Field(default_factory=lambda: os.environ.get("HOST", "0.0.0.0"))
    bot_url: str = Field(default_factory=lambda: os.environ.get("BOT_URL", "http://localhost:8080"))
    db_path: str = Field(default_factory=lambda: os.environ.get("DATABASE_PATH", "vera.db"))

    # Metadata
    team_name: str = Field(default_factory=lambda: os.environ.get("TEAM_NAME", "Nischal Agrawal"))
    team_members: list[str] = Field(
        default_factory=lambda: [
            m.strip() for m in os.environ.get("TEAM_MEMBERS", "Nischal Agrawal").split(",") if m.strip()
        ]
    )
    model_name: str = Field(default_factory=lambda: os.environ.get("MODEL_NAME", "hybrid-ewsa-gpt-4o-mini"))
    approach_desc: str = Field(
        default_factory=lambda: os.environ.get(
            "APPROACH_DESC",
            "Hybrid EWSA Architecture: Multi-Factor Signal Arbitration, Provenance-Grounded Drafts, Bounded Parallel LLM Copywriter, and Strict Numeric/Taboo/URL Hallucination Gate",
        )
    )
    contact_email: str = Field(default_factory=lambda: os.environ.get("CONTACT_EMAIL", "nishchal.agrawal.ug23@nsut.ac.in"))
    version: str = Field(default_factory=lambda: os.environ.get("BOT_VERSION", "2.0.0"))
    submitted_at: str = Field(default_factory=lambda: os.environ.get("SUBMITTED_AT", "2026-12-14T10:30:00Z"))

    # LLM Settings
    openrouter_api_key: str = Field(default_factory=lambda: os.environ.get("OPENROUTER_API_KEY", "").strip())
    openai_api_key: str = Field(default_factory=lambda: os.environ.get("OPENAI_API_KEY", "").strip())
    llm_api_key: str = Field(default_factory=_resolve_api_key)
    llm_base_url: str = Field(default_factory=lambda: _resolve_base_url(_resolve_api_key()))
    llm_model: str = Field(default_factory=lambda: _resolve_llm_model(_resolve_base_url(_resolve_api_key())))
    llm_timeout_sec: float = Field(default_factory=lambda: float(os.environ.get("LLM_TIMEOUT_SEC", "5.5")))
    tick_llm_budget_sec: float = Field(default_factory=lambda: float(os.environ.get("TICK_LLM_BUDGET_SEC", "7.0")))


settings = Settings()
