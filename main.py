import os
import sqlite3
import time

import telebot
from telebot.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, LabeledPrice, ReplyKeyboardMarkup

BOT_TOKEN = os.environ["BOT_TOKEN"]
PAYMENT_TOKEN = os.getenv("PAYMENT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID") or "8462035905")

# На BotHost папка /app/data сохраняется при обновлении кода
DATA_DIR = "/app/data" if os.path.isdir("/app/data") else "."
DB_FILE = os.path.join(DATA_DIR, "users.db")

# Суммы, которые можно добавить кнопками под рассылкой
AMOUNTS = (100, 200, 300, 500, 1000)

bot = telebot.TeleBot(BOT_TOKEN)


# ---------- база ----------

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


def set_waiting(chat_id, waiting):
    if waiting:
        db_run("INSERT OR IGNORE INTO waiting (chat_id) VALUES (?)", (chat_id,))
    else:
        db_run("DELETE FROM waiting WHERE chat_id = ?", (chat_id,))


def is_waiting(chat_id):
    return bool(db_run("SELECT 1 FROM waiting WHERE chat_id = ?", (chat_id,)))


# Черновик рассылки администратора (одна строка)
def get_draft():
    rows = db_run("SELECT step, msg_id, amounts FROM draft WHERE id = 1")
    return rows[0] if rows else None


def set_draft(step, msg_id=0, amounts=""):
    db_run("INSERT OR REPLACE INTO draft (id, step, msg_id, amounts) VALUES (1, ?, ?, ?)",
           (step, msg_id, amounts))


def clear_draft():
    db_run("DELETE FROM draft WHERE id = 1")


def parse_amounts(s):
    return [int(x) for x in s.split(",") if x]


db_run("CREATE TABLE IF NOT EXISTS users (chat_id INTEGER PRIMARY KEY)")
db_run("CREATE TABLE IF NOT EXISTS waiting (chat_id INTEGER PRIMARY KEY)")
db_run("CREATE TABLE IF NOT EXISTS draft (id INTEGER PRIMARY KEY, step TEXT, msg_id INTEGER, amounts TEXT)")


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


# ---------- кнопки меню внизу экрана ----------

BTN_DONATE = "❤️ Пожертвовать"
BTN_PRAYER = "🙏 Молитвенная нужда"
BTN_ABOUT = "ℹ️ О проекте"
BTN_BACK = "⬅️ Назад"
BTN_SEND = "📣 Рассылка"
BTN_COUNT = "👥 Сколько людей"
BTN_AS_USER = "👀 Меню людей"
BUTTONS = (BTN_DONATE, BTN_PRAYER, BTN_ABOUT, BTN_BACK, BTN_SEND, BTN_COUNT, BTN_AS_USER)


def user_kb():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton(BTN_DONATE))
    kb.row(KeyboardButton(BTN_PRAYER))
    kb.row(KeyboardButton(BTN_ABOUT), KeyboardButton(BTN_BACK))
    return kb


def admin_kb():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton(BTN_SEND), KeyboardButton(BTN_COUNT))
    kb.row(KeyboardButton(BTN_AS_USER))
    return kb


def home_kb(user_id):
    return admin_kb() if user_id == ADMIN_ID else user_kb()


def show_donate(chat):
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(*[InlineKeyboardButton(f"{s} ₽", callback_data=f"pay:{s}")
             for s in (50, 100, 300, 500, 1000)])
    bot.send_message(chat, "Выберите сумму:", reply_markup=kb)


def show_prayer(chat):
    set_waiting(chat, True)
    bot.send_message(chat, "🙏 Напишите вашу нужду одним сообщением.\n\n"
                     "Её получат наши служители, и мы помолимся о ней.\n\n"
                     "Чтобы выйти, нажмите «Назад»")


def ask_broadcast(chat):
    set_draft("wait_msg")
    bot.send_message(chat, "📣 Пришлите сообщение для рассылки: текст, фото, видео или файл.\n\n"
                     "Чтобы отменить, нажмите /admin")


def admin_menu():
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("📣 Рассылка", callback_data="adm:broadcast"),
           InlineKeyboardButton("👥 Сколько людей", callback_data="adm:count"))
    return kb


def picker_kb(selected):
    # Кнопки выбора сумм для рассылки, отмеченные помечены галочкой
    kb = InlineKeyboardMarkup(row_width=3)
    kb.add(*[InlineKeyboardButton(("✅ " if a in selected else "") + f"{a} ₽",
                                  callback_data=f"adm:t:{a}") for a in AMOUNTS])
    kb.row(InlineKeyboardButton("👁 Предпросмотр", callback_data="adm:preview"))
    kb.row(InlineKeyboardButton("🚀 Отправить всем", callback_data="adm:send"),
           InlineKeyboardButton("✖ Отмена", callback_data="adm:cancel"))
    return kb


def donate_kb(selected):
    # Кнопки под рассылкой: нажал и сразу пришёл счёт ЮKassa (обработчик pay:)
    if not selected:
        return None
    kb = InlineKeyboardMarkup(row_width=3)
    kb.add(*[InlineKeyboardButton(f"❤️ {a} ₽", callback_data=f"pay:{a}") for a in selected])
    return kb


# ---------- отправка с повторами ----------

def deliver(chat_id, action):
    # При 429 ждём и повторяем тому же человеку, при 403 убираем из списка
    for attempt in range(3):
        try:
            action()
            return True
        except telebot.apihelper.ApiTelegramException as e:
            if e.error_code == 429:
                wait = 5
                try:
                    wait = int(e.result_json["parameters"]["retry_after"]) + 1
                except Exception:
                    pass
                time.sleep(wait)
                continue
            if e.error_code == 403:
                db_remove(chat_id)
            return False
        except Exception:
            return False
    return False


def run_broadcast(report_chat, action_for):
    sent = 0
    failed = 0
    for chat_id in db_all():
        if deliver(chat_id, action_for(chat_id)):
            sent += 1
        else:
            failed += 1
        time.sleep(0.05)
    bot.send_message(report_chat, f"Готово. Отправлено: {sent}, не дошло: {failed}",
                     reply_markup=admin_menu())


# ---------- обработчики ----------

@bot.message_handler(commands=["start"])
def start(m):
    db_add(m.chat.id)
    set_waiting(m.chat.id, False)
    if m.from_user.id == ADMIN_ID:
        clear_draft()
    bot.send_message(m.chat.id, ABOUT, reply_markup=home_kb(m.from_user.id))


@bot.message_handler(commands=["id"])
def my_id(m):
    bot.send_message(m.chat.id, f"Ваш ID: {m.from_user.id}")


@bot.message_handler(commands=["admin"])
def admin(m):
    if m.from_user.id != ADMIN_ID:
        return
    clear_draft()
    bot.send_message(m.chat.id, "Меню администратора:", reply_markup=admin_kb())


@bot.message_handler(commands=["count"])
def count(m):
    if m.from_user.id != ADMIN_ID:
        return
    bot.send_message(m.chat.id, f"Людей в базе: {len(db_all())}")


@bot.message_handler(commands=["broadcast"])
def broadcast(m):
    # Быстрая текстовая рассылка без кнопок: /broadcast Текст
    if m.from_user.id != ADMIN_ID:
        return
    parts = m.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.send_message(m.chat.id, "Напишите так: /broadcast Текст сообщения\n"
                         "Или откройте /admin для рассылки с кнопками.")
        return
    text = parts[1].strip()
    run_broadcast(m.chat.id, lambda cid: (lambda: bot.send_message(cid, text)))


def admin_buttons(c):
    if c.from_user.id != ADMIN_ID:
        return
    chat = c.message.chat.id
    parts = c.data.split(":")
    action = parts[1]

    if action == "count":
        bot.send_message(chat, f"Людей в базе: {len(db_all())}", reply_markup=admin_menu())
        return
    if action == "broadcast":
        ask_broadcast(chat)
        return

    draft = get_draft()
    if not draft or draft[0] != "choose":
        bot.send_message(chat, "Черновика рассылки нет. Откройте /admin")
        return
    _, msg_id, amounts = draft
    selected = parse_amounts(amounts)

    if action == "t":
        a = int(parts[2])
        if a in selected:
            selected.remove(a)
        elif a in AMOUNTS:
            selected.append(a)
        selected.sort()
        set_draft("choose", msg_id, ",".join(str(x) for x in selected))
        bot.edit_message_reply_markup(chat, c.message.message_id, reply_markup=picker_kb(selected))
    elif action == "preview":
        bot.send_message(chat, "Так увидят люди:")
        bot.copy_message(chat, ADMIN_ID, msg_id, reply_markup=donate_kb(selected))
    elif action == "cancel":
        clear_draft()
        bot.send_message(chat, "Рассылка отменена.", reply_markup=admin_menu())
    elif action == "send":
        clear_draft()  # чтобы повторное нажатие не отправило второй раз
        kb = donate_kb(selected)
        bot.send_message(chat, f"Отправляю {len(db_all())} людям...")
        run_broadcast(chat, lambda cid: (lambda: bot.copy_message(cid, ADMIN_ID, msg_id, reply_markup=kb)))


@bot.callback_query_handler(func=lambda c: True)
def buttons(c):
    bot.answer_callback_query(c.id)
    if c.data.startswith("adm:"):
        admin_buttons(c)
        return

    chat = c.message.chat.id
    db_add(chat)
    set_waiting(chat, False)

    if c.data == "about":
        bot.send_message(chat, PROJECT)
    elif c.data == "donate":
        show_donate(chat)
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
        show_prayer(chat)


MEDIA = ["text", "photo", "video", "document", "audio", "voice", "animation", "video_note"]


# Нажатия кнопок меню
@bot.message_handler(func=lambda m: m.text in BUTTONS)
def menu_button(m):
    chat = m.chat.id
    is_admin = m.from_user.id == ADMIN_ID
    db_add(chat)
    set_waiting(chat, False)
    if is_admin:
        clear_draft()

    if m.text == BTN_DONATE:
        show_donate(chat)
    elif m.text == BTN_PRAYER:
        show_prayer(chat)
    elif m.text == BTN_ABOUT:
        bot.send_message(chat, PROJECT)
    elif m.text == BTN_AS_USER:
        bot.send_message(chat, "Так видят люди. «Назад» вернёт ваше меню.", reply_markup=user_kb())
    elif m.text == BTN_SEND and is_admin:
        ask_broadcast(chat)
    elif m.text == BTN_COUNT and is_admin:
        bot.send_message(chat, f"Людей в базе: {len(db_all())}")
    else:
        bot.send_message(chat, "Главное меню 👇", reply_markup=home_kb(m.from_user.id))


# Администратор прислал сообщение для рассылки
@bot.message_handler(func=lambda m: m.from_user.id == ADMIN_ID and (get_draft() or [""])[0] == "wait_msg",
                     content_types=MEDIA)
def draft_message(m):
    set_draft("choose", m.message_id, "")
    bot.send_message(m.chat.id,
                     "Сообщение принято. Отметьте суммы, которые будут кнопками под ним "
                     "(можно не отмечать). Потом нажмите «Отправить всем».",
                     reply_markup=picker_kb([]))


# Приём молитвенной нужды по состоянию из базы, с проверкой ошибок
@bot.message_handler(func=lambda m: is_waiting(m.chat.id),
                     content_types=["text", "photo", "voice", "audio", "video", "document"])
def save_prayer(m):
    if m.text and m.text.startswith("/"):
        start(m)
        return
    name = f"@{m.from_user.username}" if m.from_user.username else m.from_user.full_name
    try:
        bot.send_message(ADMIN_ID, f"🙏 Нужда от {name}:")
        bot.copy_message(ADMIN_ID, m.chat.id, m.message_id)
    except Exception as e:
        print(f"Не удалось передать нужду администратору: {e}")
        bot.send_message(m.chat.id,
                         "Не получилось передать нужду. Попробуйте, пожалуйста, ещё раз чуть позже.",
                         reply_markup=home_kb(m.from_user.id))
        return
    set_waiting(m.chat.id, False)
    bot.send_message(m.chat.id, "Ваша нужда передана. Мир вам!", reply_markup=home_kb(m.from_user.id))


@bot.pre_checkout_query_handler(func=lambda q: True)
def pre_checkout(q):
    bot.answer_pre_checkout_query(q.id, ok=True)


@bot.message_handler(content_types=["successful_payment"])
def paid(m):
    bot.send_message(m.chat.id, "Благодарим за поддержку! Благослови вас Бог.",
                     reply_markup=home_kb(m.from_user.id))


@bot.message_handler(func=lambda m: True)
def fallback(m):
    db_add(m.chat.id)
    bot.send_message(m.chat.id, "Выберите действие:", reply_markup=home_kb(m.from_user.id))


print("Бот запущен")
bot.infinity_polling()
