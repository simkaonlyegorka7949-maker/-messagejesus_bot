import os
import sqlite3
import time

import telebot
from telebot.types import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice

BOT_TOKEN = os.environ["BOT_TOKEN"]
PAYMENT_TOKEN = os.getenv("PAYMENT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID") or "8462035905")

# На BotHost папка /app/data сохраняется при обновлении кода
DATA_DIR = "/app/data" if os.path.isdir("/app/data") else "."
DB_FILE = os.path.join(DATA_DIR, "users.db")

bot = telebot.TeleBot(BOT_TOKEN)


# ---------- база пользователей ----------

def db_run(sql, params=()):
    con = sqlite3.connect(DB_FILE)
    try:
        with con:
            return con.execute(sql, params).fetchall()
    finally:
        con.close()


def db_add(chat_id):
    db_run("INSERT OR IGNORE INTO users (chat_id) VALUES (?)", (chat_id,))


def db_all():
    return [row[0] for row in db_run("SELECT chat_id FROM users")]


def db_remove(chat_id):
    db_run("DELETE FROM users WHERE chat_id = ?", (chat_id,))


db_run("CREATE TABLE IF NOT EXISTS users (chat_id INTEGER PRIMARY KEY)")


# ---------- тексты ----------

ABOUT = ("Мир вам! 🙏\n\n"
         "Это служение распространения Слова Божьего.\n\n"
         "🙏 Молитвенная нужда: бесплатно. Напишите нам, "
         "и служители будут молиться за ваши нужды.\n\n"
         "❤️ Поддержать служение: добровольно, 100, 300, 500 или 1000 ₽.\n\n"
         "Молитва не зависит от пожертвования. Выберите кнопку ниже 👇")


PROJECT = ("🕊 Благое Дело\n\n"
           "Мы хотим, чтобы Слово Божье дошло до каждого, кто его ищет, "
           "и чтобы человек в трудную минуту знал: о нём помолятся.\n\n"
           "❤️ Зачем нужны пожертвования?\n"
           "Они идут на распространение Слова Божьего. "
           "Даже небольшая сумма помогает служению продолжаться.\n\n"
           "📖 «Каждый уделяй по расположению сердца, не с огорчением и не с принуждением; "
           "ибо доброхотно дающего любит Бог» (2 Кор. 9:7)\n\n"
           "🤲 Давайте столько, сколько подсказывает сердце. Если сейчас нет возможности, "
           "это не беда: молитвенная нужда принимается бесплатно.\n\n"
           "🙏 Благодарим вас и молимся о вас!")


def menu():
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("❤️ Пожертвовать", callback_data="donate"),
           InlineKeyboardButton("🙏 Написать молитвенную нужду", callback_data="prayer"),
           InlineKeyboardButton("ℹ️ О проекте", callback_data="about"))
    return kb


# ---------- обработчики ----------

@bot.message_handler(commands=["start"])
def start(m):
    db_add(m.chat.id)
    bot.clear_step_handler_by_chat_id(m.chat.id)
    bot.send_message(m.chat.id, ABOUT, reply_markup=menu())


@bot.message_handler(commands=["id"])
def my_id(m):
    bot.send_message(m.chat.id, f"Ваш ID: {m.from_user.id}")


@bot.message_handler(commands=["count"])
def count(m):
    if m.from_user.id != ADMIN_ID:
        return
    bot.send_message(m.chat.id, f"Людей в базе: {len(db_all())}")


@bot.message_handler(commands=["broadcast"])
def broadcast(m):
    if m.from_user.id != ADMIN_ID:
        return
    parts = m.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.send_message(m.chat.id, "Напишите так: /broadcast Текст сообщения")
        return
    text = parts[1].strip()

    sent = 0
    failed = 0
    for chat_id in db_all():
        try:
            bot.send_message(chat_id, text)
            sent += 1
        except telebot.apihelper.ApiTelegramException as e:
            failed += 1
            if e.error_code == 403:
                # человек заблокировал бота, убираем из списка
                db_remove(chat_id)
            elif e.error_code == 429:
                time.sleep(5)
        except Exception:
            failed += 1
        time.sleep(0.05)

    bot.send_message(m.chat.id, f"Готово. Отправлено: {sent}, не дошло: {failed}")


@bot.callback_query_handler(func=lambda c: True)
def buttons(c):
    chat = c.message.chat.id
    db_add(chat)
    bot.answer_callback_query(c.id)
    bot.clear_step_handler_by_chat_id(chat)

    if c.data == "about":
        bot.send_message(chat, PROJECT, reply_markup=menu())
    elif c.data == "donate":
        kb = InlineKeyboardMarkup(row_width=2)
        kb.add(*[InlineKeyboardButton(f"{s} ₽", callback_data=f"pay:{s}")
                 for s in (100, 300, 500, 1000)])
        bot.send_message(chat, "Выберите сумму:", reply_markup=kb)
    elif c.data.startswith("pay:"):
        if not PAYMENT_TOKEN:
            bot.send_message(chat, "Оплата пока не подключена.")
            return
        amount = int(c.data.split(":")[1])
        bot.send_invoice(
            chat, title="Пожертвование",
            description="Добровольное пожертвование на распространение Слова Божьего",
            invoice_payload=f"donation:{amount}", provider_token=PAYMENT_TOKEN,
            currency="RUB", prices=[LabeledPrice("Пожертвование", amount * 100)])
    elif c.data == "prayer":
        msg = bot.send_message(chat, "🙏 Напишите вашу нужду одним сообщением.\n\n"
                               "Её получат наши служители, и мы помолимся о ней.\n\n"
                               "Чтобы выйти, нажмите /start")
        bot.register_next_step_handler(msg, save_prayer)


def save_prayer(m):
    if m.text and m.text.startswith("/"):
        start(m)
        return
    if not ADMIN_ID:
        bot.send_message(m.chat.id, "Приём нужд пока не настроен.")
        return
    name = f"@{m.from_user.username}" if m.from_user.username else m.from_user.full_name
    bot.send_message(ADMIN_ID, f"🙏 Нужда от {name}:")
    bot.copy_message(ADMIN_ID, m.chat.id, m.message_id)
    bot.send_message(m.chat.id, "Ваша нужда передана. Мир вам!", reply_markup=menu())


@bot.pre_checkout_query_handler(func=lambda q: True)
def pre_checkout(q):
    bot.answer_pre_checkout_query(q.id, ok=True)


@bot.message_handler(content_types=["successful_payment"])
def paid(m):
    bot.send_message(m.chat.id, "Благодарим за поддержку! Благослови вас Бог.",
                     reply_markup=menu())


@bot.message_handler(func=lambda m: True)
def fallback(m):
    db_add(m.chat.id)
    bot.send_message(m.chat.id, "Выберите действие:", reply_markup=menu())


print("Бот запущен")
bot.infinity_polling()
