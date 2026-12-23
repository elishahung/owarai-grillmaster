"""API keys from `.env` (next to `grill.toml`) and the process environment.

`.env` holds secrets only; everything else lives in `grill.toml`. Other
variables in the file are ignored because a dotenv file is commonly shared
with unrelated tools. A missing key surfaces where it is needed (the ASR
preflight), so commands that never call Azure run without one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from grillmaster.config.errors import ConfigError
from grillmaster.config.load import ENV_FILE_NAME

if TYPE_CHECKING:
    from pathlib import Path


class Secrets(BaseSettings):
    model_config = SettingsConfigDict(
        env_file_encoding="utf-8", extra="ignore", frozen=True
    )

    # The endpoint is no secret but is tied to the key's Azure resource.
    azure_speech_key: SecretStr | None = None
    azure_speech_endpoint: SecretStr | None = None

    def require_azure_speech(self) -> tuple[str, str]:
        """The Azure Speech endpoint and key; `ConfigError` when one is not set."""
        return (
            _require(self.azure_speech_endpoint, "AZURE_SPEECH_ENDPOINT"),
            _require(self.azure_speech_key, "AZURE_SPEECH_KEY"),
        )


def _require(key: SecretStr | None, name: str) -> str:
    if key is None or not key.get_secret_value():
        raise ConfigError(
            f"{name} is not set; add it to the {ENV_FILE_NAME} "
            "beside grill.toml or to the environment"
        )
    return key.get_secret_value()


def load_secrets(root: Path) -> Secrets:
    """Read `root/.env`; process environment variables take precedence."""
    return Secrets(_env_file=root / ENV_FILE_NAME)  # pyright: ignore[reportCallIssue] - a pydantic-settings init option
