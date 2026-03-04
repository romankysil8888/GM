import json
import os
import logging
import uuid
from typing import Optional

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)
import aiohttp


# ─── Логирование ───────────────────────────────
logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════
#  НАСТРОЙКИ  —  ЗАПОЛНИТЕ ПЕРЕД ЗАПУСКОМ
# ═══════════════════════════════════════════════
BOT_TOKEN       = "8785533805:AAH5DfdS7bs93h4Ic7sjTv9DqLSsgrEVKVI"       # токен от @BotFather
TARGET_GROUP_ID = -5299726841              # chat_id группы (узнать: /chatid)
ADMIN_IDS       = [6010524622]                  # ваш Telegram user-id
CHECK_INTERVAL  = 5                            # интервал проверки, сек
DATA_FILE       = "monitors.json"
# ═══════════════════════════════════════════════


# ─── Состояния диалога ─────────────────────────
MENU, S_ADD_SYM, S_ADD_PRICE, S_ADD_DIR = range(4)
S_ED_SEL, S_ED_ACT, S_ED_VAL = range(4, 7)


# ─── Хранилище мониторингов ────────────────────
# Формат: {id: {"symbol": "BTCUSDT", "price": 70000, "direction": "above"}}
monitors: dict = {}


def load():
    """Загрузить мониторинги из файла."""
    global monitors
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE) as f:
            monitors = json.load(f)


def save():
    """Сохранить мониторинги в файл."""
    with open(DATA_FILE, "w") as f:
        json.dump(monitors, f, indent=2, ensure_ascii=False)


# ═══════════════════════════════════════════════
#  BINANCE API
# ═══════════════════════════════════════════════

async def price_one(symbol: str) -> Optional[float]:
    """Получить цену одного тикера (для валидации)."""
    url = f"https://fapi.binance.com/fapi/v1/ticker/price?symbol={symbol.upper()}"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return float(data["price"])
    except Exception as e:
        logger.error("price_one(%s): %s", symbol, e)
    return None


async def prices_all() -> dict:
    """Все фьючерсные цены одним запросом."""
    url = "https://fapi.binance.com/fapi/v1/ticker/price"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return {
                        item["symbol"]: float(item["price"])
                        for item in data
                    }
    except Exception as e:
        logger.error("prices_all: %s", e)
    return {}


# ═══════════════════════════════════════════════
#  ФОНОВАЯ ПРОВЕРКА ЦЕН (job_queue)
# ═══════════════════════════════════════════════

async def job_check(ctx: ContextTypes.DEFAULT_TYPE):
    """Вызывается каждые CHECK_INTERVAL секунд."""
    if not monitors:
        return

    prices = await prices_all()
    if not prices:
        return

    triggered = []

    for mid, m in list(monitors.items()):
        current_price = prices.get(m["symbol"])
        if current_price is None:
            continue

        hit = (
            (m["direction"] == "above" and current_price >= m["price"])
            or
            (m["direction"] == "below" and current_price <= m["price"])
        )

        if hit:
            # ── Отправляем /gm в целевую группу ──
            try:
                await ctx.bot.send_message(TARGET_GROUP_ID, "/gm@PushoverAlerterBot")
                logger.info(
                    "✅ /gm отправлен | %s | цель=%s | текущая=%s",
                    m["symbol"], m["price"], current_price,
                )
            except Exception as e:
                logger.error("Ошибка отправки /gm: %s", e)

            # ── Уведомляем админов ──
            d = "⬆️ выше" if m["direction"] == "above" else "⬇️ ниже"
            for admin_id in ADMIN_IDS:
                try:
                    await ctx.bot.send_message(
                        admin_id,
                        f"🔔 *Мониторинг сработал!*\n\n"
                        f"Монета: `{m['symbol']}`\n"
                        f"Цель: `{m['price']}` ({d})\n"
                        f"Цена сейчас: `{current_price}`",
                        parse_mode="Markdown",
                    )
                except Exception:
                    pass

            triggered.append(mid)

    # Удаляем сработавшие мониторинги
    for mid in triggered:
        monitors.pop(mid, None)
    if triggered:
        save()


# ═══════════════════════════════════════════════
#  КЛАВИАТУРА ГЛАВНОГО МЕНЮ
# ═══════════════════════════════════════════════

KB_MENU = ReplyKeyboardMarkup(
    [
        ["➕ Новый мониторинг"],
        ["📊 Статус мониторинга"],
        ["✏️ Редактор мониторинга"],
    ],
    resize_keyboard=True,
)


# ═══════════════════════════════════════════════
#  ОБРАБОТЧИКИ КОМАНД
# ═══════════════════════════════════════════════

async def cmd_start(upd: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Команда /start — главное меню."""
    if upd.effective_user.id not in ADMIN_IDS:
        await upd.message.reply_text("⛔ У вас нет доступа к этому боту.")
        return ConversationHandler.END

    await upd.message.reply_text(
        "🤖 *Binance Futures Monitor Bot*\n\n"
        "Бот следит за фьючерсными ценами на Binance.\n"
        "При достижении целевой цены отправляет `/gm` в группу.\n\n"
        "Выберите действие ↓",
        parse_mode="Markdown",
        reply_markup=KB_MENU,
    )
    return MENU


async def cmd_chatid(upd: Update, _: ContextTypes.DEFAULT_TYPE):
    """Команда /chatid — показывает ID текущего чата."""
    await upd.message.reply_text(
        f"💬 Chat ID: `{upd.effective_chat.id}`\n"
        f"👤 User ID: `{upd.effective_user.id}`",
        parse_mode="Markdown",
    )


async def cmd_cancel(upd: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Команда /cancel — отмена текущего действия."""
    ctx.user_data.clear()
    await upd.message.reply_text("❌ Действие отменено.", reply_markup=KB_MENU)
    return MENU


# ═══════════════════════════════════════════════
#  РОУТЕР ГЛАВНОГО МЕНЮ
# ═══════════════════════════════════════════════

async def menu_router(upd: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Обрабатывает нажатия кнопок главного меню."""
    text = upd.message.text

    if "Новый" in text:
        await upd.message.reply_text(
            "📝 Введите тикер монеты\n"
            "(например: `BTCUSDT`, `ETHUSDT`, `SOLUSDT`):",
            parse_mode="Markdown",
        )
        return S_ADD_SYM

    if "Статус" in text:
        return await _show_status(upd)

    if "Редактор" in text:
        return await _show_editor(upd)

    return MENU


# ─── Статус мониторинга ────────────────────────

async def _show_status(upd: Update) -> int:
    """Показать все активные мониторинги."""
    if not monitors:
        await upd.message.reply_text(
            "📭 Нет активных мониторингов.",
            reply_markup=KB_MENU,
        )
        return MENU

    prices = await prices_all()
    lines = []
    for i, m in enumerate(monitors.values(), 1):
        cur = prices.get(m["symbol"], "—")
        d = "⬆️" if m["direction"] == "above" else "⬇️"
        lines.append(
            f"{i}. `{m['symbol']}` {d}\n"
            f"    Цель: `{m['price']}`  |  Сейчас: `{cur}`"
        )

    await upd.message.reply_text(
        "📊 *Активные мониторинги:*\n\n" + "\n\n".join(lines),
        parse_mode="Markdown",
        reply_markup=KB_MENU,
    )
    return MENU


# ─── Редактор: список мониторингов ─────────────

async def _show_editor(upd: Update) -> int:
    """Показать список мониторингов для редактирования."""
    if not monitors:
        await upd.message.reply_text(
            "📭 Нечего редактировать.",
            reply_markup=KB_MENU,
        )
        return MENU

    kb = []
    for mid, m in monitors.items():
        d = "⬆️" if m["direction"] == "above" else "⬇️"
        kb.append([
            InlineKeyboardButton(
                f"{m['symbol']} {d} {m['price']}",
                callback_data=f"s_{mid}",
            )
        ])
    kb.append([InlineKeyboardButton("◀️ Назад", callback_data="s_back")])

    await upd.message.reply_text(
        "✏️ *Выберите мониторинг для редактирования:*",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(kb),
    )
    return S_ED_SEL


# ═══════════════════════════════════════════════
#  ДОБАВЛЕНИЕ МОНИТОРИНГА (3 шага)
# ═══════════════════════════════════════════════

async def add_step_symbol(upd: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Шаг 1: ввод тикера монеты."""
    symbol = upd.message.text.strip().upper()

    # Проверяем, существует ли монета на Binance Futures
    price = await price_one(symbol)
    if price is None:
        await upd.message.reply_text(
            f"❌ Монета `{symbol}` не найдена на Binance Futures.\n\n"
            f"Убедитесь, что вводите правильный тикер (например `BTCUSDT`).\n"
            f"Попробуйте ещё раз:",
            parse_mode="Markdown",
        )
        return S_ADD_SYM

    ctx.user_data["add"] = {"symbol": symbol}

    await upd.message.reply_text(
        f"✅ Монета найдена: `{symbol}`\n"
        f"📈 Текущая цена: `{price}`\n\n"
        f"Введите *целевую цену*:",
        parse_mode="Markdown",
    )
    return S_ADD_PRICE


async def add_step_price(upd: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Шаг 2: ввод целевой цены."""
    try:
        target = float(upd.message.text.replace(",", ".").strip())
        if target <= 0:
            raise ValueError
    except ValueError:
        await upd.message.reply_text("❌ Введите корректное положительное число:")
        return S_ADD_PRICE

    ctx.user_data["add"]["price"] = target

    await upd.message.reply_text(
        f"💰 Целевая цена: `{target}`\n\n"
        f"Выберите направление:\n"
        f"⬆️ — уведомить когда цена *≥ {target}*\n"
        f"⬇️ — уведомить когда цена *≤ {target}*",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("⬆️ Выше / равна", callback_data="d_above"),
            InlineKeyboardButton("⬇️ Ниже / равна", callback_data="d_below"),
        ]]),
    )
    return S_ADD_DIR


async def add_step_direction(upd: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Шаг 3: выбор направления."""
    query = upd.callback_query
    await query.answer()

    direction = "above" if query.data == "d_above" else "below"
    add_data = ctx.user_data.pop("add")

    # Создаём мониторинг
    mid = uuid.uuid4().hex[:8]
    monitors[mid] = {
        "symbol": add_data["symbol"],
        "price": add_data["price"],
        "direction": direction,
    }
    save()

    d = "⬆️ выше/равна" if direction == "above" else "⬇️ ниже/равна"

    await query.edit_message_text(
        f"✅ *Мониторинг создан!*\n\n"
        f"📌 Монета: `{add_data['symbol']}`\n"
        f"🎯 Цель: `{add_data['price']}`\n"
        f"📐 Направление: {d}\n\n"
        f"При достижении цели в группу будет отправлено `/gm`",
        parse_mode="Markdown",
    )

    # Возвращаем клавиатуру меню
    await ctx.bot.send_message(
        query.from_user.id,
        "Выберите действие ↓",
        reply_markup=KB_MENU,
    )
    return MENU


# ═══════════════════════════════════════════════
#  РЕДАКТОР МОНИТОРИНГА
# ═══════════════════════════════════════════════

async def editor_select(upd: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Выбор мониторинга из списка."""
    query = upd.callback_query
    await query.answer()

    if query.data == "s_back":
        await query.edit_message_text("↩️ Возврат в меню.")
        return MENU

    mid = query.data.removeprefix("s_")
    if mid not in monitors:
        await query.edit_message_text("❌ Мониторинг не найден.")
        return MENU

    ctx.user_data["eid"] = mid
    m = monitors[mid]
    d = "⬆️ Выше" if m["direction"] == "above" else "⬇️ Ниже"

    await query.edit_message_text(
        f"✏️ *Редактирование мониторинга:*\n\n"
        f"📌 Монета: `{m['symbol']}`\n"
        f"🎯 Цена: `{m['price']}`\n"
        f"📐 Направление: {d}\n\n"
        f"Что хотите изменить?",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("📝 Изменить тикер",       callback_data="a_sym")],
            [InlineKeyboardButton("💰 Изменить цену",        callback_data="a_prc")],
            [InlineKeyboardButton("🔄 Сменить направление",  callback_data="a_flip")],
            [InlineKeyboardButton("🗑 Удалить мониторинг",   callback_data="a_del")],
            [InlineKeyboardButton("◀️ Назад",                callback_data="a_back")],
        ]),
    )
    return S_ED_ACT


async def editor_action(upd: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Обработка выбранного действия в редакторе."""
    query = upd.callback_query
    await query.answer()
    mid = ctx.user_data.get("eid")

    if query.data == "a_back":
        await query.edit_message_text("↩️ Возврат в меню.")
        return MENU

    if mid not in monitors:
        await query.edit_message_text("❌ Мониторинг не найден.")
        return MENU

    # ── Удалить ──
    if query.data == "a_del":
        sym = monitors.pop(mid)["symbol"]
        save()
        await query.edit_message_text(
            f"🗑 Мониторинг `{sym}` удалён.",
            parse_mode="Markdown",
        )
        return MENU

    # ── Сменить направление ──
    if query.data == "a_flip":
        old = monitors[mid]["direction"]
        monitors[mid]["direction"] = "below" if old == "above" else "above"
        save()
        new_d = "⬆️ Выше" if monitors[mid]["direction"] == "above" else "⬇️ Ниже"
        await query.edit_message_text(
            f"🔄 Направление изменено → {new_d}",
            parse_mode="Markdown",
        )
        return MENU

    # ── Изменить тикер ──
    if query.data == "a_sym":
        ctx.user_data["ef"] = "symbol"
        await query.edit_message_text("📝 Введите новый тикер монеты:")
        return S_ED_VAL

    # ── Изменить цену ──
    if query.data == "a_prc":
        ctx.user_data["ef"] = "price"
        await query.edit_message_text("💰 Введите новую целевую цену:")
        return S_ED_VAL

    return MENU


async def editor_value(upd: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Ввод нового значения при редактировании."""
    mid = ctx.user_data.get("eid")
    field = ctx.user_data.get("ef")

    if mid not in monitors:
        await upd.message.reply_text(
            "❌ Мониторинг не найден.",
            reply_markup=KB_MENU,
        )
        return MENU

    if field == "symbol":
        symbol = upd.message.text.strip().upper()
        price = await price_one(symbol)
        if price is None:
            await upd.message.reply_text(
                f"❌ `{symbol}` не найден на Binance Futures.\n"
                f"Попробуйте ещё раз:",
                parse_mode="Markdown",
            )
            return S_ED_VAL

        monitors[mid]["symbol"] = symbol
        save()
        await upd.message.reply_text(
            f"✅ Тикер изменён → `{symbol}` (цена: `{price}`)",
            parse_mode="Markdown",
            reply_markup=KB_MENU,
        )

    elif field == "price":
        try:
            new_price = float(upd.message.text.replace(",", ".").strip())
            if new_price <= 0:
                raise ValueError
        except ValueError:
            await upd.message.reply_text("❌ Введите корректное число:")
            return S_ED_VAL

        monitors[mid]["price"] = new_price
        save()
        await upd.message.reply_text(
            f"✅ Целевая цена изменена → `{new_price}`",
            parse_mode="Markdown",
            reply_markup=KB_MENU,
        )

    return MENU


# ═══════════════════════════════════════════════
#  ЗАПУСК БОТА
# ═══════════════════════════════════════════════

# ═══════════════════════════════════════════════
#  ЗАПУСК БОТА
# ═══════════════════════════════════════════════

def main():
    # Загружаем сохранённые мониторинги
    load()
    logger.info("Загружено мониторингов: %d", len(monitors))

    # Создаём приложение
    app = Application.builder().token(BOT_TOKEN).build()

    # ── Основной диалог ──
    conv = ConversationHandler(
        entry_points=[
            CommandHandler("start", cmd_start),
        ],
        states={
            MENU: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, menu_router),
            ],
            # Добавление
            S_ADD_SYM: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_step_symbol),
            ],
            S_ADD_PRICE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_step_price),
            ],
            S_ADD_DIR: [
                CallbackQueryHandler(add_step_direction, pattern=r"^d_"),
            ],
            # Редактор
            S_ED_SEL: [
                CallbackQueryHandler(editor_select, pattern=r"^s_"),
            ],
            S_ED_ACT: [
                CallbackQueryHandler(editor_action, pattern=r"^a_"),
            ],
            S_ED_VAL: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, editor_value),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cmd_cancel),
            CommandHandler("start", cmd_start),
        ],
        per_message=False,  # <-- убирает предупреждение
    )
    app.add_handler(conv)

    # Команда /chatid (работает везде, включая группы)
    app.add_handler(CommandHandler("chatid", cmd_chatid))

    # ── Фоновая проверка цен ──
    job_queue = app.job_queue
    job_queue.run_repeating(
        job_check,
        interval=CHECK_INTERVAL,
        first=10,
        name="price_checker",
    )

    logger.info("🚀 Бот запущен!")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    import asyncio

    # Фикс для Python 3.12+ / 3.14
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    main()