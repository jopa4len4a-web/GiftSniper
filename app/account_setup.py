import asyncio
import os
import sys
from pathlib import Path

import qrcode
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import SessionPasswordNeededError

from app.config import config
from app.session_store import load_session, save_session


def _print_login_qr(url: str) -> None:
    qr = qrcode.QRCode(border=2)
    qr.add_data(url)
    qr.make(fit=True)
    print("
Открой Telegram на ДРУГОМ устройстве:", flush=True)
    print("Настройки → Устройства → Подключить устройство.", flush=True)
    print("Отсканируй QR-код ниже. Не пересылай его другим людям.
", flush=True)
    qr.print_ascii(out=sys.stdout, invert=True)
    print("
QR-код действует ограниченное время. При истечении запусти команду повторно.
", flush=True)


async def main():
    if not config.tg_api_id or not config.tg_api_hash:
        raise SystemExit("Сначала задай TG_API_ID и TG_API_HASH в переменных BotHost.")

    if len(config.tg_session_encryption_key) != 64:
        raise SystemExit(
            "Задай TG_SESSION_ENCRYPTION_KEY: 64 hex-символа (32 байта). "
            "Храни ключ отдельно от каталога data и не публикуй его."
        )
    session = load_session() if Path(config.tg_session_path + ".enc").is_file() else StringSession()\n    client = TelegramClient(session, config.tg_api_id, config.tg_api_hash)
    await client.connect()
    try:
        if await client.is_user_authorized():
            me = await client.get_me()
            path = save_session(client.session)
            print(f"Аккаунт уже подключён: @{me.username or 'без username'} (ID {me.id}).")
            print(f"Зашифрованная сессия сохранена: {path}")
            return

        login = await client.qr_login()
        _print_login_qr(login.url)
        try:
            await login.wait(timeout=120)
        except SessionPasswordNeededError:
            password = os.getenv("TG_2FA_PASSWORD", "")
            if not password:
                raise SystemExit(
                    "Telegram подтвердил QR, но для аккаунта включена 2FA. "
                    "Задай TG_2FA_PASSWORD как временную защищённую переменную BotHost, "
                    "повтори вход и удали эту переменную сразу после успешной авторизации. "
                    "Не отправляй пароль в чат и не добавляй его в .env или Git."
                )
            await client.sign_in(password=password)

        me = await client.get_me()
        path = save_session(client.session)
        print(f"Сессия создана для @{me.username or 'без username'} (ID {me.id}).")
        print(f"Зашифрованная сессия сохранена: {path}")
        print("Не отправляй файл .session, QR-код или пароль никому.")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (asyncio.TimeoutError, TimeoutError):
        raise SystemExit("Время ожидания QR-входа истекло. Запусти команду повторно.")
