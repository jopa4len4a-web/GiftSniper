import asyncio
from getpass import getpass
from pathlib import Path

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError


async def main():
    print("GiftSniper — локальное подключение Telegram")
    print("Все данные авторизации вводятся только здесь, на телефоне.")
    try:
        api_id = int(input("Telegram API ID: ").strip())
    except ValueError:
        raise SystemExit("API ID должен быть числом.")
    api_hash = getpass("Telegram API Hash (ввод скрыт): ").strip()
    bot_username = input("Username бота (например @GiftSniperBot): ").strip()
    token = getpass("Одноразовый код из /link (ввод скрыт): ").strip()

    if not api_hash or not bot_username or not token:
        raise SystemExit("Не все поля заполнены.")
    if not bot_username.startswith("@"):
        bot_username = "@" + bot_username

    session_dir = Path.home() / ".giftsniper"
    session_dir.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(session_dir / "telegram"), api_id, api_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            phone = input("Номер собственного Telegram-аккаунта: ").strip()
            await client.send_code_request(phone)
            code = getpass("Код Telegram (ввод скрыт): ").strip()
            try:
                await client.sign_in(phone=phone, code=code)
            except SessionPasswordNeededError:
                password = getpass("Пароль двухэтапной проверки (ввод скрыт): ")
                await client.sign_in(password=password)

        me = await client.get_me()
        print(f"Локально авторизован аккаунт ID {me.id}.")
        await client.send_message(bot_username, f"/link_confirm {token}")
        print("Подтверждение отправлено боту.")
        print(f"Сессия сохранена только на этом телефоне: {session_dir / 'telegram.session'}")
        print("Не передавай этот файл, API Hash, коды или пароль другим людям.")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
