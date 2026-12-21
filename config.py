import re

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
    # v2 нужен для структурированного вывода (response_format.json_schema):
    # на v1 GigaChat игнорирует схему и отвечает произвольным текстом.
    gigachat_model: str = "GigaChat-2-Max"
    gigachat_chat_url: str = "https://api.giga.chat/v2/chat/completions"

    # STT
    stt_provider: str = "stub"
    salute_api_key: str = ""

    # Vision
    vision_provider: str = "stub"

    # Document
    document_provider: str = "auto"

    # MAX
    max_api_base_url: str = "https://platform-api2.max.ru"
    max_webhook_base_url: str = "https://your-domain.example"
    # Корень НУЦ Минцифры: им подписан platform-api2.max.ru.
    max_ca_bundle: str = "certs/russian_trusted_root_ca.pem"
    # Общий бот для портала: регистрация и вход по MAX user_id.
    # Если токен не задан — работает только режим «свой бот у пользователя»
    # (max_bots + PUT /settings/max).
    max_bot_token: str = ""
    max_webhook_secret: str = ""
    # Срок жизни ссылки-входа из бота на портал (7 дней).
    portal_link_expire_minutes: int = 10080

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

    @field_validator("max_webhook_secret")
    @classmethod
    def validate_max_webhook_secret(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return value
        # Ограничение MAX API для secret в POST /subscriptions.
        if not re.fullmatch(r"[A-Za-z0-9_-]{5,256}", value):
            raise ValueError(
                "MAX_WEBHOOK_SECRET must be 5-256 characters from [A-Za-z0-9_-]"
            )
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
