import asyncio
import os
import sys
from pathlib import Path

import qrcode
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.sessions import StringSession

from app.config import config
from app.session_store import load_session, save_session


def _print_login_qr(url: str) -> None:
    qr = qrcode.QRCode(border=2)
    qr.add_data(url)
    qr.make(fit=True)
    print("\\nОткрой Telegram на ДРУГОМ устройстве:", flush=True)
    print("Настройки → Устройства → Подключить устройство.", flush=True)
    print("Отсканируй QR-код ниже. Не пересылай его другим людям.\\n", flush=True)
    qr.print_ascii(out=sys.stdout, invert=True)
    print("\\nQR-код действует ограниченное время. При истечении запусти команду повторно.\\n", flush=True)


async def main():
    if not config.tg_api_id or not config.tg_api_hash:
        raise SystemExit("Сначала задай TG_API_ID и TG_API_HASH в переменных BotHost.")
    if len(config.tg_session_encryption_key) != 64:
        raise SystemExit(
            "Задай TG_SESSION_ENCRYPTION_KEY: 64 hex-символа (32 байта). "
            "Храни ключ отдельно от каталога data и не публикуй его."
        )

    encrypted_path = Path(config.tg_session_path + ".enc")
    session = load_session() if encrypted_path.is_file() else StringSession()
    client = TelegramClient(session, config.tg_api_id, config.tg_api_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            login = await client.qr_login()
            _print_login_qr(login.url)
            try:
                await login.wait(timeout=120)
            except SessionPasswordNeededError:
                password = os.getenv("TG_2FA_PASSWORD", "")
                if not password:
                    raise SystemExit(
                        "Для аккаунта включена 2FA. Добавь пароль как временную "
                        "защищённую переменную TG_2FA_PASSWORD в BotHost, затем повтори вход. "
                        "Удали переменную сразу после успешной авторизации."
                    )
                await client.sign_in(password=password)

        me = await client.get_me()
        path = save_session(client.session)
        print(f"Сессия сохранена в зашифрованном виде для @{me.username or 'без username'} (ID {me.id}).")
        print(f"Файл: {path}")
        print("Не отправляй QR-код, пароль или файлы сессии другим людям.")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (asyncio.TimeoutError, TimeoutError):
        raise SystemExit("Время ожидания QR-входа истекло. Запусти команду повторно.")
