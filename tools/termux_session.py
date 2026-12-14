import asyncio
from getpass import getpass

from telethon import TelegramClient
from telethon.errors import (
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession


async def main() -> None:
    print("Локальная генерация MTProto StringSession для собственного аккаунта.")
    print("Сессию нельзя отправлять другим людям или публиковать.\n")

    api_id_raw = input("TG_API_ID: ").strip()
    if not api_id_raw.isdigit():
        raise SystemExit("TG_API_ID должен быть числом.")
    api_hash = getpass("TG_API_HASH (ввод скрыт): ").strip()
    phone = input("Номер Telegram в международном формате: ").strip()

    if not api_hash or not phone:
        raise SystemExit("TG_API_HASH и номер телефона обязательны.")

    client = TelegramClient(StringSession(), int(api_id_raw), api_hash)
    await client.connect()
    try:
        sent = await client.send_code_request(phone)
        code = getpass("Код из официального приложения Telegram (ввод скрыт): ").strip()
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
                "Аккаунты с включённой 2FA этим генератором не поддерживаются. "
                "Пароль 2FA не запрашивался."
            )
        except PhoneCodeInvalidError:
            raise SystemExit("Telegram отклонил код. Запусти генератор заново.")
        except PhoneCodeExpiredError:
            raise SystemExit("Код истёк. Запусти генератор заново.")

        if not await client.is_user_authorized():
            raise SystemExit("Telegram не подтвердил авторизацию.")

        me = await client.get_me()
        session_string = client.session.save()
        print("\nАвторизация успешна.")
        print(f"Аккаунт: @{me.username or 'без username'}")
        print("\nСкопируй строку ниже напрямую в секретную переменную BotHost")
        print("TG_SESSION_STRING. Не отправляй её в чаты и не добавляй в Git.\n")
        print("----- TG_SESSION_STRING BEGIN -----")
        print(session_string)
        print("----- TG_SESSION_STRING END -----")
        print("\nПосле первого успешного запуска GiftSniper зашифрует сессию")
        print("в постоянное хранилище. Затем удали TG_SESSION_STRING из панели BotHost.")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
