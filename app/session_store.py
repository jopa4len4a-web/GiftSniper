import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from telethon.sessions import StringSession

from app.config import config

_MAGIC = b'GSN1'

def _key() -> bytes:
    raw = config.tg_session_encryption_key
    if len(raw) != 64:
        raise RuntimeError('TG_SESSION_ENCRYPTION_KEY должен содержать 64 hex-символа.')
    try:
        return bytes.fromhex(raw)
    except ValueError as exc:
        raise RuntimeError('TG_SESSION_ENCRYPTION_KEY должен быть hex-строкой.') from exc

def encrypted_session_path() -> Path:
    return Path(config.tg_session_path + '.enc')

def save_session(session: StringSession) -> Path:
    path = encrypted_session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    nonce = secrets.token_bytes(12)
    payload = AESGCM(_key()).encrypt(nonce, session.save().encode('utf-8'), _MAGIC)
    temp = path.with_suffix(path.suffix + '.tmp')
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
    path = encrypted_session_path()
    if not path.is_file():
        raise RuntimeError('Зашифрованная сессия не найдена. Запусти python -m app.account_setup.')
    raw = path.read_bytes()
    if len(raw) < 32 or raw[:4] != _MAGIC:
        raise RuntimeError('Файл сессии повреждён или имеет неизвестный формат.')
    try:
        clear = AESGCM(_key()).decrypt(raw[4:16], raw[16:], _MAGIC)
        return StringSession(clear.decode('utf-8'))
    except Exception as exc:
        raise RuntimeError('Не удалось расшифровать сессию. Проверь ключ; не удаляй старый файл.') from exc
