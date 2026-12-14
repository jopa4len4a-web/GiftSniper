import asyncio
from getpass import getpass

from telethon import TelegramClient
from telethon.errors import (
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession

from app.config import config
from app.session_store import load_session, save_session


async def main():
    if not config.tg_api_id or not config.tg_api_hash:
        raise SystemExit("Сначала задай TG_API_ID и TG_API_HASH в переменных BotHost.")
    if len(config.tg_session_encryption_key) != 64:
        raise SystemExit(
            "Задай TG_SESSION_ENCRYPTION_KEY: 64 hex-символа (32 байта). "
            "Храни ключ отдельно от каталога data и не публикуй его."
        )

    from pathlib import Path

    encrypted_path = Path(config.tg_session_path + ".enc")
    session = load_session() if encrypted_path.is_file() else StringSession()
    client = TelegramClient(session, config.tg_api_id, config.tg_api_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            phone = input("Номер Telegram в международном формате: ").strip()
            if not phone:
                raise SystemExit("Номер телефона не указан.")

            sent = await client.send_code_request(phone)
            code = getpass("Код входа из Telegram (ввод скрыт): ").strip()
            if not code:
                raise SystemExit("Код не указан.")

            try:
                await client.sign_in(
                    phone=phone,
                    code=code,
                    phone_code_hash=sent.phone_code_hash,
                )
            except SessionPasswordNeededError:
                raise SystemExit(
                    "Этот аккаунт не поддерживается: включена двухэтапная "
                    "аутентификация (2FA). Пароль не запрашивался и не сохранялся."
                )
            except PhoneCodeInvalidError:
                raise SystemExit("Telegram отклонил код входа. Запусти настройку заново.")
            except PhoneCodeExpiredError:
                raise SystemExit("Код входа истёк. Запусти настройку заново.")

        me = await client.get_me()
        path = save_session(client.session)
        print(
            f"MTProto-сессия сохранена зашифрованной для "
            f"@{me.username or 'без username'} (ID {me.id})."
        )
        print(f"Файл: {path}")
        print("Код входа не сохранялся. Не передавай файл сессии и ключ шифрования.")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
