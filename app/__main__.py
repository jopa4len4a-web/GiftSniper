import asyncio

from app import live_bot, mp_integration


async def run():
    mp_integration.install(live_bot)
    try:
        await live_bot.main()
    finally:
        await mp_integration.shutdown()


if __name__ == "__main__":
    asyncio.run(run())
