import ssl
from pathlib import Path

import certifi

from config import settings

_PROJECT_ROOT = Path(__file__).resolve().parent.parent


def build_ssl_context() -> ssl.SSLContext:
    """SSL-контекст с публичными CA и корнем НУЦ Минцифры.

    platform-api2.max.ru отдаёт сертификат, выпущенный НУЦ Минцифры;
    его нет в стандартном certifi. Без дополнительного корня httpx
    падает с CERTIFICATE_VERIFY_FAILED. Публичные CA при этом
    сохраняются — GigaChat/STT продолжают проверяться как обычно.
    """
    context = ssl.create_default_context(cafile=certifi.where())
    ca_bundle = settings.max_ca_bundle
    if not ca_bundle:
        return context
    path = Path(ca_bundle)
    if not path.is_absolute():
        path = _PROJECT_ROOT / path
    if path.is_file():
        context.load_verify_locations(cafile=str(path))
    return context
