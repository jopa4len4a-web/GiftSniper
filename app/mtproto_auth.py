"""MTProto (Telethon) authorization state machine for the Marketplace account.

The flow is independent of aiogram so it can be unit-tested with fake clients.
SECURITY: login codes and 2FA passwords are never logged and never stored; only
the resulting StringSession is persisted, encrypted (see app.session_store).
"""
import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass
from enum import Enum

from telethon import TelegramClient
from telethon.errors import (
    ApiIdInvalidError,
    AuthKeyUnregisteredError,
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    SessionExpiredError,
    SessionPasswordNeededError,
    SessionRevokedError,
    UserDeactivatedBanError,
    UserDeactivatedError,
)
from telethon.sessions import StringSession

from app import session_store
from app.config import config

log = logging.getLogger("giftsniper.mtproto_auth")

NET_TIMEOUT = 30
FLOW_TTL = 300
MAX_ATTEMPTS = 3


class AuthState(str, Enum):
    IDLE = "idle"
    WAIT_CODE = "wait_code"
    WAIT_PASSWORD = "wait_password"


@dataclass
class AuthResult:
    ok: bool
    state: AuthState
    message: str
    done: bool = False
    already: bool = False


@dataclass
class SessionStatus:
    exists: bool
    authorized: bool | None = None
    error: str | None = None


def explain_error(exc: BaseException) -> str:
    """Short, secret-free description: error type plus a one-line explanation."""
    name = type(exc).__name__
    if isinstance(exc, FloodWaitError):
        return f"{name}: Telegram ограничил запросы, подожди {exc.seconds} с."
    if isinstance(exc, PhoneNumberInvalidError):
        return f"{name}: TG_PHONE указан неверно (нужен формат +79991234567)."
    if isinstance(exc, ApiIdInvalidError):
        return f"{name}: TG_API_ID/TG_API_HASH неверны."
    if isinstance(exc, (
        AuthKeyUnregisteredError, SessionRevokedError, SessionExpiredError,
        UserDeactivatedError, UserDeactivatedBanError,
    )):
        return f"{name}: сессия больше не действует — выбери «Заменить сессию»."
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError)):
        return f"{name}: нет связи с Telegram, попробуй позже."
    if isinstance(exc, RuntimeError):
        return f"{name}: {exc}"
    return f"{name}: непредвиденная ошибка."


def _new_client(session) -> TelegramClient:
    if not config.tg_api_id or not config.tg_api_hash:
        raise RuntimeError("Не заданы TG_API_ID и TG_API_HASH.")
    return TelegramClient(session, config.tg_api_id, config.tg_api_hash)


async def _safe_disconnect(client) -> None:
    if client is None:
        return
    try:
        await asyncio.wait_for(client.disconnect(), 10)
    except Exception:
        pass


async def check_session(client_factory=None) -> SessionStatus:
    """Connect with the stored session and report is_user_authorized()."""
    if not session_store.session_exists():
        return SessionStatus(False)
    client = None
    try:
        session = session_store.load_session()
        client = (client_factory or _new_client)(session)
        await asyncio.wait_for(client.connect(), NET_TIMEOUT)
        authorized = await asyncio.wait_for(client.is_user_authorized(), NET_TIMEOUT)
        return SessionStatus(True, bool(authorized))
    except Exception as exc:
        return SessionStatus(True, None, explain_error(exc))
    finally:
        await _safe_disconnect(client)


async def revoke_session(client_factory=None) -> tuple[bool, bool]:
    """log_out() on Telegram (best effort) and delete the encrypted session.

    Returns (server_logout_done, local_file_removed).
    """
    logged_out = False
    if session_store.session_exists():
        client = None
        try:
            session = session_store.load_session()
            client = (client_factory or _new_client)(session)
            await asyncio.wait_for(client.connect(), NET_TIMEOUT)
            if await asyncio.wait_for(client.is_user_authorized(), NET_TIMEOUT):
                logged_out = bool(await asyncio.wait_for(client.log_out(), NET_TIMEOUT))
        except Exception as exc:
            log.warning("log_out failed: %s", type(exc).__name__)
        finally:
            await _safe_disconnect(client)
    removed = session_store.delete_session()
    return logged_out, removed


class AuthFlow:
    """Owner-only login flow: send code -> (optional 2FA password) -> save session."""

    def __init__(self, owner_id: int, client_factory=None, saver=None,
                 clock=time.monotonic, ttl: int = FLOW_TTL, key_check=None):
        self.owner_id = int(owner_id)
        self._factory = client_factory or (lambda: _new_client(StringSession()))
        self._save = saver or session_store.save_session
        self._clock = clock
        self._ttl = ttl
        self._key_check = key_check or session_store.ensure_key
        self._locks: dict[int, asyncio.Lock] = {}
        self.state = AuthState.IDLE
        self._client = None
        self._phone: str | None = None
        self._hash: str | None = None
        self._attempts = 0
        self._started = 0.0

    # ---- helpers -------------------------------------------------------
    def _lock_for(self, user_id: int) -> asyncio.Lock:
        return self._locks.setdefault(user_id, asyncio.Lock())

    def _is_owner(self, user_id: int) -> bool:
        return self.owner_id > 0 and user_id == self.owner_id

    def _denied(self) -> AuthResult:
        return AuthResult(False, self.state, "Управлять сессией может только владелец.")

    def _expired(self) -> bool:
        return (
            self.state != AuthState.IDLE
            and self._clock() - self._started > self._ttl
        )

    def awaiting(self, user_id: int) -> bool:
        return (
            self._is_owner(user_id)
            and self.state in (AuthState.WAIT_CODE, AuthState.WAIT_PASSWORD)
            and not self._expired()
        )

    async def _drop(self) -> None:
        client, self._client = self._client, None
        self.state = AuthState.IDLE
        self._phone = self._hash = None
        self._attempts = 0
        await _safe_disconnect(client)

    async def close(self) -> None:
        await self._drop()

    async def cancel(self, user_id: int) -> AuthResult:
        if not self._is_owner(user_id):
            return self._denied()
        async with self._lock_for(user_id):
            await self._drop()
        return AuthResult(True, AuthState.IDLE, "Авторизация отменена.")

    async def _bad_attempt(self, text: str) -> AuthResult:
        self._attempts += 1
        if self._attempts >= MAX_ATTEMPTS:
            await self._drop()
            return AuthResult(False, AuthState.IDLE, text + " Слишком много попыток — начни заново.")
        left = MAX_ATTEMPTS - self._attempts
        return AuthResult(False, self.state, f"{text} Осталось попыток: {left}.")

    # ---- public API ----------------------------------------------------
    async def begin(self, user_id: int, phone: str, *, replace: bool = False,
                    checker=None) -> AuthResult:
        """Start auth unless a valid session already exists (and replace is False)."""
        if not self._is_owner(user_id):
            return self._denied()
        if not replace:
            status = await (checker or check_session)()
            if status.exists and status.authorized:
                return AuthResult(
                    True, self.state,
                    "Сессия уже валидна — повторная авторизация не нужна.",
                    already=True,
                )
        return await self.start(user_id, phone)

    async def start(self, user_id: int, phone: str) -> AuthResult:
        if not self._is_owner(user_id):
            return self._denied()
        lock = self._lock_for(user_id)
        if lock.locked():
            return AuthResult(False, self.state, "Авторизация уже выполняется — дождись ответа.")
        async with lock:
            await self._drop()
            if not phone:
                return AuthResult(False, AuthState.IDLE, "Не задан TG_PHONE (формат +79991234567).")
            try:
                self._key_check()
                client = self._factory()
                self._client = client
                await asyncio.wait_for(client.connect(), NET_TIMEOUT)
                sent = await asyncio.wait_for(client.send_code_request(phone), NET_TIMEOUT)
            except Exception as exc:
                message = explain_error(exc)
                await self._drop()
                return AuthResult(False, AuthState.IDLE, message)
            self._phone = phone
            self._hash = sent.phone_code_hash
            self._attempts = 0
            self._started = self._clock()
            self.state = AuthState.WAIT_CODE
            log.info("mtproto auth: code requested")
            return AuthResult(
                True, AuthState.WAIT_CODE,
                "Код отправлен в Telegram. Введи его ЦИФРАМИ ЧЕРЕЗ ПРОБЕЛ или дефис "
                "(например: 1 2 3 4 5) — если отправить код слитно, Telegram "
                "аннулирует его. Сообщение с кодом бот сразу удалит.",
            )

    async def submit_code(self, user_id: int, raw: str) -> AuthResult:
        if not self._is_owner(user_id):
            return self._denied()
        lock = self._lock_for(user_id)
        if lock.locked():
            return AuthResult(False, self.state, "Предыдущий ввод ещё обрабатывается.")
        async with lock:
            if self._expired():
                await self._drop()
            if self.state != AuthState.WAIT_CODE:
                return AuthResult(False, self.state, "Нет активного запроса кода. Нажми «Подключить Marketplace».")
            digits = re.sub(r"\D", "", raw or "")
            if not 5 <= len(digits) <= 6:
                return AuthResult(False, self.state, "Не похоже на код. Введи 5 цифр, например: 1 2 3 4 5.")
            try:
                await asyncio.wait_for(
                    self._client.sign_in(
                        phone=self._phone, code=digits, phone_code_hash=self._hash
                    ),
                    NET_TIMEOUT,
                )
            except SessionPasswordNeededError:
                self.state = AuthState.WAIT_PASSWORD
                self._attempts = 0
                return AuthResult(
                    True, AuthState.WAIT_PASSWORD,
                    "Включена двухфакторная защита. Отправь пароль 2FA "
                    "(сообщение будет удалено).",
                )
            except PhoneCodeInvalidError:
                return await self._bad_attempt("Неверный код.")
            except PhoneCodeExpiredError:
                await self._drop()
                return AuthResult(False, AuthState.IDLE, "Код истёк. Нажми «Подключить Marketplace», чтобы запросить новый.")
            except Exception as exc:
                message = explain_error(exc)
                await self._drop()
                return AuthResult(False, AuthState.IDLE, message)
            return await self._finish()

    async def submit_password(self, user_id: int, password: str) -> AuthResult:
        if not self._is_owner(user_id):
            return self._denied()
        lock = self._lock_for(user_id)
        if lock.locked():
            return AuthResult(False, self.state, "Предыдущий ввод ещё обрабатывается.")
        async with lock:
            if self._expired():
                await self._drop()
            if self.state != AuthState.WAIT_PASSWORD:
                return AuthResult(False, self.state, "Пароль сейчас не запрашивался.")
            if not password:
                return AuthResult(False, self.state, "Пустой пароль.")
            try:
                await asyncio.wait_for(self._client.sign_in(password=password), NET_TIMEOUT)
            except PasswordHashInvalidError:
                return await self._bad_attempt("Неверный пароль 2FA.")
            except Exception as exc:
                message = explain_error(exc)
                await self._drop()
                return AuthResult(False, AuthState.IDLE, message)
            return await self._finish()

    async def _finish(self) -> AuthResult:
        client = self._client
        env_note = bool((os.getenv("TG_SESSION_STRING") or "").strip())
        try:
            if not await asyncio.wait_for(client.is_user_authorized(), NET_TIMEOUT):
                await self._drop()
                return AuthResult(False, AuthState.IDLE, "Telegram не подтвердил вход. Попробуй заново.")
            self._save(client.session)
            os.environ.pop("TG_SESSION_STRING", None)
        except Exception as exc:
            message = explain_error(exc)
            await self._drop()
            return AuthResult(False, AuthState.IDLE, message)
        await self._drop()
        log.info("mtproto auth: session saved")
        text = "Готово: Marketplace подключён, сессия сохранена в зашифрованном виде."
        if env_note:
            text += " Удали TG_SESSION_STRING из переменных BotHost, иначе после перезапуска он заменит новую сессию."
        return AuthResult(True, AuthState.IDLE, text, done=True)
