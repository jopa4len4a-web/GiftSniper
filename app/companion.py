import argparse
import asyncio
from getpass import getpass
from pathlib import Path

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError

from app.config import config


async def run(bot_username: str, token: str):
    if not config.tg_api_id or not config.tg_api_hash:
        raise SystemExit("Задай TG_API_ID и TG_API_HASH в локальном .env. BOT_TOKEN не нужен.")
    session_dir = Path.home() / ".giftsniper"
    session_dir.mkdir(parents=True, exist_ok=True)
    session_path = session_dir / "telegram"
    client = TelegramClient(str(session_path), config.tg_api_id, config.tg_api_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            phone = input("Номер собственного Telegram-аккаунта: ").strip()
            await client.send_code_request(phone)
            code = await asyncio.to_thread(getpass, "Код Telegram (ввод скрыт): ")
            try:
                await client.sign_in(phone=phone, code=code.strip())
            except SessionPasswordNeededError:
                password = await asyncio.to_thread(getpass, "Пароль двухэтапной проверки: ")
                await client.sign_in(password=password)
        me = await client.get_me()
        print(f"Локально авторизован Telegram ID {me.id}.")
        print("Отправляю боту только одноразовое подтверждение; сессия не передаётся.")
        await client.send_message(bot_username, f"/link_confirm {token}")
        print(f"Подтверждение отправлено. Локальная сессия: {session_path}.session")
        print("Не отправляй этот файл, его содержимое или коды входа никому.")
    finally:
        await client.disconnect()


def main():
    parser = argparse.ArgumentParser(description="GiftSniper local account linker")
    parser.add_argument("--bot", required=True, help="Username бота, например @GiftSniperBot")
    parser.add_argument("--token", required=True, help="Одноразовый код из /link")
    args = parser.parse_args()
    asyncio.run(run(args.bot, args.token))


if __name__ == "__main__":
    main()
