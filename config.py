from cryptography.fernet import Fernet
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Значение по умолчанию вынесено в константу, чтобы валидатор мог
# его отклонить (см. validate_jwt_secret).
_DEFAULT_JWT_SECRET = "change-me-in-production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Database
    db_url: str = "postgresql+asyncpg://app:app@postgres:5432/app"

    # Redis
    redis_url: str = "redis://redis:6379/0"

    # JWT
    jwt_secret: str = _DEFAULT_JWT_SECRET
    jwt_expire_minutes: int = 60

    # Fernet
    fernet_key: str = ""

    # GigaChat
    gigachat_credentials: str = "change-me"
    gigachat_scope: str = "GIGACHAT_API_PERS"

    # STT
    stt_provider: str = "stub"
    salute_api_key: str = ""

    # Vision
    vision_provider: str = "stub"

    # Document
    document_provider: str = "auto"

    # MAX
    max_api_base_url: str = "https://botapi.max.ru"
    max_webhook_base_url: str = "https://your-domain.example"

    # Logging
    log_level: str = "INFO"

    @field_validator("fernet_key")
    @classmethod
    def validate_fernet_key(cls, value: str) -> str:
        try:
            Fernet(value.encode())
        except Exception as exc:
            raise ValueError(
                "FERNET_KEY is not a valid Fernet key. Generate one with: "
                'python -c "from cryptography.fernet import Fernet; '
                'print(Fernet.generate_key().decode())"'
            ) from exc
        return value

    @field_validator("jwt_secret")
    @classmethod
    def validate_jwt_secret(cls, value: str) -> str:
        # Дефолтный секрет публично известен: с ним любой может подписать
        # валидный JWT для произвольного sub и получить доступ к чужим
        # задачам и настройкам. Fail fast вместо тихой деградации.
        if value == _DEFAULT_JWT_SECRET or len(value) < 32:
            raise ValueError(
                "JWT_SECRET must be set to a non-default value of at least "
                "32 characters. Generate one with: "
                'python -c "import secrets; print(secrets.token_urlsafe(48))"'
            )
        return value


settings = Settings()
