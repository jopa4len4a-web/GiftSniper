import asyncio
import os
import sys
from pathlib import Path

import qrcode
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError

from app.config import config


def _print_login_qr(url: str) -> None:
    qr = qrcode.QRCode(border=2)
    qr.add_data(url)
    qr.make(fit=True)
    print("\nОткрой Telegram на ДРУГОМ устройстве:", flush=True)
    print("Настройки → Устройства → Подключить устройство.", flush=True)
    print("Отсканируй QR-код ниже. Не пересылай его другим людям.\n", flush=True)
    qr.print_ascii(out=sys.stdout, invert=True)
    print("\nQR-код действует ограниченное время. При истечении запусти команду повторно.\n", flush=True)


async def main():
    if not config.tg_api_id or not config.tg_api_hash:
        raise SystemExit("Сначала задай TG_API_ID и TG_API_HASH в переменных BotHost.")

    session_path = Path(config.tg_session_path)
    session_path.parent.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(session_path), config.tg_api_id, config.tg_api_hash)
    await client.connect()
    try:
        if await client.is_user_authorized():
            me = await client.get_me()
            print(f"Аккаунт уже подключён: @{me.username or 'без username'} (ID {me.id})")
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
        print(f"Сессия создана для @{me.username or 'без username'} (ID {me.id}).")
        print(f"Файл сессии сохранён: {session_path}")
        print("Сохрани каталог сессии в постоянном хранилище BotHost.")
        print("Не отправляй файл .session, QR-код или пароль никому.")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (asyncio.TimeoutError, TimeoutError):
        raise SystemExit("Время ожидания QR-входа истекло. Запусти команду повторно.")
