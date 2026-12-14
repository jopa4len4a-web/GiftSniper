"""Legacy BotHost-console setup entry point.

MTProto bootstrap is now generated locally with tools/termux_session.py and
provided to the service as TG_SESSION_STRING. This module intentionally does
not prompt for Telegram login credentials.
"""


def main() -> None:
    raise SystemExit(
        "Этот способ настройки больше не используется. "
        "Сгенерируй StringSession локально: tools/termux_session.py, "
        "затем добавь её в секретную переменную TG_SESSION_STRING в BotHost."
    )


if __name__ == "__main__":
    main()
