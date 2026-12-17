from cryptography.fernet import Fernet

from config import settings


def _fernet() -> Fernet:
    # Ключ берётся из настроек при каждом вызове, чтобы тесты могли
    # подставить тестовый FERNET_KEY через фикстуру.
    return Fernet(settings.fernet_key.encode())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()
