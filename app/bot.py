import asyncio
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from app.config import config
from app.db import Database
from app.market import analyze

db = Database(config.db_path)
dp = Dispatcher()
monitor_enabled = False
monitor_task = None

def keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Floor по группам", callback_data="floors"),
         InlineKeyboardButton(text="Статистика", callback_data="stats")],
        [InlineKeyboardButton(text="Включить мониторинг", callback_data="enable"),
         InlineKeyboardButton(text="Остановить", callback_data="disable")],
        [InlineKeyboardButton(text="Сканировать сейчас", callback_data="scan"),
         InlineKeyboardButton(text="История", callback_data="history")]
    ])

def is_admin(user_id: int) -> bool:
    return bool(config.admin_id) and user_id == config.admin_id

async def guard(message: Message) -> bool:
    if not is_admin(message.from_user.id):
        await message.answer("Нет доступа.")
        return False
    return True

async def scan_and_report(bot: Bot, chat_id: int):
    listings = await db.all_active()
    threshold = float(await db.get_setting("threshold", config.default_threshold))
    floors, deals = analyze(listings, threshold)
    await db.record_scan(len(listings), len(floors))
    lines = [f"Скан завершён. Объявлений: {len(listings)}; групп: {len(floors)}."]
    if floors:
        lines.append("\nFloor по точным комбинациям:")
        for (model, background, symbol), floor in sorted(floors.items()):
            lines.append(f"• {model} / {background} / {symbol}: {floor:g}")
    else:
        lines.append("Пока нет объявлений. Добавь данные командой /add.")
    if deals:
        lines.append("\nВозможные отклонения от цены сравнения:")
        for row, reference, discount in deals:
            fresh = await db.add_alert_once(row["id"], reference, discount)
            if fresh:
                lines.append(
                    f"\n{row['model']} / {row['background']} / {row['symbol']}"
                    f"\nЦена: {row['price']:g}; сравнение: {reference:g}; ниже на {discount:.1f}%"
                    f"\n{row['url']}"
                )
    else:
        lines.append("\nСильных отклонений по текущим снимкам не найдено.")
    lines.append("\nВажно: это локальная база снимков, не подтверждённый live Floor Telegram Marketplace.")
    await bot.send_message(chat_id, "\n".join(lines), disable_web_page_preview=True)

async def monitor_loop(bot: Bot, chat_id: int):
    global monitor_enabled
    while monitor_enabled:
        try:
            await scan_and_report(bot, chat_id)
        except Exception as exc:
            await bot.send_message(chat_id, f"Ошибка сканирования: {type(exc).__name__}")
        await asyncio.sleep(max(30, config.scan_interval))

@dp.message(CommandStart())
async def start(message: Message):
    if not await guard(message): return
    threshold = await db.get_setting("threshold", config.default_threshold)
    await message.answer(
        "GiftSniper\n\n"
        "Мониторинг публичных данных и локальных снимков. Реальные покупки и операции со Stars не выполняются.\n"
        f"Порог: {threshold}%\n\n"
        "Добавить объявление:\n/add модель|фон|символ|цена|ссылка\n"
        "Пример:\n/add Onyx|Midnight|Star|850|https://t.me/example",
        reply_markup=keyboard()
    )

@dp.message(Command("status"))
async def status(message: Message):
    if not await guard(message): return
    stats = await db.stats()
    await message.answer(
        f"Мониторинг: {'включён' if monitor_enabled else 'выключен'}\n"
        f"Активных объявлений: {stats['listings']}\n"
        f"Уведомлений: {stats['alerts']}\nСканирований: {stats['scans']}\n"
        "Источник: ручные снимки; live-поставщик ещё не подключён."
    )

@dp.message(Command("threshold"))
async def threshold(message: Message):
    if not await guard(message): return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer("Формат: /threshold 10")
        return
    try:
        value = float(parts[1].replace(",", "."))
        if not 0 <= value <= 90: raise ValueError
    except ValueError:
        await message.answer("Укажи число от 0 до 90.")
        return
    await db.set_setting("threshold", value)
    await message.answer(f"Порог установлен: {value:g}%")

@dp.message(Command("add"))
async def add_listing(message: Message):
    if not await guard(message): return
    parts = [x.strip() for x in (message.text or "").partition(" ")[2].split("|")]
    if len(parts) != 5:
        await message.answer("Формат: /add модель|фон|символ|цена|ссылка")
        return
    model, background, symbol, price, url = parts
    try:
        price_value = float(price.replace(",", "."))
        if price_value <= 0 or not url.startswith(("https://", "http://")):
            raise ValueError
    except ValueError:
        await message.answer("Цена должна быть больше нуля, ссылка — http(s).")
        return
    await db.add_listing(model, background, symbol, price_value, url)
    await message.answer("Объявление сохранено. Повторная ссылка обновлена.")

@dp.message(Command("remove"))
async def remove_listing(message: Message):
    if not await guard(message): return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Формат: /remove ID. ID можно посмотреть командой /list.")
        return
    ok = await db.deactivate(int(parts[1]))
    await message.answer("Объявление отключено." if ok else "ID не найден.")

@dp.message(Command("list"))
async def list_listings(message: Message):
    if not await guard(message): return
    rows = await db.all_active()
    if not rows:
        await message.answer("База объявлений пуста.")
        return
    lines = ["Объявления (ID | модель / фон / символ | цена):"]
    for row in rows[:40]:
        lines.append(f"{row['id']} | {row['model']} / {row['background']} / {row['symbol']} | {row['price']:g}")
    await message.answer("\n".join(lines))

@dp.message(Command("scan"))
async def scan(message: Message, bot: Bot):
    if not await guard(message): return
    await scan_and_report(bot, message.chat.id)

@dp.message(Command("history"))
async def history(message: Message):
    if not await guard(message): return
    rows = await db.history()
    if not rows:
        await message.answer("История уведомлений пуста.")
        return
    lines = ["Последние уведомления:"]
    for row in rows:
        lines.append(
            f"#{row['id']} {row['model']} / {row['background']} / {row['symbol']}"
            f"\nЦена {row['price']:g}; сравнение {row['reference_floor']:g}; -{row['discount_percent']:.1f}%"
            f"\n{row['url']}"
        )
    await message.answer("\n\n".join(lines), disable_web_page_preview=True)

@dp.callback_query(F.data.in_({"enable", "disable", "scan", "floors", "history", "stats"}))
async def callbacks(call: CallbackQuery, bot: Bot):
    global monitor_enabled, monitor_task
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return
    if call.data == "enable":
        if not monitor_enabled:
            monitor_enabled = True
            monitor_task = asyncio.create_task(monitor_loop(bot, call.message.chat.id))
        await call.message.answer("Мониторинг включён. Сканирование локальной базы по расписанию.")
    elif call.data == "disable":
        monitor_enabled = False
        if monitor_task:
            monitor_task.cancel()
            monitor_task = None
        await call.message.answer("Мониторинг остановлен.")
    elif call.data == "scan":
        await scan_and_report(bot, call.message.chat.id)
    elif call.data == "floors":
        listings = await db.all_active()
        floors, _ = analyze(listings, 0)
        if not floors:
            await call.message.answer("Нет данных. Добавь объявления через /add.")
        else:
            text = "\n".join(f"{m} / {b} / {s}: {v:g}" for (m,b,s),v in sorted(floors.items()))
            await call.message.answer("Локальный Floor:\n" + text)
    elif call.data == "history":
        rows = await db.history()
        await call.message.answer("История пуста." if not rows else "\n".join(
            f"{r['model']} — {r['price']:g}; сравнение {r['reference_floor']:g}" for r in rows))
    elif call.data == "stats":
        stats = await db.stats()
        await call.message.answer(
            f"Объявлений: {stats['listings']}\nУведомлений: {stats['alerts']}\nСканирований: {stats['scans']}"
        )
    await call.answer()

async def main():
    if not config.bot_token or not config.admin_id:
        raise RuntimeError("Заполни BOT_TOKEN и ADMIN_ID в .env")
    await db.init()
    bot = Bot(config.bot_token)
    try:
        await dp.start_polling(bot)
    finally:
        global monitor_enabled
        monitor_enabled = False
        await bot.session.close()
