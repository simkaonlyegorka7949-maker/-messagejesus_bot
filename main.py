import html
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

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


def db_add(chat_id, user=None):
    db_run("INSERT OR IGNORE INTO users (chat_id) VALUES (?)", (chat_id,))
    if user is not None:
        db_run("UPDATE users SET name=?, username=? WHERE chat_id=?",
               (user.full_name, user.username, chat_id))
    db_run("DELETE FROM blocked WHERE chat_id = ?", (chat_id,))  # вернулся, значит не заблокировал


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
for _col in ("name TEXT", "username TEXT"):
    try:  # новые колонки, старые люди остаются в базе
        db_run(f"ALTER TABLE users ADD COLUMN {_col}")
    except sqlite3.OperationalError:
        pass
db_run("CREATE TABLE IF NOT EXISTS waiting (chat_id INTEGER PRIMARY KEY)")
db_run("CREATE TABLE IF NOT EXISTS draft (id INTEGER PRIMARY KEY, step TEXT, msg_id INTEGER, amounts TEXT)")
db_run("CREATE TABLE IF NOT EXISTS payments (charge_id TEXT PRIMARY KEY, chat_id INTEGER, "
       "rub INTEGER, created TEXT DEFAULT CURRENT_TIMESTAMP)")
db_run("CREATE TABLE IF NOT EXISTS prayers (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, "
       "created TEXT DEFAULT CURRENT_TIMESTAMP)")
try:  # текст нужды и имя, чтобы листать их в админке
    db_run("ALTER TABLE prayers ADD COLUMN text TEXT")
    db_run("ALTER TABLE prayers ADD COLUMN who TEXT")
except sqlite3.OperationalError:
    pass
db_run("CREATE TABLE IF NOT EXISTS helpers (chat_id INTEGER PRIMARY KEY)")
db_run("CREATE TABLE IF NOT EXISTS blocked (chat_id INTEGER PRIMARY KEY, "
       "created TEXT DEFAULT CURRENT_TIMESTAMP)")


def is_helper(user_id):
    return bool(db_run("SELECT 1 FROM helpers WHERE chat_id = ?", (user_id,)))


def is_staff(user_id):
    # главный администратор или помощник
    return user_id == ADMIN_ID or is_helper(user_id)


def helper_ids():
    return [row[0] for row in db_run("SELECT chat_id FROM helpers")]


def stats_text():
    one = lambda q: db_run(q)[0][0]
    today = "date(created, '+3 hours') = date('now', '+3 hours')"  # по Москве
    return ("📊 Статистика\n\n"
            f"👥 Людей в базе: {one('SELECT COUNT(*) FROM users')}\n"
            f"🚪 Заблокировали бота: {one('SELECT COUNT(*) FROM blocked')}\n\n"
            f"🙏 Нужд отправлено: {one('SELECT COUNT(*) FROM prayers')}"
            f" (сегодня {one(f'SELECT COUNT(*) FROM prayers WHERE {today}')})\n\n"
            f"❤️ Пожертвований: {one('SELECT COUNT(*) FROM payments')}\n"
            f"На сумму: {one('SELECT COALESCE(SUM(rub), 0) FROM payments')} ₽\n"
            f"За сегодня: {one(f'SELECT COALESCE(SUM(rub), 0) FROM payments WHERE {today}')} ₽")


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
BTN_STATS = "📊 Статистика"
BTN_USERS = "🔍 Просмотреть аккаунты"
BTN_PRAYERS = "🙏 Нужды"
BTN_ADD_ADMIN = "➕ Добавить администратора"
BUTTONS = (BTN_DONATE, BTN_PRAYER, BTN_ABOUT, BTN_BACK, BTN_SEND, BTN_COUNT, BTN_AS_USER,
           BTN_STATS, BTN_USERS, BTN_PRAYERS, BTN_ADD_ADMIN)


def user_kb():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton(BTN_DONATE))
    kb.row(KeyboardButton(BTN_PRAYER))
    kb.row(KeyboardButton(BTN_ABOUT), KeyboardButton(BTN_BACK))
    return kb


def admin_kb():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton(BTN_SEND), KeyboardButton(BTN_COUNT))
    kb.row(KeyboardButton(BTN_USERS), KeyboardButton(BTN_PRAYERS))
    kb.row(KeyboardButton(BTN_STATS), KeyboardButton(BTN_AS_USER))
    kb.row(KeyboardButton(BTN_ADD_ADMIN))
    return kb


def helper_kb():
    # У помощника только: сколько людей, статистика, меню людей, нужды
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton(BTN_COUNT), KeyboardButton(BTN_STATS))
    kb.row(KeyboardButton(BTN_PRAYERS), KeyboardButton(BTN_AS_USER))
    return kb


def home_kb(user_id):
    if user_id == ADMIN_ID:
        return admin_kb()
    if is_helper(user_id):
        return helper_kb()
    return user_kb()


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


def ask_add_admin(chat):
    db_run("INSERT OR REPLACE INTO draft (id, step, msg_id, amounts) VALUES (2, 'wait_admin_id', 0, '')")
    bot.send_message(chat, "Пришлите ID человека, которого нужно сделать администратором.\n\n"
                     "Свой ID человек может узнать у бота командой /id.\n"
                     "Чтобы убрать администратора, пришлите его ID со знаком минус, например -123456789.\n"
                     "Чтобы отменить, нажмите /admin")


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
                db_run("INSERT OR IGNORE INTO blocked (chat_id) VALUES (?)", (chat_id,))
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



# ---------- рассылка по расписанию (по Москве) ----------

MSK = timezone(timedelta(hours=3))

# (час, минута, ключ, текст)
SCHEDULE = (
    (7, 30, "morning",
     "Доброе утро! Сейчас наши служители молятся за ваши нужды. "
     "Пусть Господь благословит вас в этом дне."),
    (20, 30, "evening",
     "Мир вам! Ваши нужды услышаны, и наши служители сейчас молятся о них. "
     "Благослови вас Господь и ваш дом."),
)

db_run("CREATE TABLE IF NOT EXISTS schedule_log (slot TEXT, day TEXT, PRIMARY KEY (slot, day))")


def send_scheduled(text):
    for chat_id in db_all():
        deliver(chat_id, lambda cid=chat_id: bot.send_message(cid, text))
        time.sleep(0.05)


def scheduler_loop():
    # Раз в 20 секунд смотрим на часы. Запись в schedule_log защищает от повторной отправки
    while True:
        try:
            now = datetime.now(MSK)
            today = now.strftime("%Y-%m-%d")
            for hour, minute, key, text in SCHEDULE:
                due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                # окно 10 минут: если бот перезапустился чуть позже, всё равно отправим
                if due <= now < due + timedelta(minutes=10):
                    if not db_run("SELECT 1 FROM schedule_log WHERE slot=? AND day=?", (key, today)):
                        db_run("INSERT OR IGNORE INTO schedule_log (slot, day) VALUES (?, ?)", (key, today))
                        threading.Thread(target=send_scheduled, args=(text,), daemon=True).start()
        except Exception as e:
            print(f"Ошибка планировщика: {e}")
        time.sleep(20)


# ---------- обработчики ----------

@bot.message_handler(commands=["start"])
def start(m):
    db_add(m.chat.id, m.from_user)
    set_waiting(m.chat.id, False)
    if m.from_user.id == ADMIN_ID:
        clear_draft()
        db_run("DELETE FROM draft WHERE id = 2")
    bot.send_message(m.chat.id, ABOUT, reply_markup=home_kb(m.from_user.id))


@bot.message_handler(commands=["id"])
def my_id(m):
    bot.send_message(m.chat.id, f"Ваш ID: {m.from_user.id}")


@bot.message_handler(commands=["admin"])
def admin(m):
    if m.from_user.id != ADMIN_ID:
        return
    clear_draft()
    db_run("DELETE FROM draft WHERE id = 2")
    bot.send_message(m.chat.id, "Меню администратора:", reply_markup=admin_kb())


@bot.message_handler(commands=["stats"])
def stats(m):
    if is_staff(m.from_user.id):
        bot.send_message(m.chat.id, stats_text())


@bot.my_chat_member_handler()
def chat_member_changed(u):
    # человек заблокировал бота или разблокировал его
    if u.chat.type != "private":
        return
    if u.new_chat_member.status == "kicked":
        db_remove(u.chat.id)
        db_run("INSERT OR IGNORE INTO blocked (chat_id) VALUES (?)", (u.chat.id,))
    elif u.new_chat_member.status == "member":
        db_add(u.chat.id)


@bot.message_handler(commands=["count"])
def count(m):
    if not is_staff(m.from_user.id):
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


def show_user(chat, i, message_id=None):
    """Один человек из базы: имя, никнейм, id и ссылка. Листается стрелками."""
    total = db_run("SELECT COUNT(*) FROM users")[0][0]
    if not total:
        bot.send_message(chat, "В базе пока никого нет.")
        return
    i %= total
    chat_id, name, username = db_run(
        "SELECT chat_id, name, username FROM users ORDER BY rowid LIMIT 1 OFFSET ?", (i,))[0]
    if name is None:  # старый человек: спрашиваем у Телеграма
        try:
            info = bot.get_chat(chat_id)
            name = " ".join(x for x in (info.first_name, info.last_name) if x) or "без имени"
            username = info.username
            db_run("UPDATE users SET name=?, username=? WHERE chat_id=?", (name, username, chat_id))
        except Exception:
            name = "имя недоступно"
    who = f"@{username}" if username else "никнейма нет"
    text = (f"{i + 1} из {total}\n\n"
            f"👤 {html.escape(name)}\n{html.escape(who)}\nid {chat_id}\n\n"
            f'<a href="tg://user?id={chat_id}">Открыть профиль</a>')
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("⬅️", callback_data=f"adm:u:{i - 1}"),
           InlineKeyboardButton("➡️", callback_data=f"adm:u:{i + 1}"))
    if message_id:
        bot.edit_message_text(text, chat, message_id, parse_mode="HTML", reply_markup=kb)
    else:
        bot.send_message(chat, text, parse_mode="HTML", reply_markup=kb)


def show_prayers(chat, i, message_id=None):
    """Нужды, у которых есть текст. Листаются стрелками, посередине номер."""
    total = db_run("SELECT COUNT(*) FROM prayers WHERE text IS NOT NULL")[0][0]
    if not total:
        bot.send_message(chat, "Текстовых нужд пока нет.")
        return
    i %= total
    created, who, text = db_run(
        "SELECT datetime(created, '+3 hours'), who, text FROM prayers WHERE text IS NOT NULL "
        "ORDER BY id DESC LIMIT 1 OFFSET ?", (i,))[0]  # сначала самые новые
    body = (f"🙏 Нужда от {html.escape(who or 'без имени')}\n"
            f"{html.escape(created or '')} МСК\n\n{html.escape(text[:3800])}")
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("⬅️", callback_data=f"adm:p:{i - 1}"),
           InlineKeyboardButton(f"{i + 1} из {total}", callback_data="adm:noop"),
           InlineKeyboardButton("➡️", callback_data=f"adm:p:{i + 1}"))
    if message_id:
        bot.edit_message_text(body, chat, message_id, parse_mode="HTML", reply_markup=kb)
    else:
        bot.send_message(chat, body, parse_mode="HTML", reply_markup=kb)


def admin_buttons(c):
    if not is_staff(c.from_user.id):
        return
    chat = c.message.chat.id
    parts = c.data.split(":")
    action = parts[1]

    # помощник: только листание нужд
    if c.from_user.id != ADMIN_ID:
        if action == "p":
            show_prayers(chat, int(parts[2]), c.message.message_id)
        return

    if action == "u":
        show_user(chat, int(parts[2]), c.message.message_id)
        return
    if action == "p":
        show_prayers(chat, int(parts[2]), c.message.message_id)
        return
    if action == "noop":
        return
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
    db_add(chat, c.from_user)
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
    staff = is_staff(m.from_user.id)
    db_add(chat, m.from_user)
    set_waiting(chat, False)
    if is_admin:
        clear_draft()
        db_run("DELETE FROM draft WHERE id = 2")  # отмена ввода ID администратора

    if m.text == BTN_DONATE:
        show_donate(chat)
    elif m.text == BTN_PRAYER:
        show_prayer(chat)
    elif m.text == BTN_ABOUT:
        bot.send_message(chat, PROJECT)
    elif m.text == BTN_AS_USER and staff:
        bot.send_message(chat, "Так видят люди. «Назад» вернёт ваше меню.", reply_markup=user_kb())
    elif m.text == BTN_ADD_ADMIN and is_admin:
        ask_add_admin(chat)
    elif m.text == BTN_SEND and is_admin:
        ask_broadcast(chat)
    elif m.text == BTN_USERS and is_admin:
        show_user(chat, 0)
    elif m.text == BTN_PRAYERS and staff:
        show_prayers(chat, 0)
    elif m.text == BTN_STATS and staff:
        bot.send_message(chat, stats_text())
    elif m.text == BTN_COUNT and staff:
        bot.send_message(chat, f"Людей в базе: {len(db_all())}")
    else:
        bot.send_message(chat, "Главное меню 👇", reply_markup=home_kb(m.from_user.id))


# Главный администратор прислал ID нового помощника
@bot.message_handler(func=lambda m: m.from_user.id == ADMIN_ID and m.text is not None
                     and bool(db_run("SELECT 1 FROM draft WHERE id = 2 AND step = 'wait_admin_id'")),
                     content_types=["text"])
def add_admin_id(m):
    raw = m.text.strip()
    if raw.startswith("/"):  # команда (например /admin) отменяет ввод
        db_run("DELETE FROM draft WHERE id = 2")
        start(m) if raw.startswith("/start") else admin(m)
        return
    remove = raw.startswith("-")
    digits = raw.lstrip("-").strip()
    if not digits.isdigit():
        bot.send_message(m.chat.id, "Нужны только цифры ID. Пришлите ещё раз или нажмите /admin")
        return
    new_id = int(digits)
    db_run("DELETE FROM draft WHERE id = 2")
    if new_id == ADMIN_ID:
        bot.send_message(m.chat.id, "Это вы сами, вы уже главный администратор.", reply_markup=admin_kb())
        return
    if remove:
        db_run("DELETE FROM helpers WHERE chat_id = ?", (new_id,))
        bot.send_message(m.chat.id, f"Администратор {new_id} убран.", reply_markup=admin_kb())
        return
    db_run("INSERT OR IGNORE INTO helpers (chat_id) VALUES (?)", (new_id,))
    bot.send_message(m.chat.id, f"Готово, {new_id} теперь администратор. "
                     "Пусть он нажмёт /start, чтобы увидеть своё меню.", reply_markup=admin_kb())
    try:
        bot.send_message(new_id, "Вам выданы права администратора. Нажмите /start, чтобы открыть меню.")
    except Exception:
        pass  # человек ещё не писал боту, напишет сам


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
    for hid in helper_ids():  # помощникам тоже, их сбой не мешает главному
        try:
            bot.send_message(hid, f"🙏 Нужда от {name}:")
            bot.copy_message(hid, m.chat.id, m.message_id)
        except Exception as e:
            print(f"Не удалось передать нужду помощнику {hid}: {e}")
    set_waiting(m.chat.id, False)
    db_run("INSERT INTO prayers (chat_id, text, who) VALUES (?,?,?)",
           (m.chat.id, m.text, name))  # у фото и голосовых m.text пустой, их не храним
    bot.send_message(m.chat.id, "Ваша нужда передана. Мир вам!", reply_markup=home_kb(m.from_user.id))


@bot.pre_checkout_query_handler(func=lambda q: True)
def pre_checkout(q):
    bot.answer_pre_checkout_query(q.id, ok=True)


@bot.message_handler(content_types=["successful_payment"])
def paid(m):
    pay = m.successful_payment
    db_run("INSERT OR IGNORE INTO payments (charge_id, chat_id, rub) VALUES (?,?,?)",
           (pay.telegram_payment_charge_id, m.chat.id, pay.total_amount // 100))
    if ADMIN_ID:
        try:
            bot.send_message(ADMIN_ID, f"❤️ Пожертвование: {pay.total_amount // 100} ₽")
        except Exception as e:
            print(e)
    bot.send_message(m.chat.id, "Благодарим за поддержку! Благослови вас Бог.",
                     reply_markup=home_kb(m.from_user.id))


@bot.message_handler(func=lambda m: True)
def fallback(m):
    db_add(m.chat.id, m.from_user)
    bot.send_message(m.chat.id, "Выберите действие:", reply_markup=home_kb(m.from_user.id))


threading.Thread(target=scheduler_loop, daemon=True).start()
print("Бот запущен")
bot.infinity_polling(allowed_updates=["message", "callback_query", "pre_checkout_query", "my_chat_member"])
