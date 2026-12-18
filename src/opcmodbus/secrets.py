"""Шифрование секретов конфигурации (пароль OPC UA) средствами Windows DPAPI.

Используется машинный контекст (CRYPTPROTECT_LOCAL_MACHINE): пароль, сохранённый
из веб-интерфейса или консольного режима под учётной записью администратора,
должен расшифровываться и службой Windows, работающей под LocalSystem. Файл
config.json при этом не содержит открытого текста пароля.
"""

from __future__ import annotations

import base64
import logging

log = logging.getLogger(__name__)

_DPAPI_PREFIX = "dpapi:"
_PLAIN_PREFIX = "plain:"  # запасной вариант для не-Windows окружений (тесты, разработка)
_CRYPTPROTECT_LOCAL_MACHINE = 0x4


def dpapi_available() -> bool:
    try:
        import win32crypt  # noqa: F401

        return True
    except Exception:
        return False


def protect(text: str) -> str:
    """Зашифровать строку. Возвращает токен для хранения в config.json."""
    if not text:
        return ""
    if dpapi_available():
        import win32crypt

        blob = win32crypt.CryptProtectData(
            text.encode("utf-8"),
            "opcmodbus",
            None,
            None,
            None,
            _CRYPTPROTECT_LOCAL_MACHINE,
        )
        return _DPAPI_PREFIX + base64.b64encode(blob).decode("ascii")
    return _PLAIN_PREFIX + base64.b64encode(text.encode("utf-8")).decode("ascii")


def unprotect(token: str) -> str:
    """Расшифровать токен. При ошибке возвращает пустую строку и пишет в лог."""
    if not token:
        return ""
    try:
        if token.startswith(_DPAPI_PREFIX):
            import win32crypt

            blob = base64.b64decode(token[len(_DPAPI_PREFIX) :])
            _desc, data = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
            return data.decode("utf-8")
        if token.startswith(_PLAIN_PREFIX):
            return base64.b64decode(token[len(_PLAIN_PREFIX) :]).decode("utf-8")
    except Exception as exc:  # неверный токен, другой пользователь/машина
        log.warning("Не удалось расшифровать пароль из конфигурации: %s", exc)
        return ""
    log.warning("Неизвестный формат зашифрованного пароля")
    return ""
