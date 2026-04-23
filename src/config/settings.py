from pydantic_settings import BaseSettings
from pydantic import Field
from pathlib import Path


class Settings(BaseSettings):
    # OpenRouter / LLM
    openrouter_api_key: str = Field(..., env="OPENROUTER_API_KEY")
    openrouter_base_url: str = Field(
        default="https://openrouter.ai/api/v1",
        env="OPENROUTER_BASE_URL",
    )
    model: str = Field(default="anthropic/claude-sonnet-4-5", env="MODEL")

    # Agent runtime limits
    max_steps: int = Field(default=40, env="MAX_STEPS")
    max_runtime_sec: int = Field(default=900, env="MAX_RUNTIME_SEC")
    max_consecutive_failures: int = Field(default=5, env="MAX_CONSECUTIVE_FAILURES")
    max_retries_per_intent: int = Field(default=3, env="MAX_RETRIES_PER_INTENT")
    max_tools_per_turn: int = Field(default=3, env="MAX_TOOLS_PER_TURN")
    token_budget_limit: int = Field(default=80000, env="TOKEN_BUDGET_LIMIT")

    # Context window (how many recent steps to keep in full)
    context_window_steps: int = Field(default=10, env="CONTEXT_WINDOW_STEPS")

    # Browser
    user_data_dir: str = Field(default="./browser_profile", env="USER_DATA_DIR")
    headless: bool = Field(default=False, env="HEADLESS")

    # Traces
    traces_dir: str = Field(default="./traces", env="TRACES_DIR")

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}

    def traces_path(self) -> Path:
        p = Path(self.traces_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def user_data_path(self) -> Path:
        p = Path(self.user_data_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
