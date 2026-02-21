import os
import re
import csv
import sqlite3
from datetime import datetime

from dotenv import load_dotenv
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    ConversationHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

DB_PATH = "leads.db"

# States
LEAD_NAME, LEAD_PHONE, QUESTION_TEXT = range(3)

PHONE_RE = re.compile(r"^\+?\d[\d\s\-\(\)]{7,}$")


def db_init():
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                user_id INTEGER,
                username TEXT,
                name TEXT,
                phone TEXT,
                question TEXT
            )
            """
        )
        conn.commit()


def db_add_lead(user_id, username, name, phone, question=None):
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO leads (created_at, user_id, username, name, phone, question)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (datetime.now().isoformat(timespec="seconds"), user_id, username, name, phone, question),
        )
        conn.commit()


def db_count_leads() -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM leads")
        (cnt,) = cur.fetchone()
        return int(cnt)


def db_export_csv(path="leads_export.csv") -> str:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        cur.execute("SELECT id, created_at, user_id, username, name, phone, question FROM leads ORDER BY id DESC")
        rows = cur.fetchall()

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "created_at", "user_id", "username", "name", "phone", "question"])
        writer.writerows(rows)

    return path


def main_menu() -> InlineKeyboardMarkup:
    kb = [
        [InlineKeyboardButton("📝 Оставить заявку", callback_data="lead")],
        [InlineKeyboardButton("💰 Узнать цену", callback_data="price")],
        [InlineKeyboardButton("❓ Задать вопрос", callback_data="question")],
    ]
    return InlineKeyboardMarkup(kb)


def is_admin(update: Update) -> bool:
    uid = update.effective_user.id if update.effective_user else 0
    return uid == ADMIN_ID


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "👋 Привет! Я бот для приема заявок.\n\n"
        "Выберите действие ниже:"
    )
    await update.message.reply_text(text, reply_markup=main_menu())


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "Команды:\n"
        "/start — меню\n"
        "/cancel — отмена текущего действия\n\n"
        "Админ-команды:\n"
        "/stats — статистика заявок\n"
        "/export — выгрузка заявок в CSV"
    )
    await update.message.reply_text(text)


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("✅ Действие отменено. Возвращаю в меню.", reply_markup=main_menu())
    return ConversationHandler.END


async def on_menu_click(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "lead":
        await query.message.reply_text("Введите ваше имя:")
        return LEAD_NAME

    if query.data == "price":
        await query.message.reply_text(
            "💰 Примерные цены:\n"
            "— Простой бот: от 4 000 ₽\n"
            "— Бот с заявками/таблицей: от 6 000 ₽\n"
            "— Бот с БД/админкой: от 10 000 ₽\n\n"
            "Хотите — нажмите «📝 Оставить заявку» и я передам админу."
        )
        return ConversationHandler.END

    if query.data == "question":
        await query.message.reply_text("Напишите ваш вопрос одним сообщением:")
        return QUESTION_TEXT

    return ConversationHandler.END


async def lead_get_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = (update.message.text or "").strip()
    if len(name) < 2:
        await update.message.reply_text("Имя слишком короткое. Введите имя ещё раз:")
        return LEAD_NAME

    context.user_data["lead_name"] = name
    await update.message.reply_text("Введите телефон (например: +79991234567):")
    return LEAD_PHONE


async def lead_get_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    phone = (update.message.text or "").strip()

    if not PHONE_RE.match(phone):
        await update.message.reply_text(
            "Телефон выглядит некорректно.\n"
            "Пример: +79991234567\n"
            "Введите телефон ещё раз:"
        )
        return LEAD_PHONE

    user = update.effective_user
    name = context.user_data.get("lead_name", "—")

    # save to db
    db_add_lead(
        user_id=user.id,
        username=user.username,
        name=name,
        phone=phone,
        question=None,
    )

    # notify admin
    msg = (
        "🆕 Новая заявка\n"
        f"Имя: {name}\n"
        f"Телефон: {phone}\n"
        f"User: @{user.username}" if user.username else f"User ID: {user.id}"
    )
    try:
        await context.bot.send_message(chat_id=ADMIN_ID, text=msg)
    except Exception:
        # не валим бота, просто продолжаем
        pass

    await update.message.reply_text("✅ Спасибо! Заявка принята. Я передал её админу.", reply_markup=main_menu())
    context.user_data.clear()
    return ConversationHandler.END


async def question_get_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = (update.message.text or "").strip()
    if len(q) < 5:
        await update.message.reply_text("Слишком коротко. Напишите вопрос подробнее:")
        return QUESTION_TEXT

    user = update.effective_user
    # сохраняем как lead без телефона
    db_add_lead(
        user_id=user.id,
        username=user.username,
        name="(вопрос)",
        phone="—",
        question=q,
    )

    msg = (
        "❓ Вопрос от пользователя\n"
        f"Текст: {q}\n"
        + (f"User: @{user.username}" if user.username else f"User ID: {user.id}")
    )
    try:
        await context.bot.send_message(chat_id=ADMIN_ID, text=msg)
    except Exception:
        pass

    await update.message.reply_text("✅ Вопрос отправлен админу. Скоро ответим.", reply_markup=main_menu())
    return ConversationHandler.END


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return

    cnt = db_count_leads()
    await update.message.reply_text(f"📊 Всего заявок в базе: {cnt}")


async def export_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return

    path = db_export_csv()
    await update.message.reply_document(document=open(path, "rb"), filename=path)


def build_app():
    if not TOKEN or ADMIN_ID == 0:
        raise RuntimeError("Не задан BOT_TOKEN или ADMIN_ID в .env")

    db_init()

    app = ApplicationBuilder().token(TOKEN).build()

    conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(on_menu_click)],
        states={
            LEAD_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, lead_get_name)],
            LEAD_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, lead_get_phone)],
            QUESTION_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, question_get_text)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True,
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("export", export_cmd))
    app.add_handler(conv)

    return app


if __name__ == "__main__":
    application = build_app()
    application.run_polling()
