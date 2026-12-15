"""aiogram glue for MTProto auth + autobuy.

Installed once from app/__main__.py. It reuses the existing Dispatcher/menu of
app.live_bot (no second bot, no second entry point) and wraps three of its
functions: menu (adds the button), sync_market (records sync status) and
scan_and_report (runs autobuy after each scan).

SECURITY: handlers that receive login codes / 2FA passwords never log
message.text and delete the message immediately.
"""
import asyncio
import logging
import os
from contextlib import suppress
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message,
)

from app import autobuy, mtproto_auth, session_store
from app.config import config
from app.mtproto_auth import AuthFlow, AuthState, explain_error

log = logging.getLogger("giftsniper.mp")

router = Router(name="marketplace_mtproto")
_lb = None
_auth: AuthFlow | None = None
_guard = autobuy.BuyGuard(config.autobuy_cooldown, config.autobuy_daily_limit)
_ledger_loaded = False
_state = {"last_sync": None, "last_error": None}


def _is_owner(user_id: int) -> bool:
    return bool(config.admin_id) and user_id == config.admin_id


def _kb(rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
        for row in rows
    ])


_CANCEL_KB = [[("Отмена", "mp_cancel")]]


async def _checked():
    async with _lb.market_api_lock:
        return await mtproto_auth.check_session()


async def _build_status():
    status = await _checked()
    overview = await _lb.db.market_overview()
    last_sync = overview["last_market_sync"] or (
        _state["last_sync"].isoformat(timespec="seconds") if _state["last_sync"] else None
    )
    if not status.exists:
        mt = "не подключён"
    elif status.error:
        mt = "ошибка"
    else:
        mt = "подключён"
    authorized = (
        "да" if status.authorized else "нет" if status.authorized is False else "неизвестно"
    )
    marketplace = "подключён" if status.authorized else "не подключён"
    mode = str(await _lb.db.get_user_setting(config.admin_id, "autobuy_mode", "off"))
    lines = [
        "Marketplace (MTProto)",
        f"Состояние MTProto: {mt}",
        f"Аккаунт авторизован: {authorized}",
        f"Marketplace: {marketplace}",
        f"Последняя синхронизация: {last_sync or 'ещё не было'}",
    ]
    error = status.error or _state["last_error"]
    if error:
        lines.append(f"Ошибка: {error}")
    lines.append(
        f"\nАвтобай: {mode}; порог: "
        f"{config.floor_threshold:g} Stars; потрачено за 24ч: {_guard.spent_24h():g}/{config.autobuy_daily_limit:g}"
    )
    if config.floor_threshold <= 0:
        lines.append("FLOOR_THRESHOLD не задан — автобай ничего не купит.")
    return "\n".join(lines), status


def _menu_rows(status):
    rows = []
    if status.exists and status.authorized:
        rows.append([("Отключить", "mp_disconnect"), ("Заменить сессию", "mp_replace")])
    else:
        rows.append([("Подключить Marketplace", "mp_connect")])
        if status.exists:
            rows.append([("Заменить сессию", "mp_replace")])
    rows.append([("Обновить статус", "mp_menu")])
    rows.append([("Автобай: выкл", "mp_ab_off"), ("Dry-run", "mp_ab_dry"), ("Live", "mp_ab_live")])
    rows.append([("Назад", "home")])
    return rows


async def _show_menu(bot: Bot, chat_id: int):
    try:
        text, status = await _build_status()
    except Exception as exc:
        await bot.send_message(chat_id, f"Не удалось получить статус: {explain_error(exc)}")
        return
    await bot.send_message(chat_id, text, reply_markup=_kb(_menu_rows(status)))


async def _begin_auth(bot: Bot, chat_id: int, user_id: int, replace: bool):
    result = await _auth.begin(user_id, config.tg_phone, replace=replace, checker=_checked)
    if result.already:
        await bot.send_message(
            chat_id, result.message,
            reply_markup=_kb([[("Отключить", "mp_disconnect"), ("Заменить сессию", "mp_replace")]]),
        )
    elif result.ok:
        await bot.send_message(chat_id, result.message, reply_markup=_kb(_CANCEL_KB))
    else:
        await bot.send_message(chat_id, result.message)


async def _disconnect(bot: Bot, chat_id: int, user_id: int):
    had_env = bool((os.getenv("TG_SESSION_STRING") or "").strip())
    await _auth.cancel(user_id)
    async with _lb.market_api_lock:
        logged_out, _removed = await mtproto_auth.revoke_session()
    _state["last_error"] = None
    text = "Marketplace отключён, зашифрованная сессия удалена. "
    text += (
        "Сессия завершена на стороне Telegram (log_out)." if logged_out else
        "log_out на сервере выполнить не удалось — завершить сессию можно в Telegram: Настройки → Устройства."
    )
    if had_env:
        text += "\nУдали TG_SESSION_STRING из переменных BotHost."
    await bot.send_message(chat_id, text)


async def _set_mode(bot: Bot, chat_id: int, user_id: int, mode: str):
    if mode == "live":
        if config.floor_threshold <= 0:
            await bot.send_message(chat_id, "Live недоступен: FLOOR_THRESHOLD не задан (> 0).")
            return
        if not session_store.session_exists():
            await bot.send_message(chat_id, "Live недоступен: сначала подключи Marketplace.")
            return
    await _lb.db.set_user_setting(user_id, "autobuy_mode", mode)
    notes = {
        "off": "Автобай выключен.",
        "dry": "Dry-run: бот только сообщает, что купил бы, Stars не тратятся.",
        "live": (
            f"LIVE: бот будет покупать resale-подарки дешевле {config.floor_threshold:g} Stars "
            f"(лимит {config.autobuy_daily_limit:g} Stars за 24ч). Реальные Stars будут списываться."
        ),
    }
    await bot.send_message(chat_id, notes[mode])


# ---- handlers ----------------------------------------------------------
@router.message(Command("connect"))
async def connect_cmd(message: Message, bot: Bot):
    if not message.from_user or not _is_owner(message.from_user.id):
        await message.answer("Управлять сессией может только владелец.")
        return
    if message.chat.type != "private":
        await message.answer("Подключение возможно только в личных сообщениях с ботом.")
        return
    await _begin_auth(bot, message.chat.id, message.from_user.id, replace=False)


@router.message(Command("mp_status"))
async def status_cmd(message: Message, bot: Bot):
    if not message.from_user or not _is_owner(message.from_user.id):
        await message.answer("Только для владельца.")
        return
    await _show_menu(bot, message.chat.id)


@router.message(Command("autobuy"))
async def autobuy_cmd(message: Message, bot: Bot):
    if not message.from_user or not _is_owner(message.from_user.id):
        await message.answer("Только для владельца.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or parts[1].strip().lower() not in {"off", "dry", "live"}:
        await message.answer("Формат: /autobuy off | dry | live")
        return
    await _set_mode(bot, message.chat.id, message.from_user.id, parts[1].strip().lower())


def _awaiting_input(message: Message) -> bool:
    return (
        _auth is not None
        and message.from_user is not None
        and _auth.awaiting(message.from_user.id)
    )


@router.message(F.text, F.chat.type == "private", _awaiting_input)
async def auth_input(message: Message, bot: Bot):
    # SECURITY: message.text is a login code or 2FA password. Never log it.
    user_id = message.from_user.id
    secret_text = message.text or ""
    with suppress(Exception):
        await message.delete()
    if _auth.state == AuthState.WAIT_CODE:
        result = await _auth.submit_code(user_id, secret_text)
    else:
        result = await _auth.submit_password(user_id, secret_text)
    secret_text = ""
    if result.done:
        _state["last_error"] = None
        await bot.send_message(message.chat.id, result.message)
        await _show_menu(bot, message.chat.id)
    elif result.state != AuthState.IDLE:
        await bot.send_message(message.chat.id, result.message, reply_markup=_kb(_CANCEL_KB))
    else:
        await bot.send_message(message.chat.id, result.message)


@router.callback_query(F.data.startswith("mp_"))
async def mp_buttons(call: CallbackQuery, bot: Bot):
    if not _is_owner(call.from_user.id):
        await call.answer("Только для владельца", show_alert=True)
        return
    await call.answer()
    chat = call.message.chat if call.message else None
    chat_id = chat.id if chat else call.from_user.id
    private = chat is None or chat.type == "private"
    action = call.data or ""
    try:
        if action == "mp_menu":
            await _show_menu(bot, chat_id)
        elif action in ("mp_connect", "mp_replace"):
            if not private:
                await bot.send_message(chat_id, "Подключение возможно только в личных сообщениях с ботом.")
            else:
                await _begin_auth(bot, chat_id, call.from_user.id, replace=action == "mp_replace")
        elif action == "mp_cancel":
            result = await _auth.cancel(call.from_user.id)
            await bot.send_message(chat_id, result.message)
        elif action == "mp_disconnect":
            await bot.send_message(
                chat_id, "Отключить Marketplace? Сессия будет завершена и удалена.",
                reply_markup=_kb([[("Да, отключить", "mp_disconnect_yes"), ("Отмена", "mp_menu")]]),
            )
        elif action == "mp_disconnect_yes":
            await _disconnect(bot, chat_id, call.from_user.id)
        elif action in ("mp_ab_off", "mp_ab_dry", "mp_ab_live"):
            await _set_mode(bot, chat_id, call.from_user.id, action.rsplit("_", 1)[1])
    except Exception as exc:
        await bot.send_message(chat_id, f"Ошибка: {explain_error(exc)}")


# ---- autobuy hook --------------------------------------------------------
def _fmt(outcome) -> str:
    label = {
        "dry": "[dry-run] купил бы", "bought": "КУПЛЕНО",
        "unknown": "СТАТУС НЕИЗВЕСТЕН", "failed": "не куплено", "stale": "лот устарел",
    }.get(outcome.status, outcome.status)
    return f"{label}: gift {outcome.gift_id}, {outcome.slug}, {outcome.price:g} Stars. {outcome.detail}".strip()


async def _run_autobuy(bot: Bot, chat_id: int, user_id: int):
    global _ledger_loaded
    mode = str(await _lb.db.get_user_setting(user_id, "autobuy_mode", "off"))
    if mode not in ("dry", "live") or config.floor_threshold <= 0:
        return
    if not _ledger_loaded:
        _guard.restore(str(await _lb.db.get_user_setting(user_id, "autobuy_ledger", "")))
        _ledger_loaded = True
    rows = [dict(row) for row in await _lb.db.market_active()]
    outcomes = []
    try:
        async with _lb.market_api_lock:
            outcomes = await autobuy.run_once(
                rows, mode, config.floor_threshold, _guard,
                max_per_cycle=config.autobuy_max_per_cycle,
            )
    finally:
        await _lb.db.set_user_setting(user_id, "autobuy_ledger", _guard.export())
    visible = [item for item in outcomes if item.status != "skipped"]
    if visible:
        await _lb.send_long(bot, chat_id, "Автобай:\n" + "\n".join(_fmt(item) for item in visible))


def install(lb) -> None:
    """Attach handlers and hooks to app.live_bot (idempotent)."""
    global _lb, _auth
    if _lb is lb:
        return
    _lb = lb
    _auth = AuthFlow(config.admin_id)
    lb.dp.include_router(router)

    original_menu = lb.menu
    original_sync = lb.sync_market
    original_scan = lb.scan_and_report

    def menu():
        markup = original_menu()
        rows = [list(row) for row in markup.inline_keyboard]
        rows.append([InlineKeyboardButton(text="Подключить Marketplace", callback_data="mp_menu")])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    async def sync_market(force: bool = True):
        try:
            result = await original_sync(force=force)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _state["last_error"] = explain_error(exc)
            raise
        _state["last_error"] = None
        if result[0] is not None:
            _state["last_sync"] = datetime.now(timezone.utc)
        return result

    async def scan_and_report(bot, chat_id, quiet=False, user_id=None, force_refresh=True):
        await original_scan(bot, chat_id, quiet=quiet, user_id=user_id, force_refresh=force_refresh)
        uid = int(user_id if user_id is not None else chat_id)
        if _is_owner(uid):
            try:
                await _run_autobuy(bot, chat_id, uid)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                with suppress(Exception):
                    await bot.send_message(chat_id, f"Автобай: {explain_error(exc)}")

    lb.menu = menu
    lb.sync_market = sync_market
    lb.scan_and_report = scan_and_report


async def shutdown() -> None:
    """Close the auth client (Telethon). Marketplace clients disconnect per call."""
    if _auth is not None:
        await _auth.close()
