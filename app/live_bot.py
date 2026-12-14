import asyncio
from contextlib import suppress
from pathlib import Path
from datetime import datetime, timezone
import json
import os
import secrets
import time

from app.text import split_message

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from app.config import config
from app.db import Database
from app.market import analyze
from app.marketplace import TelegramMarketplace

db = Database(config.db_path)
dp = Dispatcher()
monitor_tasks: dict[int, asyncio.Task] = {}
market_api_lock = asyncio.Lock()


def menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Marketplace: обновить", callback_data="market"),
         InlineKeyboardButton(text="Floor", callback_data="floor")],
        [InlineKeyboardButton(text="Каталог подарков", callback_data="catalog"),
         InlineKeyboardButton(text="Сессия Marketplace", callback_data="account")],
        [InlineKeyboardButton(text="Запустить мониторинг", callback_data="enable"),
         InlineKeyboardButton(text="Остановить", callback_data="disable")],
        [InlineKeyboardButton(text="История", callback_data="history"),
         InlineKeyboardButton(text="Статистика", callback_data="stats")],
        [InlineKeyboardButton(text="Очередь покупки", callback_data="queue"),
         InlineKeyboardButton(text="Баланс", callback_data="balance")],
        [InlineKeyboardButton(text="Настройки", callback_data="settings")],
    ])


def admin(user_id: int) -> bool:
    return bool(config.admin_id) and user_id == config.admin_id


async def allowed(message: Message) -> bool:
    if not message.from_user:
        await message.answer("Не удалось определить пользователя.")
        return False
    if admin(message.from_user.id):
        return True
    username = message.from_user.username
    if await db.has_access(message.from_user.id, username):
        return True
    await message.answer("Нет доступа. Попроси администратора выдать его.")
    return False


async def admin_only(message: Message) -> bool:
    if not message.from_user or not admin(message.from_user.id):
        await message.answer("Управлять доступом может только владелец.")
        return False
    return True


def clean_username(value: str) -> str:
    return value.strip().lstrip("@").lower()


async def send_long(bot: Bot, chat_id: int, value: str):
    for part in split_message(value, limit=3900):
        await bot.send_message(chat_id, part, disable_web_page_preview=True)


def price_check_keyboard(listing_id: int, shown_price: float):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Проверить цену сейчас",
            callback_data=f"pricecheck:{int(listing_id)}:{float(shown_price):g}",
        )
    ]])

def deal_keyboard(listing_id: int, shown_price: float):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="Поставить в очередь покупки",
            callback_data=f"buyqueue:{int(listing_id)}:{float(shown_price):g}",
        )],
        [InlineKeyboardButton(
            text="Проверить цену сейчас",
            callback_data=f"pricecheck:{int(listing_id)}:{float(shown_price):g}",
        )],
    ])


def manual_open_keyboard(url: str):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Открыть объявление в Telegram", url=url)
    ]])


async def sync_market(force: bool = True):
    # Serialize refreshes: simultaneous /market and /scan calls must not
    # overwrite each other's active snapshot.
    async with market_api_lock:
        overview = await db.market_overview()
        if not force and overview["last_market_sync"]:
            try:
                last_sync = datetime.fromisoformat(overview["last_market_sync"])
                age = (datetime.now(timezone.utc) - last_sync).total_seconds()
                if 0 <= age < max(60, config.market_interval):
                    return None, int(overview["market_listings"])
            except (TypeError, ValueError):
                pass
        collector = TelegramMarketplace()
        result = await collector.collect()
        if not result.catalog:
            raise RuntimeError(
                "Telegram вернул пустой каталог. Существующий снимок сохранён."
            )
        count = await db.sync_market_snapshot(result.catalog, result.listings)
        return result, count


async def show_market(bot: Bot, chat_id: int):
    result, count = await sync_market(force=True)
    overview = await db.market_overview()
    await send_long(
        bot, chat_id,
        "Marketplace обновлён из Telegram MTProto.\n"
        f"Типов подарков в каталоге: {overview['gift_types']}\n"
        f"Активных объявлений: {count}\n"
        f"Получено страниц: {result.pages}\n"
        "Режим: только чтение; платежи и покупки отключены."
    )


async def scan_and_report(bot: Bot, chat_id: int, quiet=False, user_id: int | None = None, force_refresh=True):
    result, count = await sync_market(force=force_refresh)
    overview = await db.market_overview()
    rows = await db.market_active()
    recipient_id = int(user_id if user_id is not None else chat_id)
    threshold = float(await db.get_user_setting(
        recipient_id, "threshold", config.default_threshold
    ))
    floors, deals = analyze(rows, threshold)
    if deals:
        verifier = TelegramMarketplace()
        async with market_api_lock:
            verified_ids = await verifier.verify_listings_current(
                [row for row, _reference, _discount in deals]
            )
        deals = [
            deal for deal in deals
            if int(deal[0]["id"]) in verified_ids
        ]
    await db.record_scan(len(rows), len(floors))
    lines = [
        f"Marketplace: {count} активных объявлений, {result.gift_types if result else overview['gift_types']} типов подарков." + (" (обновлено сейчас)." if result else " (использован свежий снимок)."),
        f"Floor-групп: {len(floors)}.",
    ]
    if floors:
        lines.append("\nFloor (модель / фон / символ):")
        for (gift_id, model, background, symbol), price in sorted(floors.items(), key=lambda item: (item[0][0] or 0, *item[0][1:])):
            lines.append(f"Gift ID {gift_id if gift_id is not None else 'unknown'} — {model} / {background} / {symbol}: {price:g} Stars")
    alerts = []
    for row, reference, discount in deals:
        await db.add_alert_once(row["id"], reference, discount)
        if await db.add_user_alert_once(recipient_id, row["id"], reference, discount):
            alerts.append((row, reference, discount))
    if alerts:
        lines.append(
            f"\nНовые ценовые отклонения: {len(alerts)}. "
            "Для каждого объявления доступна отдельная проверка текущей цены."
        )
    elif not quiet:
        lines.append("\nНовых ценовых отклонений нет.")

    # Watchlist targets are only promoted after an exact live Telegram price lookup.
    watch_rows = await db.purchase_watchlist(recipient_id, 50)
    target_rows = [
        item for item in watch_rows
        if item["status"] == "watching"
        and item["active"]
        and float(item["price"]) <= float(item["max_price"])
        and item["slug"]
    ]
    if target_rows:
        watch_verifier = TelegramMarketplace()
        for item in target_rows:
            try:
                async with market_api_lock:
                    live_price = await watch_verifier.fetch_current_listing_price(
                        item["slug"]
                    )
            except Exception:
                # A failed check is not a positive match; leave the target watching.
                continue
            if live_price is None or live_price > float(item["max_price"]):
                continue
            if await db.mark_purchase_watch_ready(
                recipient_id, item["watch_id"], live_price
            ):
                await bot.send_message(
                    chat_id,
                    "ЦЕЛЕВАЯ ЦЕНА ДОСТИГНУТА\n"
                    f"{item['model']} / {item['background']} / {item['symbol']}\n"
                    f"Цена Telegram: {live_price:g} Stars\n"
                    f"Твой лимит: {item['max_price']:g} Stars\n\n"
                    "Цена подтверждена запросом к Telegram. Покупку нужно "
                    "самостоятельно завершить в приложении Telegram.",
                    reply_markup=manual_open_keyboard(item["url"]),
                    disable_web_page_preview=True,
                )

    if not quiet:
        await send_long(bot, chat_id, "\n".join(lines))
    if alerts:
        for row, reference, discount in alerts:
            await bot.send_message(
                chat_id,
                f"{row['model']} / {row['background']} / {row['symbol']}\n"
                f"Цена снимка: {row['price']:g} Stars; "
                f"ниже альтернативы на {discount:.1f}%\n{row['url']}\n\n"
                "Перед тем как открывать объявление, проверь актуальную цену:",
                reply_markup=deal_keyboard(row["id"], row["price"]),
                disable_web_page_preview=True,
            )


async def monitor(bot: Bot, chat_id: int, user_id: int):
    while True:
        try:
            await scan_and_report(bot, chat_id, quiet=True, user_id=user_id, force_refresh=False)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            with suppress(Exception):
                await bot.send_message(chat_id, f"Marketplace sync error: {type(exc).__name__}: {exc}")
        await asyncio.sleep(max(60, config.market_interval))


async def reconcile_monitor_access(bot: Bot):
    """Stop persisted monitor jobs immediately when their access is revoked."""
    for saved in await db.enabled_monitors():
        user_id = int(saved["user_id"])
        chat_id = int(saved["chat_id"])
        authorized = admin(user_id) or await db.has_access(user_id)
        if not authorized:
            try:
                chat = await bot.get_chat(user_id)
                authorized = await db.has_access(user_id, chat.username)
            except Exception:
                authorized = False
        if authorized:
            continue
        task = monitor_tasks.pop(user_id, None)
        await db.set_monitor(user_id, chat_id, False)
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


@dp.message(CommandStart())
async def start(message: Message):
    if not await allowed(message):
        return
    overview = await db.market_overview()
    await message.answer(
        "GiftSniper\n\n"
        "Автоматический сбор всех типов подарков, доступных через Telegram MTProto, "
        "и всех доступных страниц объявлений resale.\n"
        f"Каталог: {overview['gift_types']} типов\n"
        f"Объявления: {overview['market_listings']}\n\n"
        "Доступ: владелец, пользователи с разрешением или все — если владелец открыл общий доступ.",
        reply_markup=menu(),
    )



@dp.message(Command("access_public"))
async def public_access_cmd(message: Message):
    if not await admin_only(message):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or parts[1].lower() not in {"on", "off"}:
        enabled = await db.public_access_enabled()
        await message.answer(
            f"Доступ всем сейчас: {'открыт' if enabled else 'закрыт'}\n"
            "Использование: /access_public on или /access_public off"
        )
        return
    enabled = parts[1].lower() == "on"
    await db.set_public_access(enabled)
    await reconcile_monitor_access(message.bot)
    await message.answer(
        "Доступ всем открыт. Любой пользователь сможет пользоваться ботом."
        if enabled else
        "Общий доступ закрыт. Доступ останется только у владельца и выданных пользователей."
    )


@dp.message(Command("grant"))
async def grant_access_cmd(message: Message, bot: Bot):
    if not await admin_only(message):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].strip().startswith("@"):
        await message.answer("Формат: /grant @username")
        return
    username = clean_username(parts[1])
    if not username or len(username) > 32:
        await message.answer("Некорректный username.")
        return
    try:
        chat = await bot.get_chat("@" + username)
        if chat.type != "private":
            await message.answer("Нужен username личного Telegram-аккаунта.")
            return
        await db.grant_user(chat.id, chat.username or username)
        await message.answer(
            f"Доступ выдан @{chat.username or username}. "
            f"ID: {chat.id}. Пользователь может открыть бота командой /start."
        )
    except Exception:
        await db.grant_username(username)
        await message.answer(
            f"Username @{username} добавлен в список доступа. "
            "Когда пользователь напишет боту, доступ будет проверен по username. "
            "Если username изменится, доступ нужно выдать заново."
        )


@dp.message(Command("revoke"))
async def revoke_access_cmd(message: Message):
    if not await admin_only(message):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].strip().startswith("@"):
        await message.answer("Формат: /revoke @username")
        return
    username = clean_username(parts[1])
    removed = await db.revoke_username(username)
    # Also remove a resolved user entry with the same username.
    users, _ = await db.access_list()
    for row in users:
        if (row["username"] or "").lower() == username:
            await db.revoke_user(row["user_id"])
            removed = True
    await reconcile_monitor_access(message.bot)
    await message.answer(
        f"Доступ для @{username} отозван." if removed
        else f"@{username} не найден в списке выданных доступов."
    )


@dp.message(Command("access"))
async def access_list_cmd(message: Message):
    if not await admin_only(message):
        return
    public = await db.public_access_enabled()
    users, usernames = await db.access_list()
    lines = [
        f"Общий доступ: {'открыт' if public else 'закрыт'}",
        "Выданные доступы:"
    ]
    lines.extend(
        f"• @{row['username'] or 'без username'} (ID {row['user_id']})"
        for row in users
    )
    known_ids = {row["username"].lower() for row in users if row["username"]}
    lines.extend(
        f"• @{row['username']} (по username)"
        for row in usernames if row["username"].lower() not in known_ids
    )
    if len(lines) == 2:
        lines.append("Пока никому не выдан.")
    lines.append(
        "\nКоманды: /access_public on|off, /grant @username, /revoke @username"
    )
    await message.answer("\n".join(lines))



@dp.message(Command("link"))
async def link_account_cmd(message: Message):
    if not await allowed(message):
        return
    if not await db.has_user_consent(message.from_user.id, "identity_link", 1):
        await message.answer(
            "Перед продолжением прочитай условия. Эта функция только подтверждает, "
            "что Telegram-аккаунт принадлежит тебе. Она НЕ передаёт боту MTProto-сессию, "
            "не даёт доступа к перепискам и не разрешает действия от имени аккаунта.\n\n"
            "Для Marketplace используется отдельная серверная сессия владельца, "
            "настраиваемая вне бота через защищённую консоль BotHost. "
            "Не отправляй боту коды входа, пароль 2FA или файлы сессии.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="Согласен, продолжить", callback_data="consent_link_yes")],
                [InlineKeyboardButton(text="Отказываюсь", callback_data="consent_link_no")],
            ]),
        )
        return
    await issue_account_link_token(message)


async def issue_account_link_token(message: Message):
    token = secrets.token_urlsafe(24)
    await db.create_account_link_token(message.from_user.id, token, int(time.time()) + 600)
    await message.answer(
        "Одноразовый код подтверждения личности (10 минут):\n"
        f"<code>{token}</code>\n\n"
        "Этот код не является кодом входа Telegram и не создаёт MTProto-сессию. "
        "Он только связывает подтверждённый Telegram ID с профилем GiftSniper.",
        parse_mode="HTML",
    )


@dp.message(Command("link_confirm"))
async def link_confirm_cmd(message: Message):
    if not message.from_user:
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or len(parts[1].strip()) < 20:
        await message.answer("Некорректный код привязки.")
        return
    linked_user = await db.confirm_account_link(
        parts[1].strip(), message.from_user.id, message.from_user.username
    )
    if linked_user is None:
        await message.answer("Код недействителен, истёк или создан для другого Telegram-аккаунта. Запроси новый через /link.")
        return
    await message.answer(
        "Аккаунт подтверждён. Сессия не передавалась боту; источник Marketplace не изменён."
    )


@dp.message(Command("unlink"))
async def unlink_account_cmd(message: Message):
    if not await allowed(message):
        return
    await db.unlink_account(message.from_user.id)
    await message.answer("Привязка удалена. Локальный файл сессии на твоём устройстве не затронут.")


@dp.message(Command("account"))
async def account_status(message: Message):
    if not await allowed(message):
        return
    session_file = Path(config.tg_session_path + ".enc").exists()
    bootstrap = bool(os.getenv("TG_SESSION_STRING"))
    session = session_file or bootstrap
    linked = await db.linked_account(message.from_user.id)
    state = (
        "зашифрованная сессия найдена" if session_file
        else "StringSession задана; ожидается первое подключение" if bootstrap
        else "сессия не найдена"
    )
    text = (
        "Marketplace MTProto: " + state + "\n"
        f"Зашифрованный файл: {config.tg_session_path}.enc\n"
        "Сбор выполняется одной серверной сессией владельца.\n"
        "Привязка через /link не переключает источник данных."
    )
    if linked:
        text += (
            f"\nПроверенный аккаунт: @{linked['username'] or 'без username'} "
            f"(ID {linked['telegram_user_id']})."
        )
    if not session:
        text += (
            "\nДобавь TG_API_ID, TG_API_HASH, TG_SESSION_STRING и "
            "TG_SESSION_ENCRYPTION_KEY в секретные переменные BotHost, "
            "затем пересобери и перезапусти приложение."
        )
    await message.answer(text)


@dp.message(Command("market"))
async def market_cmd(message: Message, bot: Bot):
    if not await allowed(message):
        return
    await message.answer("Загружаю каталог и все страницы объявлений...")
    try:
        await show_market(bot, message.chat.id)
    except Exception as exc:
        await message.answer(f"Сбор не выполнен: {type(exc).__name__}: {exc}")


@dp.message(Command("scan"))
async def scan_cmd(message: Message, bot: Bot):
    if not await allowed(message):
        return
    await message.answer("Обновляю Marketplace и пересчитываю Floor...")
    try:
        await scan_and_report(bot, message.chat.id)
    except Exception as exc:
        await message.answer(f"Сканирование не выполнено: {type(exc).__name__}: {exc}")


@dp.message(Command("floor"))
async def floor_cmd(message: Message):
    if not await allowed(message):
        return
    floors, _ = analyze(await db.market_active(), 0)
    if not floors:
        await message.answer("Нет данных. Выполни /market после подключения аккаунта.")
        return
    lines = [f"Gift ID {gift_id if gift_id is not None else 'unknown'} — {m} / {b} / {s}: {p:g} Stars" for (gift_id, m, b, s), p in sorted(floors.items(), key=lambda item: (item[0][0] or 0, *item[0][1:]))]
    await send_long(message.bot, message.chat.id, "Floor:\n" + "\n".join(lines))


@dp.message(Command("catalog"))
async def catalog_cmd(message: Message):
    if not await allowed(message):
        return
    rows = await db.gift_type_list(5000)
    if not rows:
        await message.answer("Каталог пуст. Выполни /market после подключения аккаунта.")
        return
    lines = ["Каталог подарков:"]
    for row in rows:
        variants = json.loads(row["variants_json"])
        lines.append(
            f"• {row['title']} (ID {row['gift_id']}) — resale: {row['resale_count']}; "
            f"зафиксировано вариантов: {len(variants)}"
        )
    await send_long(message.bot, message.chat.id, "\n".join(lines))


@dp.message(Command("threshold"))
async def threshold_cmd(message: Message):
    if not await allowed(message):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer("Формат: /threshold 10")
        return
    try:
        value = float(parts[1].replace(",", "."))
        if not 0 <= value <= 90:
            raise ValueError
    except ValueError:
        await message.answer("Порог должен быть числом от 0 до 90.")
        return
    await db.set_user_setting(message.from_user.id, "threshold", value)
    await message.answer(f"Твой порог отклонения установлен: {value:g}%")



@dp.message(Command("balance"))
async def balance_cmd(message: Message):
    if not await allowed(message):
        return
    balance = float(await db.get_user_setting(message.from_user.id, "paper_balance", 0))
    rows = await db.paper_history(message.from_user.id, 1000)
    await message.answer(
        "БАЛАНС\n"
        f"Виртуальные Stars: {balance:g}\n"
        f"Симулированных сделок: {len(rows)}\n\n"
        "Это тестовый баланс GiftSniper. Реальный баланс Telegram он не читает "
        "и реальные Stars не отражает. Изменить: /paper_budget 1000."
    )


@dp.message(Command("queue"))
async def purchase_queue_cmd(message: Message):
    if not await allowed(message):
        return
    rows = await db.purchase_watchlist(message.from_user.id, 50)
    if not rows:
        await message.answer("Очередь покупки пуста. Добавляй лоты кнопкой «Поставить в очередь покупки».")
        return
    for row in rows:
        state = "объявление активно в последнем снимке" if row["active"] else "нет в последнем снимке — нужна проверка"
        target_state = "цена достигнута — проверь и купи вручную" if row["status"] == "ready" else "ожидание целевой цены"
        text_value = (
            f"{row['model']} / {row['background']} / {row['symbol']}\n"
            f"Последняя цена снимка: {row['price']:g} Stars\n"
            f"Твоя максимальная цена: {row['max_price']:g} Stars\n"
            f"Статус: {target_state}; {state}\n{row['url']}"
        )
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="Убрать из очереди",
                callback_data=f"watchdel:{int(row['watch_id'])}",
            ),
            InlineKeyboardButton(text="Открыть", url=row["url"]),
        ]])
        await message.answer(text_value, reply_markup=keyboard, disable_web_page_preview=True)


@dp.message(Command("paper"))
async def paper_status_cmd(message: Message):
    if not await allowed(message):
        return
    balance = float(await db.get_user_setting(message.from_user.id, "paper_balance", 0))
    enabled = await db.get_user_setting(message.from_user.id, "paper_auto", "0") == "1"
    rows = await db.paper_history(message.from_user.id, 1000)
    await message.answer(
        "Виртуальный режим: " + ("включён" if enabled else "выключен") + "\n"
        f"Виртуальный баланс: {balance:g} Stars\n"
        f"Симулированных сделок: {len(rows)}\n"
        "Реальные Stars не списываются."
    )


@dp.message(Command("paper_budget"))
async def paper_budget_cmd(message: Message):
    if not await allowed(message):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer("Формат: /paper_budget 1000 — виртуальный баланс в Stars.")
        return
    try:
        value = float(parts[1].replace(",", "."))
        if not 0 <= value <= 1_000_000_000:
            raise ValueError
    except ValueError:
        await message.answer("Укажи виртуальный баланс от 0 до 1 000 000 000 Stars.")
        return
    await db.set_user_setting(message.from_user.id, "paper_balance", value)
    await message.answer(f"Виртуальный баланс установлен: {value:g} Stars. Реальные средства не затрагиваются.")


@dp.message(Command("paper_auto"))
async def paper_auto_cmd(message: Message):
    if not await allowed(message):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or parts[1].lower() not in {"on", "off"}:
        enabled = await db.get_user_setting(message.from_user.id, "paper_auto", "0") == "1"
        await message.answer(
            f"Автосимуляция: {'включена' if enabled else 'выключена'}\n"
            "Использование: /paper_auto on или /paper_auto off"
        )
        return
    enabled = parts[1].lower() == "on"
    await db.set_user_setting(message.from_user.id, "paper_auto", "1" if enabled else "0")
    await message.answer(
        "Автосимуляция включена. Сделки будут записываться только в виртуальный журнал."
        if enabled else "Автосимуляция выключена."
    )


@dp.message(Command("paper_history"))
async def paper_history_cmd(message: Message):
    if not await allowed(message):
        return
    rows = await db.paper_history(message.from_user.id, 30)
    if not rows:
        await message.answer("Виртуальных сделок пока нет.")
        return
    lines = [
        f"{r['model']} / {r['background']} / {r['symbol']} — "
        f"{r['price']:g} виртуальных Stars; скидка {r['discount_percent']:.1f}%\n{r['url']}"
        for r in rows
    ]
    await send_long(message.bot, message.chat.id, "Виртуальная история:\n" + "\n\n".join(lines))


@dp.message(Command("status"))
async def status_cmd(message: Message):
    if not await allowed(message):
        return
    stats = await db.stats()
    market = await db.market_overview()
    session = Path(config.tg_session_path + ".enc").exists()
    await message.answer(
        f"Мониторинг: {'включён' if message.from_user.id in monitor_tasks and not monitor_tasks[message.from_user.id].done() else 'выключен'}\n"
        f"Telegram session: {'найдена' if session else 'нет'}\n"
        f"Типов подарков: {market['gift_types']}\n"
        f"Объявлений Marketplace: {market['market_listings']}\n"
        f"Floor-групп: {market['variants']}\n"
        f"Уведомлений: {stats['alerts']}\n"
        f"Сканирований: {stats['scans']}"
    )


@dp.message(Command("history"))
async def history_cmd(message: Message):
    if not await allowed(message):
        return
    rows = await db.history_for_user(message.from_user.id, 30)
    if not rows:
        await message.answer("История уведомлений пуста.")
        return
    lines = [
        f"{r['model']} / {r['background']} / {r['symbol']} — "
        f"{r['price']:g} Stars; -{r['discount_percent']:.1f}%\n{r['url']}"
        for r in rows
    ]
    await send_long(message.bot, message.chat.id, "\n\n".join(lines))


@dp.callback_query(F.data.startswith("buyqueue:"))
async def add_to_purchase_queue(call: CallbackQuery):
    if not admin(call.from_user.id) and not await db.has_access(
        call.from_user.id, call.from_user.username
    ):
        await call.answer("Нет доступа", show_alert=True)
        return
    try:
        _prefix, raw_id, raw_target = (call.data or "").split(":", 2)
        listing_id = int(raw_id)
        target_price = float(raw_target)
        if listing_id <= 0 or not target_price > 0 or target_price == float("inf"):
            raise ValueError
    except (TypeError, ValueError):
        await call.answer("Некорректные данные лота.", show_alert=True)
        return

    listing = await db.market_listing_by_id(listing_id)
    if listing is None or not listing["slug"]:
        await call.answer("Объявление не найдено.", show_alert=True)
        return

    await call.answer("Перепроверяю цену в Telegram…")
    try:
        verifier = TelegramMarketplace()
        async with market_api_lock:
            current_price = await verifier.fetch_current_listing_price(listing["slug"])
    except Exception as exc:
        await call.message.answer(
            "Не удалось получить актуальную цену. В очередь не добавлено. "
            f"Ошибка: {type(exc).__name__}."
        )
        return

    if current_price is None:
        await call.message.answer(
            "Объявление больше не доступно в Telegram. В очередь не добавлено."
        )
        return

    if not await db.add_purchase_watch(call.from_user.id, listing_id, target_price):
        await call.message.answer("Не удалось сохранить лот: он не относится к Marketplace Telegram.")
        return

    if current_price <= target_price:
        watch_rows = await db.purchase_watchlist(call.from_user.id, 50)
        saved_watch = next(
            (item for item in watch_rows if int(item["listing_id"]) == listing_id),
            None,
        )
        if saved_watch:
            await db.mark_purchase_watch_ready(
                call.from_user.id, saved_watch["watch_id"], current_price
            )
        status = (
            f"Сейчас {current_price:g} Stars — не выше твоего лимита "
            f"{target_price:g} Stars."
        )
    else:
        status = (
            f"Сейчас {current_price:g} Stars, это выше лимита "
            f"{target_price:g} Stars. Лот останется в очереди как ценовая цель."
        )
    await call.message.answer(
        "ДОБАВЛЕНО В ОЧЕРЕДЬ ПОКУПКИ\n"
        f"{listing['model']} / {listing['background']} / {listing['symbol']}\n"
        f"{status}\n\n"
        "Цена проверена через Telegram. GiftSniper не списывает Stars и не "
        "покупает подарок автоматически — открой объявление и подтверди покупку сам.",
        reply_markup=manual_open_keyboard(listing["url"]),
        disable_web_page_preview=True,
    )


@dp.callback_query(F.data.startswith("watchdel:"))
async def remove_purchase_watch(call: CallbackQuery):
    if not admin(call.from_user.id) and not await db.has_access(
        call.from_user.id, call.from_user.username
    ):
        await call.answer("Нет доступа", show_alert=True)
        return
    try:
        watch_id = int((call.data or "").split(":", 1)[1])
    except (TypeError, ValueError):
        await call.answer("Некорректный ID.", show_alert=True)
        return
    removed = await db.remove_purchase_watch(call.from_user.id, watch_id)
    await call.answer("Удалено из очереди." if removed else "Запись не найдена.", show_alert=True)
    if removed and call.message:
        await call.message.edit_reply_markup(reply_markup=None)


@dp.callback_query(F.data.startswith("pricecheck:"))
async def pricecheck_listing(call: CallbackQuery):
    if not admin(call.from_user.id) and not await db.has_access(
        call.from_user.id, call.from_user.username
    ):
        await call.answer("Нет доступа", show_alert=True)
        return

    try:
        _prefix, raw_id, raw_shown_price = (call.data or "").split(":", 2)
        listing_id = int(raw_id)
        shown_price = float(raw_shown_price)
        if not shown_price > 0 or not shown_price < float("inf"):
            raise ValueError
    except (TypeError, ValueError):
        await call.answer("Некорректные данные проверки.", show_alert=True)
        return

    listing = await db.market_listing_by_id(listing_id)
    if listing is None:
        await call.answer(
            "Не удалось найти сохранённое объявление для проверки.",
            show_alert=True,
        )
        return

    await call.answer("Запрашиваю актуальную цену у Telegram…")
    try:
        verifier = TelegramMarketplace()
        async with market_api_lock:
            current_price = await verifier.fetch_current_listing_price(
                listing["slug"]
            )
    except Exception as exc:
        await call.message.answer(
            "Не удалось проверить цену в Telegram. Старую цену нельзя считать "
            f"подтверждённой. Ошибка: {type(exc).__name__}."
        )
        return

    if current_price is None:
        await call.message.answer(
            f"Объявление {listing['slug']} больше не доступно по этому адресу. "
            "Старая цена не подтверждена."
        )
        return

    previous_price = shown_price
    if abs(current_price - previous_price) < 0.000001:
        await call.message.answer(
            f"Цена проверена через Telegram: {current_price:g} Stars. "
            "Она совпадает со снимком. Это только проверка цены; покупка не выполняется."
        )
    else:
        await call.message.answer(
            f"Цена изменилась: в уведомлении было {previous_price:g} Stars, "
            f"сейчас Telegram возвращает {current_price:g} Stars.\n"
            "Не ориентируйся на прежнюю сумму. Это только проверка цены; "
            "покупка не выполняется."
        )


@dp.callback_query(F.data.in_({
    "market", "floor", "catalog", "account", "enable", "disable",
    "history", "stats", "settings", "balance", "queue", "threshold_10", "threshold_15",
    "threshold_20", "paper_on", "paper_off", "home",
    "consent_link_yes", "consent_link_no"
}))
async def buttons(call: CallbackQuery, bot: Bot):
    if not admin(call.from_user.id) and not await db.has_access(
        call.from_user.id, call.from_user.username
    ):
        await call.answer("Нет доступа", show_alert=True)
        return
    chat_id = call.message.chat.id if call.message else call.from_user.id
    try:
        if call.data == "consent_link_no":
            await bot.send_message(chat_id, "Отказ принят. Привязка аккаунта не выполнялась.")
        elif call.data == "consent_link_yes":
            await db.record_user_consent(call.from_user.id, "identity_link", 1)
            token = secrets.token_urlsafe(24)
            await db.create_account_link_token(
                call.from_user.id, token, int(time.time()) + 600
            )
            await bot.send_message(
                chat_id,
                "Согласие сохранено. Одноразовый код подтверждения личности (10 минут):\n"
                f"<code>{token}</code>\n\n"
                "Это не код входа Telegram и не MTProto-сессия. "
                "Он только связывает подтверждённый Telegram ID с профилем GiftSniper.",
                parse_mode="HTML",
            )
        elif call.data == "settings":
            threshold = await db.get_user_setting(
                call.from_user.id, "threshold", config.default_threshold
            )
            paper_auto = await db.get_user_setting(
                call.from_user.id, "paper_auto", "0"
            ) == "1"
            paper_balance = await db.get_user_setting(
                call.from_user.id, "paper_balance", "0"
            )
            await bot.send_message(
                chat_id,
                "Твои настройки\n"
                f"Порог отклонения: {float(threshold):g}%\n"
                f"Автосимуляция: {'включена' if paper_auto else 'выключена'}\n"
                f"Виртуальный баланс: {float(paper_balance):g} Stars\n\n"
                "Баланс меняется командой /paper_budget 1000. "
                "Это виртуальные Stars, реальные средства не затрагиваются.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [
                        InlineKeyboardButton(text="Порог 10%", callback_data="threshold_10"),
                        InlineKeyboardButton(text="Порог 15%", callback_data="threshold_15"),
                        InlineKeyboardButton(text="Порог 20%", callback_data="threshold_20"),
                    ],
                    [
                        InlineKeyboardButton(text="Включить автосимуляцию", callback_data="paper_on"),
                        InlineKeyboardButton(text="Выключить", callback_data="paper_off"),
                    ],
                    [InlineKeyboardButton(text="Назад", callback_data="home")],
                ]),
            )
        elif call.data == "home":
            await bot.send_message(chat_id, "Главное меню GiftSniper:", reply_markup=menu())
        elif call.data == "balance":
            balance = float(await db.get_user_setting(call.from_user.id, "paper_balance", 0))
            paper_rows = await db.paper_history(call.from_user.id, 1000)
            await bot.send_message(
                chat_id,
                "БАЛАНС\n"
                f"Виртуальные Stars: {balance:g}\n"
                f"Симулированных сделок: {len(paper_rows)}\n\n"
                "Это тестовый баланс, не реальный баланс Telegram. "
                "Реальные Stars не списываются."
            )
        elif call.data == "queue":
            rows = await db.purchase_watchlist(call.from_user.id, 50)
            if not rows:
                await bot.send_message(chat_id, "Очередь покупки пуста.")
            else:
                for row in rows:
                    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
                        InlineKeyboardButton(
                            text="Убрать из очереди",
                            callback_data=f"watchdel:{int(row['watch_id'])}",
                        ),
                        InlineKeyboardButton(text="Открыть", url=row["url"]),
                    ]])
                    await bot.send_message(
                        chat_id,
                        f"{row['model']} / {row['background']} / {row['symbol']}\n"
                        f"Лимит: {row['max_price']:g} Stars; последняя цена снимка: "
                        f"{row['price']:g} Stars\n"
                        f"Статус: {'цена достигнута — ручная проверка' if row['status'] == 'ready' else 'ожидание'}\n"
                        f"{row['url']}",
                        reply_markup=keyboard,
                        disable_web_page_preview=True,
                    )
        elif call.data in {"threshold_10", "threshold_15", "threshold_20"}:
            value = float(call.data.split("_")[1])
            await db.set_user_setting(call.from_user.id, "threshold", value)
            await bot.send_message(chat_id, f"Твой порог установлен: {value:g}%.")
        elif call.data in {"paper_on", "paper_off"}:
            enabled = call.data == "paper_on"
            await db.set_user_setting(
                call.from_user.id, "paper_auto", "1" if enabled else "0"
            )
            await bot.send_message(
                chat_id,
                "Автосимуляция включена. Реальные Stars не списываются."
                if enabled else "Автосимуляция выключена.",
            )
        elif call.data == "market":
            await show_market(bot, chat_id)
        elif call.data == "floor":
            # Keep the button consistent with /floor: only live Telegram Marketplace rows.
            floors, _ = analyze(await db.market_active(), 0)
            if not floors:
                await bot.send_message(chat_id, "Нет данных. Сначала обнови Marketplace.")
            else:
                await send_long(bot, chat_id, "\n".join(
                    f"Gift ID {gift_id if gift_id is not None else 'unknown'} — {m} / {b} / {s}: {p:g} Stars"
                    for (gift_id, m, b, s), p in sorted(floors.items(), key=lambda item: (item[0][0] or 0, *item[0][1:]))
                ))
        elif call.data == "catalog":
            rows = await db.gift_type_list(100)
            await send_long(bot, chat_id, "\n".join(
                [f"Каталог: {len(rows)} типов"] +
                [f"• {r['title']} — resale {r['resale_count']}" for r in rows]
            ) if rows else "Каталог пуст. Сначала обнови Marketplace.")
        elif call.data == "account":
            session_file = Path(config.tg_session_path + ".enc").exists()
            bootstrap = bool(os.getenv("TG_SESSION_STRING"))
            state = (
                "зашифрованная сессия найдена" if session_file
                else "StringSession задана; ожидается первое подключение" if bootstrap
                else "сессия не найдена"
            )
            await bot.send_message(
                chat_id,
                "Marketplace MTProto: " + state + "\n"
                f"Зашифрованный файл: {config.tg_session_path}.enc\n"
                "Для первого запуска задай TG_API_ID, TG_API_HASH, "
                "TG_SESSION_STRING и TG_SESSION_ENCRYPTION_KEY в секретных "
                "переменных BotHost, затем пересобери приложение. "
                "После первого успешного подключения TG_SESSION_STRING "
                "можно удалить. Команда /link только подтверждает личность."
            )
        elif call.data == "enable":
            task = monitor_tasks.get(call.from_user.id)
            if task is None or task.done():
                await db.set_monitor(call.from_user.id, chat_id, True)
                monitor_tasks[call.from_user.id] = asyncio.create_task(
                    monitor(bot, chat_id, call.from_user.id)
                )
            await bot.send_message(chat_id, "Автообновление включено для твоего аккаунта.")
        elif call.data == "disable":
            task = monitor_tasks.pop(call.from_user.id, None)
            await db.set_monitor(call.from_user.id, chat_id, False)
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            await bot.send_message(chat_id, "Твой мониторинг остановлен.")
        elif call.data == "history":
            rows = await db.history_for_user(call.from_user.id, 20)
            await send_long(bot, chat_id, "\n".join(
                f"{r['model']} — {r['price']:g} Stars; -{r['discount_percent']:.1f}%"
                for r in rows
            ) if rows else "История пуста.")
        elif call.data == "stats":
            stats = await db.stats()
            market = await db.market_overview()
            await bot.send_message(
                chat_id,
                f"Типов подарков: {market['gift_types']}\n"
                f"Объявлений: {market['market_listings']}\n"
                f"Floor-групп: {market['variants']}\n"
                f"Уведомлений: {stats['alerts']}\nСканирований: {stats['scans']}"
            )
    except Exception as exc:
        await bot.send_message(chat_id, f"Ошибка: {type(exc).__name__}: {exc}")
    await call.answer()


async def main():
    if not config.bot_token or config.admin_id <= 0:
        raise RuntimeError("Заполни BOT_TOKEN и числовой ADMIN_ID.")
    await db.init()
    bot = Bot(config.bot_token)
    try:
        for saved in await db.enabled_monitors():
            user_id = int(saved["user_id"])
            chat_id = int(saved["chat_id"])
            authorized = admin(user_id) or await db.has_access(user_id)
            if not authorized:
                try:
                    chat = await bot.get_chat(user_id)
                    authorized = await db.has_access(user_id, chat.username)
                except Exception:
                    authorized = False
            if not authorized:
                await db.set_monitor(user_id, chat_id, False)
                continue
            monitor_tasks[user_id] = asyncio.create_task(
                monitor(bot, chat_id, user_id)
            )
        await dp.start_polling(bot)
    finally:
        tasks = list(monitor_tasks.values())
        monitor_tasks.clear()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        await bot.session.close()
