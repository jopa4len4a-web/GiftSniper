import base64
import binascii
import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from telethon.sessions import StringSession

from app.config import config

_MAGIC = b"GSN1"
_KEY_ERROR = (
    "SESSION_ENC_KEY (TG_SESSION_ENCRYPTION_KEY) должен быть 32 байтами: "
    "64 hex-символа или base64."
)


def _key() -> bytes:
    raw = (config.tg_session_encryption_key or "").strip()
    if not raw:
        raise RuntimeError("Не задан SESSION_ENC_KEY. " + _KEY_ERROR)
    if len(raw) == 64:
        try:
            return bytes.fromhex(raw)
        except ValueError:
            pass
    padded = raw + "=" * (-len(raw) % 4)
    for decoder in (
        lambda v: base64.b64decode(v, validate=True),
        lambda v: base64.urlsafe_b64decode(v),
    ):
        try:
            key = decoder(padded)
        except (binascii.Error, ValueError):
            continue
        if len(key) == 32:
            return key
    raise RuntimeError(_KEY_ERROR)


def ensure_key() -> None:
    """Raise RuntimeError early if the encryption key is missing or malformed."""
    _key()


def encrypted_session_path() -> Path:
    return Path(config.tg_session_path + ".enc")


def session_exists() -> bool:
    return encrypted_session_path().is_file() or bool(
        (os.getenv("TG_SESSION_STRING") or "").strip()
    )


def delete_session() -> bool:
    """Remove the encrypted session file (and bootstrap env value for this process)."""
    path = encrypted_session_path()
    removed = False
    for candidate in (path, path.with_suffix(path.suffix + ".tmp")):
        try:
            candidate.unlink()
            removed = True
        except FileNotFoundError:
            pass
    os.environ.pop("TG_SESSION_STRING", None)
    return removed


def save_session(session: StringSession) -> Path:
    path = encrypted_session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    nonce = secrets.token_bytes(12)
    payload = AESGCM(_key()).encrypt(
        nonce, session.save().encode("utf-8"), _MAGIC
    )
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_bytes(_MAGIC + nonce + payload)
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    temp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def load_session() -> StringSession:
    # An explicitly supplied bootstrap value takes precedence, allowing the
    # owner to rotate an existing encrypted session without deleting files.
    raw_session = (os.getenv("TG_SESSION_STRING") or "").strip()
    if raw_session:
        try:
            session = StringSession(raw_session)
        except Exception as exc:
            raise RuntimeError(
                "TG_SESSION_STRING имеет неверный формат. "
                "Создай новую строку через локальный Termux-генератор."
            ) from exc
        if session.auth_key is None:
            raise RuntimeError(
                "TG_SESSION_STRING не содержит авторизованного ключа. "
                "Создай новую строку через локальный Termux-генератор."
            )
        return session

    path = encrypted_session_path()
    if path.is_file():
        raw = path.read_bytes()
        if len(raw) < 32 or raw[:4] != _MAGIC:
            raise RuntimeError(
                "Файл сессии повреждён или имеет неизвестный формат."
            )
        try:
            clear = AESGCM(_key()).decrypt(raw[4:16], raw[16:], _MAGIC)
            return StringSession(clear.decode("utf-8"))
        except Exception as exc:
            raise RuntimeError(
                "Не удалось расшифровать сессию. Проверь ключ; "
                "не удаляй старый файл."
            ) from exc

    raise RuntimeError(
        "MTProto-сессия не найдена. Подключи Marketplace через меню бота "
        "(команда /connect) или добавь TG_SESSION_STRING в секретные "
        "переменные BotHost."
    )
