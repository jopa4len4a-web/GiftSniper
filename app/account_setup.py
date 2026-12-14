import asyncio
from getpass import getpass
from pathlib import Path

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError

from app.config import config


async def main():
    if not config.tg_api_id or not config.tg_api_hash:
        raise SystemExit("Сначала задай TG_API_ID и TG_API_HASH.")
    session_path = Path(config.tg_session_path)
    session_path.parent.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(session_path), config.tg_api_id, config.tg_api_hash)
    await client.connect()
    try:
        if await client.is_user_authorized():
            me = await client.get_me()
            print(f"Аккаунт уже подключён: @{me.username or 'без username'} (ID {me.id})")
            return
        phone = input("Номер собственного Telegram-аккаунта: ").strip()
        await client.send_code_request(phone)
        code = await asyncio.to_thread(getpass, "Код Telegram (ввод скрыт): ")
        try:
            await client.sign_in(phone=phone, code=code.strip())
        except SessionPasswordNeededError:
            password = await asyncio.to_thread(
                getpass, "Пароль двухэтапной проверки (ввод скрыт): "
            )
            await client.sign_in(password=password)
        me = await client.get_me()
        print(f"Сессия создана для @{me.username or 'без username'} (ID {me.id}).")
        print(f"Файл сессии: {session_path}")
        print("Не отправляй этот файл, его содержимое или коды входа никому.")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
