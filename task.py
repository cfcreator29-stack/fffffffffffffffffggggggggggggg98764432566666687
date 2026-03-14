from __future__ import annotations
import asyncio
import logging
import os
import sqlite3
from pathlib import Path
from urllib.parse import quote
from dotenv import load_dotenv

load_dotenv()

# ══════════════════════════════════════════════════════════
#  КОНФИГУРАЦИЯ
# ══════════════════════════════════════════════════════════

BOT_TOKEN          = os.getenv("BOT_TOKEN", "8761782352:AAHIA3qfKVpqw1SzyWSn2wFjw5zK5NLB5EE")
ADMIN_IDS          = [int(x) for x in os.getenv("ADMIN_IDS", "8535260202").split(",") if x.strip()]
INVOICE_CHANNEL_ID = int(os.getenv("INVOICE_CHANNEL_ID", "-1003806138824"))
ANSWERS_CHANNEL_ID = int(os.getenv("ANSWERS_CHANNEL_ID", "-1003806138824"))
SUPPORT_LINK = os.getenv("SUPPORT_LINK", "https://t.me/famelonov")
CHANNEL_ID   = os.getenv("CHANNEL_ID", "-1003852929433")
CHANNEL_LINK = os.getenv("CHANNEL_LINK", "https://t.me/FV_bots")

MIN_WITHDRAWAL     = 10  # минимальная сумма вывода в рублях

DB_PATH = Path(__file__).parent / "bot_data.db"

def migrate_db() -> None:
    with sqlite3.connect(DB_PATH) as con:
        try:
            con.execute("ALTER TABLE users ADD COLUMN total_earned REAL DEFAULT 0")
            con.commit()
        except Exception:
            pass
        try:
            con.execute("ALTER TABLE tasks ADD COLUMN task_type TEXT DEFAULT 'infinite'")
            con.commit()
        except Exception:
            pass
        try:
            con.execute("ALTER TABLE completions ADD COLUMN user_confirm_msg_id INTEGER")
            con.commit()
        except Exception:
            pass
        try:
            con.execute("ALTER TABLE withdrawals ADD COLUMN user_confirm_msg_id INTEGER")
            con.commit()
        except Exception:
            pass
        try:
            con.execute("ALTER TABLE tasks ADD COLUMN max_completions INTEGER DEFAULT 0")
            con.commit()
        except Exception:
            pass
        try:
            con.execute("ALTER TABLE users ADD COLUMN banned INTEGER DEFAULT 0")
            con.commit()
        except Exception:
            pass
        try:
            con.execute("ALTER TABLE users ADD COLUMN referred_by INTEGER DEFAULT NULL")
            con.commit()
        except Exception:
            pass
        try:
            con.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    key   TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('ref_percent', '10')")
            con.commit()
        except Exception:
            pass
        try:
            con.execute("""
                CREATE TABLE IF NOT EXISTS ref_payouts (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    referrer_id INTEGER NOT NULL,
                    from_user   INTEGER NOT NULL,
                    amount      REAL    NOT NULL,
                    created_at  TEXT    DEFAULT (datetime('now'))
                )
            """)
            con.commit()
        except Exception:
            pass
        try:
            create_sql = con.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='completions'"
            ).fetchone()

            if create_sql and 'UNIQUE' in create_sql[0].upper():
                con.execute("""
                    CREATE TABLE IF NOT EXISTS completions_new (
                        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id             INTEGER NOT NULL,
                        task_id             INTEGER NOT NULL,
                        answer_text         TEXT,
                        answer_media_type   TEXT,
                        answer_file_id      TEXT,
                        status              TEXT    DEFAULT 'pending',
                        channel_message_id  INTEGER,
                        user_confirm_msg_id INTEGER,
                        created_at          TEXT    DEFAULT (datetime('now'))
                    )
                """)
                con.execute("INSERT INTO completions_new SELECT * FROM completions")
                con.execute("DROP TABLE completions")
                con.execute("ALTER TABLE completions_new RENAME TO completions")
                con.commit()
        except Exception as e:
            log.warning(f"Migration completions UNIQUE fix: {e}")
        try:
            con.execute("""
                CREATE TABLE IF NOT EXISTS task_broadcasts (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id    INTEGER NOT NULL,
                    user_tg_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL
                )
            """)
            con.commit()
        except Exception:
            pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s - %(message)s",
)

log = logging.getLogger(__name__)

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    InputMediaPhoto, InputMediaVideo, InputMediaAnimation,
    BotCommand,
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp  = Dispatcher(storage=MemoryStorage())
@dp.message.outer_middleware()
async def ban_middleware_msg(handler, event: Message, data: dict):
    if not is_admin(event.from_user.id) and db_is_banned(event.from_user.id):
        return
    return await handler(event, data)

@dp.callback_query.outer_middleware()
async def ban_middleware_cb(handler, event: CallbackQuery, data: dict):
    if not is_admin(event.from_user.id) and db_is_banned(event.from_user.id):
        await event.answer()
        return
    # Пропускаем проверку подписки для кнопки "Проверить подписку"
    if event.data == "check_subscribe":
        return await handler(event, data)
    if not is_admin(event.from_user.id) and not await is_subscribed(event.from_user.id):
        await event.answer("📢 Подпишись на канал!", show_alert=True)
        await edit_with_media(
            event.message,
            "subscribe_menu",
            '<blockquote><tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> '
            '<b>Для использования подпишитесь на канал:)</b></blockquote>',
            reply_markup=subscribe_wall_keyboard(),
        )
        return
    return await handler(event, data)

# ══════════════════════════════════════════════════════════
#  МЕДИА-КЛЮЧИ (для настройки фонов в разделах)
# ══════════════════════════════════════════════════════════

MEDIA_KEYS = [
    ("subscribe_menu", "Стена подписки"),
    ("main_menu",         "Главное меню"),
    ("tasks_list",        "Список заданий"),
    ("task_answer",       "Отправить ответ"),
    ("task_submitted",    "Задание отправлено"),
    ("payment_approved",  "Задание одобрено"),
    ("payment_rejected",  "Задение провалено"),
    ("withdrawal_menu",   "Меню вывода"),
    ("withdrawal_card",   "Вывод на карту"),
    ("withdrawal_crypto", "Вывод CryptoBot"),
    ("withdrawal_card_number","Вывод: номер карты"),
    ("withdrawal_fio",        "Вывод: ФИО"),
    ("withdrawal_bank",       "Вывод: банк"),
    ("withdrawal_card_confirm",  "Вывод: ожидание карта"),
    ("withdrawal_crypto_confirm", "Вывод: ожидание крипто"),
    ("withdrawal_card_approved", "Вывод: одобрен"),
    ("withdrawal_card_rejected", "Вывод: отклонен"),
    ("help_menu", "Помощь"),
    ("ref_bonus",     "Реф бонус"),
    ("referral_menu", "Реферальное меню"),
]

# ══════════════════════════════════════════════════════════
#  БД: ИНИЦИАЛИЗАЦИЯ
# ══════════════════════════════════════════════════════════

def init_db() -> None:
    with sqlite3.connect(DB_PATH) as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id       INTEGER UNIQUE NOT NULL,
                username    TEXT,
                full_name   TEXT,
                balance     REAL    DEFAULT 0,
                total_earned REAL   DEFAULT 0,
                created_at  TEXT    DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                title       TEXT    NOT NULL,
                description TEXT    NOT NULL,
                reward      REAL    NOT NULL,
                media_type  TEXT,
                file_id     TEXT,
                is_active   INTEGER DEFAULT 1,
                created_at  TEXT    DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS completions (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id             INTEGER NOT NULL,
                task_id             INTEGER NOT NULL,
                answer_text         TEXT,
                answer_media_type   TEXT,
                answer_file_id      TEXT,
                status              TEXT    DEFAULT 'pending',
                channel_message_id  INTEGER,
                created_at          TEXT    DEFAULT (datetime('now')),
                UNIQUE(user_id, task_id, status)
            );

            CREATE TABLE IF NOT EXISTS withdrawals (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                amount      REAL    NOT NULL,
                method      TEXT    NOT NULL,
                details     TEXT    NOT NULL,
                status      TEXT    DEFAULT 'pending',
                created_at  TEXT    DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS media_settings (
                key         TEXT PRIMARY KEY,
                media_type  TEXT NOT NULL,
                file_id     TEXT NOT NULL
            );
        """)
        con.commit()

# ══════════════════════════════════════════════════════════
#  БД: ПОЛЬЗОВАТЕЛИ
# ══════════════════════════════════════════════════════════

def _row_to_dict(con: sqlite3.Connection, table: str, row: tuple) -> dict:
    if row is None:
        return {}
    cur = con.execute(f"SELECT * FROM {table} LIMIT 0")
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def db_get_or_create_user(tg_id: int, username: str | None, full_name: str | None) -> dict:
    with sqlite3.connect(DB_PATH) as con:
        con.execute("""
            INSERT INTO users (tg_id, username, full_name) VALUES (?, ?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET
                username  = excluded.username,
                full_name = excluded.full_name
        """, (tg_id, username, full_name))
        con.commit()
        row = con.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,)).fetchone()
        return _row_to_dict(con, "users", row)


def db_get_user(tg_id: int) -> dict | None:
    with sqlite3.connect(DB_PATH) as con:
        row = con.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,)).fetchone()
        return _row_to_dict(con, "users", row) if row else None

def db_get_user_main_stats(tg_id: int) -> dict:
    with sqlite3.connect(DB_PATH) as con:
        user_row = con.execute("SELECT id FROM users WHERE tg_id=?", (tg_id,)).fetchone()
        if not user_row:
            return {"completed": 0, "withdrawn": 0.0}
        user_id = user_row[0]
        completed = con.execute(
            "SELECT COUNT(*) FROM completions WHERE user_id=? AND status='approved'",
            (user_id,)
        ).fetchone()[0]
        withdrawn = con.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM withdrawals WHERE user_id=? AND status='approved'",
            (user_id,)
        ).fetchone()[0]
        return {"completed": completed, "withdrawn": withdrawn}


def db_get_user_by_id(internal_id: int) -> dict | None:
    with sqlite3.connect(DB_PATH) as con:
        row = con.execute("SELECT * FROM users WHERE id=?", (internal_id,)).fetchone()
        return _row_to_dict(con, "users", row) if row else None


def db_add_balance(tg_id: int, amount: float) -> float:
    with sqlite3.connect(DB_PATH) as con:
        con.execute("UPDATE users SET balance = balance + ? WHERE tg_id=?", (amount, tg_id))
        con.commit()
        return con.execute("SELECT balance FROM users WHERE tg_id=?", (tg_id,)).fetchone()[0]


def db_subtract_balance(tg_id: int, amount: float) -> bool:
    with sqlite3.connect(DB_PATH) as con:
        row = con.execute("SELECT balance FROM users WHERE tg_id=?", (tg_id,)).fetchone()
        if not row or row[0] < amount:
            return False
        con.execute("UPDATE users SET balance = balance - ? WHERE tg_id=?", (amount, tg_id))
        con.commit()
        return True

def db_approve_card_withdrawal(withdrawal_id: int) -> dict | None:
    with sqlite3.connect(DB_PATH) as con:
        row = con.execute(
            "SELECT * FROM withdrawals WHERE id=?", (withdrawal_id,)
        ).fetchone()
        if not row:
            return None
        w = _row_to_dict(con, "withdrawals", row)
        if w.get("status") != "pending":
            return None

        user_row = con.execute(
            "SELECT * FROM users WHERE id=?", (w["user_id"],)
        ).fetchone()
        if not user_row:
            return None
        user = _row_to_dict(con, "users", user_row)

        con.execute(
            "UPDATE withdrawals SET status='approved' WHERE id=?", (withdrawal_id,)
        )
        # Только списываем сумму, total_earned не трогаем
        con.execute(
            "UPDATE users SET balance = balance - ? WHERE id=?",
            (w["amount"], w["user_id"])
        )
        con.commit()
        return {"user": user, "amount": w["amount"]}

def db_all_tg_ids() -> list[int]:
    with sqlite3.connect(DB_PATH) as con:
        return [r[0] for r in con.execute("SELECT tg_id FROM users").fetchall()]

def db_ban_user(tg_id: int) -> None:
    with sqlite3.connect(DB_PATH) as con:
        con.execute("UPDATE users SET banned=1 WHERE tg_id=?", (tg_id,))
        con.commit()


def db_unban_user(tg_id: int) -> None:
    with sqlite3.connect(DB_PATH) as con:
        con.execute("UPDATE users SET banned=0 WHERE tg_id=?", (tg_id,))
        con.commit()


def db_is_banned(tg_id: int) -> bool:
    with sqlite3.connect(DB_PATH) as con:
        row = con.execute("SELECT banned FROM users WHERE tg_id=?", (tg_id,)).fetchone()
        return bool(row and row[0])

def db_get_setting(key: str, default: str = "") -> str:
    with sqlite3.connect(DB_PATH) as con:
        row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

def db_set_setting(key: str, value: str) -> None:
    with sqlite3.connect(DB_PATH) as con:
        con.execute("""
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (key, value))
        con.commit()

def db_get_ref_stats(tg_id: int) -> dict:
    with sqlite3.connect(DB_PATH) as con:
        user_row = con.execute("SELECT id FROM users WHERE tg_id=?", (tg_id,)).fetchone()
        if not user_row:
            return {"count": 0, "earned": 0.0}
        uid = user_row[0]
        count = con.execute(
            "SELECT COUNT(*) FROM users WHERE referred_by=?", (uid,)
        ).fetchone()[0]
        earned = con.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM ref_payouts WHERE referrer_id=?", (uid,)
        ).fetchone()[0]
        return {"count": count, "earned": earned}

def db_init_ref_payouts() -> None:
    with sqlite3.connect(DB_PATH) as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS ref_payouts (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                referrer_id INTEGER NOT NULL,
                from_user   INTEGER NOT NULL,
                amount      REAL    NOT NULL,
                created_at  TEXT    DEFAULT (datetime('now'))
            )
        """)
        con.commit()

# ══════════════════════════════════════════════════════════
#  БД: ЗАДАНИЯ
# ══════════════════════════════════════════════════════════

def db_create_task(title: str, description: str, reward: float,
                   media_type: str | None, file_id: str | None,
                   task_type: str = "infinite", max_completions: int = 0) -> int:
    with sqlite3.connect(DB_PATH) as con:
        cur = con.execute(
            "INSERT INTO tasks (title, description, reward, media_type, file_id, task_type, max_completions) VALUES (?,?,?,?,?,?,?)",
            (title, description, reward, media_type, file_id, task_type, max_completions),
        )
        con.commit()
        return cur.lastrowid


def db_get_active_tasks() -> list[dict]:
    with sqlite3.connect(DB_PATH) as con:
        rows = con.execute("SELECT * FROM tasks WHERE is_active=1 ORDER BY id DESC").fetchall()
        return [_row_to_dict(con, "tasks", r) for r in rows]


def db_get_task(task_id: int) -> dict | None:
    with sqlite3.connect(DB_PATH) as con:
        row = con.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return _row_to_dict(con, "tasks", row) if row else None

def db_update_task_field(task_id: int, field: str, value) -> None:
    allowed = {"title", "description", "reward"}
    if field not in allowed:
        return
    with sqlite3.connect(DB_PATH) as con:
        con.execute(f"UPDATE tasks SET {field}=? WHERE id=?", (value, task_id))
        con.commit()


def db_save_task_broadcast(task_id: int, user_tg_id: int, message_id: int) -> None:
    with sqlite3.connect(DB_PATH) as con:
        con.execute(
            "INSERT INTO task_broadcasts (task_id, user_tg_id, message_id) VALUES (?,?,?)",
            (task_id, user_tg_id, message_id),
        )
        con.commit()


def db_get_task_broadcasts(task_id: int) -> list[dict]:
    with sqlite3.connect(DB_PATH) as con:
        rows = con.execute(
            "SELECT user_tg_id, message_id FROM task_broadcasts WHERE task_id=?", (task_id,)
        ).fetchall()
        return [{"user_tg_id": r[0], "message_id": r[1]} for r in rows]

def db_deactivate_task(task_id: int) -> None:
    with sqlite3.connect(DB_PATH) as con:
        con.execute("UPDATE tasks SET is_active=0 WHERE id=?", (task_id,))
        con.commit()

def db_delete_task(task_id: int) -> None:
    with sqlite3.connect(DB_PATH) as con:
        con.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        con.commit()

# ══════════════════════════════════════════════════════════
#  БД: ВЫПОЛНЕНИЯ
# ══════════════════════════════════════════════════════════

def db_create_completion(user_id: int, task_id: int,
                         answer_text: str | None,
                         answer_media_type: str | None,
                         answer_file_id: str | None) -> int | None:
    try:
        with sqlite3.connect(DB_PATH) as con:
            task_row = con.execute("SELECT task_type FROM tasks WHERE id=?", (task_id,)).fetchone()
            is_infinite = task_row and task_row[0] == "infinite"

            task_type_row = con.execute("SELECT task_type FROM tasks WHERE id=?", (task_id,)).fetchone()
            task_type_val = task_type_row[0] if task_type_row else "infinite"

            if task_type_val == "infinite":
                # Для бесконечных - удаляем любой старый ответ
                con.execute(
                    "DELETE FROM completions WHERE user_id=? AND task_id=?",
                    (user_id, task_id)
                )
            elif task_type_val == "quantitative":
                # Для количественных - удаляем только pending/rejected, approved оставляем для счётчика
                con.execute(
                    "DELETE FROM completions WHERE user_id=? AND task_id=? AND status IN ('rejected', 'pending')",
                    (user_id, task_id)
                )
            else:
                # Для одноразовых - удаляем только отклонённые/ожидающие
                con.execute(
                    "DELETE FROM completions WHERE user_id=? AND task_id=? AND status IN ('rejected', 'pending')",
                    (user_id, task_id)
                )

            cur = con.execute("""
                INSERT INTO completions (user_id, task_id, answer_text, answer_media_type, answer_file_id)
                VALUES (?, ?, ?, ?, ?)
            """, (user_id, task_id, answer_text, answer_media_type, answer_file_id))
            con.commit()
            return cur.lastrowid
    except sqlite3.IntegrityError:
        return None


def db_set_completion_channel_msg(completion_id: int, msg_id: int) -> None:
    with sqlite3.connect(DB_PATH) as con:
        con.execute("UPDATE completions SET channel_message_id=? WHERE id=?", (msg_id, completion_id))
        con.commit()


def db_get_completion(completion_id: int) -> dict | None:
    with sqlite3.connect(DB_PATH) as con:
        row = con.execute("SELECT * FROM completions WHERE id=?", (completion_id,)).fetchone()
        return _row_to_dict(con, "completions", row) if row else None


def db_update_completion_status(completion_id: int, status: str) -> None:
    with sqlite3.connect(DB_PATH) as con:
        try:
            con.execute("UPDATE completions SET status=? WHERE id=?", (status, completion_id))
            con.commit()
        except sqlite3.IntegrityError:
            # Если UNIQUE constraint - удаляем конфликтующую запись и повторяем
            row = con.execute("SELECT user_id, task_id FROM completions WHERE id=?", (completion_id,)).fetchone()
            if row:
                con.execute(
                    "DELETE FROM completions WHERE user_id=? AND task_id=? AND status=? AND id!=?",
                    (row[0], row[1], status, completion_id)
                )
                con.execute("UPDATE completions SET status=? WHERE id=?", (status, completion_id))
                con.commit()


def db_has_completed(user_id: int, task_id: int) -> bool:
    with sqlite3.connect(DB_PATH) as con:
        task_row = con.execute("SELECT task_type FROM tasks WHERE id=?", (task_id,)).fetchone()
        if task_row and task_row[0] == "infinite":
            return False
        return bool(con.execute(
            "SELECT id FROM completions WHERE user_id=? AND task_id=? AND status='approved'",
            (user_id, task_id)
        ).fetchone())


def db_completed_task_ids(user_id: int) -> set[int]:
    with sqlite3.connect(DB_PATH) as con:
        return {r[0] for r in con.execute(
            "SELECT task_id FROM completions WHERE user_id=?", (user_id,)
        ).fetchall()}

# ══════════════════════════════════════════════════════════
#  БД: ВЫВОДЫ
# ══════════════════════════════════════════════════════════

def db_create_withdrawal(user_id: int, amount: float, method: str, details: str) -> int:
    with sqlite3.connect(DB_PATH) as con:
        cur = con.execute(
            "INSERT INTO withdrawals (user_id, amount, method, details) VALUES (?,?,?,?)",
            (user_id, amount, method, details),
        )
        con.commit()
        return cur.lastrowid

# ══════════════════════════════════════════════════════════
#  БД: МЕДИА НАСТРОЙКИ
# ══════════════════════════════════════════════════════════

def _db_get_media(key: str) -> dict | None:
    with sqlite3.connect(DB_PATH) as con:
        row = con.execute(
            "SELECT media_type, file_id FROM media_settings WHERE key=?", (key,)
        ).fetchone()
        return {"media_type": row[0], "file_id": row[1]} if row else None


def _db_set_media(key: str, media_type: str, file_id: str) -> None:
    with sqlite3.connect(DB_PATH) as con:
        con.execute("""
            INSERT INTO media_settings (key, media_type, file_id) VALUES (?,?,?)
            ON CONFLICT(key) DO UPDATE SET
                media_type = excluded.media_type,
                file_id    = excluded.file_id
        """, (key, media_type, file_id))
        con.commit()


def _db_del_media(key: str) -> None:
    with sqlite3.connect(DB_PATH) as con:
        con.execute("DELETE FROM media_settings WHERE key=?", (key,))
        con.commit()


async def get_media(key: str) -> dict | None:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _db_get_media, key)


async def set_media(key: str, media_type: str, file_id: str) -> None:
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, _db_set_media, key, media_type, file_id)

# ══════════════════════════════════════════════════════════
#  БД: СТАТИСТИКА
# ══════════════════════════════════════════════════════════

def db_get_stats() -> dict:
    with sqlite3.connect(DB_PATH) as con:
        users   = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        payouts = con.execute("SELECT COUNT(*) FROM completions WHERE status='approved'").fetchone()[0]
        psum    = con.execute("""
            SELECT COALESCE(SUM(t.reward), 0)
            FROM completions c
            JOIN tasks t ON c.task_id = t.id
            WHERE c.status = 'approved'
        """).fetchone()[0]
        return {"users": users, "payouts": payouts, "payouts_sum": psum}

def db_get_all_users_paginated(page: int = 0, per_page: int = 10) -> tuple[list[dict], int]:
    with sqlite3.connect(DB_PATH) as con:
        total = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        rows  = con.execute(
            "SELECT * FROM users ORDER BY total_earned DESC LIMIT ? OFFSET ?",
            (per_page, page * per_page)
        ).fetchall()
        users = [_row_to_dict(con, "users", r) for r in rows]
        return users, total

# ══════════════════════════════════════════════════════════
#  FSM СОСТОЯНИЯ
# ══════════════════════════════════════════════════════════

class TaskCreate(StatesGroup):
    title           = State()
    description     = State()
    reward          = State()
    task_type       = State()
    max_completions = State()
    media           = State()


class TaskComplete(StatesGroup):
    waiting_answer = State()


class WithdrawState(StatesGroup):
    amount  = State()
    details = State()
    bank    = State()
    fio     = State()


class AdminMediaForm(StatesGroup):
    set_media_file = State()

class BroadcastForm(StatesGroup):
    waiting_for_text  = State()
    waiting_for_media = State()
    waiting_for_btn_text = State()
    waiting_for_btn_url  = State()

class TaskEdit(StatesGroup):
    title       = State()
    description = State()
    price       = State()

class AdminRefPercent(StatesGroup):
    waiting = State()

# ══════════════════════════════════════════════════════════
#  ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ══════════════════════════════════════════════════════════

def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS

# ══════════════════════════════════════════════════════════
#  ОБЯЗАТЕЛЬНАЯ ПОДПИСКА
# ══════════════════════════════════════════════════════════

async def is_subscribed(user_id: int) -> bool:
    if not CHANNEL_ID:
        return True
    try:
        member = await bot.get_chat_member(CHANNEL_ID, user_id)
        return member.status not in ("left", "kicked", "banned")
    except Exception as e:
        log.warning(f"[is_subscribed] Ошибка: {e}")
        return True


def subscribe_wall_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="Подписаться",
            url=CHANNEL_LINK,
            icon_custom_emoji_id="6039450962865688331",
        )],
        [InlineKeyboardButton(
            text="Проверить подписку",
            callback_data="check_subscribe",
            icon_custom_emoji_id="5774022692642492953",
        )],
    ])


async def send_subscribe_wall(chat_id: int) -> None:
    text = (
        '<blockquote><tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> '
        '<b>Для использования подпишитесь на канал:)</b></blockquote>'
    )
    kb = subscribe_wall_keyboard()
    media = await get_media("subscribe_menu")
    if media:
        try:
            return await _send_media(chat_id, media["media_type"], media["file_id"], text, kb)
        except Exception:
            pass
    await bot.send_message(chat_id, text, reply_markup=kb)


async def subscription_gate(user_id: int) -> bool:
    if await is_subscribed(user_id):
        return True
    await send_subscribe_wall(user_id)
    return False


async def cb_subscription_gate(cb: CallbackQuery) -> bool:
    if await is_subscribed(cb.from_user.id):
        return True
    await cb.answer("📢 Подпишись на канал!", show_alert=True)
    await edit_with_media(
        cb.message,
        "subscribe_menu",
        '<blockquote><tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> '
        '<b>Для использования подпишитесь на канал:)</b></blockquote>',
        reply_markup=subscribe_wall_keyboard(),
    )
    return False


@dp.callback_query(F.data == "check_subscribe")
async def cb_check_subscribe(cb: CallbackQuery, state: FSMContext):
    if db_is_banned(cb.from_user.id):
        await cb.answer()
        return
    if not await is_subscribed(cb.from_user.id):
        await cb.answer("✖️ Вы ещё не подписались на канал!", show_alert=True)
        return
    await cb.answer()
    loop = asyncio.get_running_loop()
    user = await loop.run_in_executor(
        None, db_get_or_create_user,
        cb.from_user.id, cb.from_user.username, cb.from_user.full_name,
    )
    stats = await loop.run_in_executor(None, db_get_user_main_stats, cb.from_user.id)
    await edit_with_media(cb.message, "main_menu", txt_main(user, stats), reply_markup=kb_main(cb.from_user.id))

def _has_media(message: Message) -> bool:
    return bool(message.photo or message.video or message.animation)


def _input_media_cls(media_type: str):
    return {"photo": InputMediaPhoto, "video": InputMediaVideo, "animation": InputMediaAnimation}.get(media_type)


async def _send_media(chat_id: int, media_type: str, file_id: str, caption: str, reply_markup=None):
    fn_map = {
        "photo":     bot.send_photo,
        "video":     bot.send_video,
        "animation": bot.send_animation,
    }
    fn = fn_map.get(media_type)
    if fn:
        return await fn(chat_id, file_id, caption=caption, reply_markup=reply_markup)
    return await bot.send_message(chat_id, caption, reply_markup=reply_markup)


async def send_with_media(chat_id: int, media_key: str, text: str, reply_markup=None):
    """Отправляет новое сообщение - с медиа из БД или чистый текст."""
    media_row = await get_media(media_key)
    if media_row:
        return await _send_media(chat_id, media_row["media_type"], media_row["file_id"], text, reply_markup)
    return await bot.send_message(chat_id, text, reply_markup=reply_markup)


async def edit_with_media(message: Message, media_key: str, text: str, reply_markup=None):
    """Редактирует существующее сообщение, учитывая наличие медиа."""
    chat_id   = message.chat.id
    media_row = await get_media(media_key)

    # Оба с медиа → edit_media
    if _has_media(message) and media_row:
        cls = _input_media_cls(media_row["media_type"])
        if cls:
            try:
                return await message.edit_media(
                    media=cls(media=media_row["file_id"], caption=text),
                    reply_markup=reply_markup,
                )
            except Exception as e:
                log.warning(f"edit_media failed: {e}")

    # Сообщение с медиа, БД пусто → удалить → текст
    if _has_media(message) and not media_row:
        try:
            await message.delete()
        except Exception:
            pass
        return await bot.send_message(chat_id, text, reply_markup=reply_markup)

    # Текстовое сообщение, есть медиа → удалить → медиа
    if not _has_media(message) and media_row:
        try:
            await message.delete()
        except Exception:
            pass
        return await _send_media(chat_id, media_row["media_type"], media_row["file_id"], text, reply_markup)

    # Оба без медиа → edit_text
    try:
        return await message.edit_text(text, reply_markup=reply_markup)
    except Exception as e:
        log.warning(f"edit_text failed: {e}")

    try:
        await message.delete()
    except Exception:
        pass
    return await send_with_media(chat_id, media_key, text, reply_markup)

async def edit_by_id_with_media(chat_id: int, msg_id: int, media_key: str, text: str, reply_markup=None):
    """Редактирует сообщение по chat_id+msg_id с учётом медиа."""
    media_row = await get_media(media_key)
    if media_row:
        cls = _input_media_cls(media_row["media_type"])
        if cls:
            try:
                return await bot.edit_message_media(
                    chat_id=chat_id,
                    message_id=msg_id,
                    media=cls(media=media_row["file_id"], caption=text),
                    reply_markup=reply_markup,
                )
            except Exception:
                pass
        try:
            await bot.delete_message(chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass
        return await _send_media(chat_id, media_row["media_type"], media_row["file_id"], text, reply_markup)
    else:
        try:
            return await bot.edit_message_text(text, chat_id=chat_id, message_id=msg_id, reply_markup=reply_markup)
        except Exception:
            pass
        try:
            await bot.delete_message(chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass
        return await bot.send_message(chat_id, text, reply_markup=reply_markup)

# ══════════════════════════════════════════════════════════
#  КЛАВИАТУРЫ
# ══════════════════════════════════════════════════════════

def kb_main(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text="Задания",
                callback_data="tasks_list",
                icon_custom_emoji_id="6034969813032374911",
            ),
            InlineKeyboardButton(
                text="Вывод",
                callback_data="withdrawal_menu",
                icon_custom_emoji_id="5769126056262898415",
            ),
        ],
        [
            InlineKeyboardButton(
                text="Рефералка",
                callback_data="referral_menu",
                icon_custom_emoji_id="6033125983572201397",
            ),
            InlineKeyboardButton(
                text="Помощь",
                callback_data="help_menu",
                icon_custom_emoji_id="6028435952299413210",
            ),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_tasks_list(tasks: list, done_ids: set) -> InlineKeyboardMarkup:
    rows = []
    for t in tasks:
        rows.append([InlineKeyboardButton(
            text=f"{t['title']} - {t['reward']:.0f}₽",
            callback_data=f"task_view_{t['id']}",
            icon_custom_emoji_id="6037475557082403885",
        )])
    rows.append([InlineKeyboardButton(text="◁ Назад", callback_data="main_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_task_detail(task_id: int, done: bool) -> InlineKeyboardMarkup:
    rows = []
    if not done:
        rows.append([InlineKeyboardButton(
            text="Отправить ответ",
            callback_data=f"complete_task_{task_id}",
            icon_custom_emoji_id="5963103826075456248",
        )])
    else:
        rows.append([InlineKeyboardButton(
            text="Уже выполнено",
            callback_data="noop",
            icon_custom_emoji_id="5870633910337015697",
        )])
    rows.append([InlineKeyboardButton(text="◁ Назад", callback_data="tasks_list")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_withdrawal() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Карта/СБП", callback_data="withdraw_card", icon_custom_emoji_id="5879814368572478751"),
            InlineKeyboardButton(text="CryptoBot", callback_data="withdraw_crypto", icon_custom_emoji_id="5260752406890711732"),
        ],
        [InlineKeyboardButton(text="◁ Назад", callback_data="main_menu")],
    ])


def kb_cancel(back: str = "main_menu") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◁ Отмена", callback_data=back)]
    ])


def kb_invoice(completion_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Принять",
            callback_data=f"inv_approve_{completion_id}",
            icon_custom_emoji_id="5870633910337015697",
        ),
        InlineKeyboardButton(
            text="Отклонить",
            callback_data=f"inv_reject_{completion_id}",
            icon_custom_emoji_id="5870657884844462243",
        ),
    ]])

def kb_card_invoice(withdrawal_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Подтвердить",
            callback_data=f"card_approve_{withdrawal_id}",
            icon_custom_emoji_id="5870633910337015697",
        ),
        InlineKeyboardButton(
            text="Отклонить",
            callback_data=f"card_reject_{withdrawal_id}",
            icon_custom_emoji_id="5870657884844462243",
        ),
    ]])

def kb_invoice_done(label: str, emoji_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=label, callback_data="noop", icon_custom_emoji_id=emoji_id)
    ]])


def kb_admin_panel() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Задания", callback_data="admin_tasks", icon_custom_emoji_id="6034969813032374911"),
            InlineKeyboardButton(text="Юзеры", callback_data="admin_users_0", icon_custom_emoji_id="5870772616305839506"),
        ],
        [
            InlineKeyboardButton(text="Рассылка", callback_data="admin_broadcast", icon_custom_emoji_id="6039422865189638057"),
            InlineKeyboardButton(text="Медиа", callback_data="admin_media", icon_custom_emoji_id="6035128606563241721"),
        ],
        [
            InlineKeyboardButton(text="Реф процент", callback_data="admin_ref_percent", icon_custom_emoji_id="5902206159095339799"),
        ],
    ])


def kb_admin_tasks(tasks: list) -> InlineKeyboardMarkup:
    rows = []
    for t in tasks[:10]:
        rows.append([InlineKeyboardButton(
            text=f"{t['title']} - {t['reward']:.0f}₽",
            callback_data=f"admin_task_view_{t['id']}",
            icon_custom_emoji_id="6037475557082403885",
        )])
    rows.append([InlineKeyboardButton(
        text="Добавить задание",
        callback_data="admin_task_create",
        icon_custom_emoji_id="6039420807900303010",
    )])
    rows.append([InlineKeyboardButton(text="◁ Назад", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_admin_task_view(task_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="Название",
                callback_data=f"admin_edit_title_{task_id}",
                icon_custom_emoji_id="5870676941614354370",
            ),
            InlineKeyboardButton(
                text="Описание",
                callback_data=f"admin_edit_desc_{task_id}",
                icon_custom_emoji_id="5870753782874246579",
            ),
        ],
        [
            InlineKeyboardButton(
                text="Цена",
                callback_data=f"admin_edit_price_{task_id}",
                icon_custom_emoji_id="5904462880941545555",
            ),
            InlineKeyboardButton(
                text="Удалить",
                callback_data=f"admin_task_deactivate_{task_id}",
                icon_custom_emoji_id="6039522349517115015",
            ),
        ],
        [InlineKeyboardButton(text="◁ Назад", callback_data="admin_tasks")],
    ])


def kb_task_media_step() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="Пропустить",
            callback_data="task_skip_media",
            icon_custom_emoji_id="6037622221625626773",
        )],
        [InlineKeyboardButton(text="◁ Отмена", callback_data="admin_tasks")],
    ])

def kb_task_type() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="Бесконечное",
            callback_data="task_type_infinite",
            icon_custom_emoji_id="6048407885233263063",
        )],
        [InlineKeyboardButton(
            text="Одноразовое",
            callback_data="task_type_onetime",
            icon_custom_emoji_id="5769230088960741619",
        )],
        [InlineKeyboardButton(
            text="Количественное",
            callback_data="task_type_quantitative",
            icon_custom_emoji_id="5870921681735781843",
        )],
        [InlineKeyboardButton(text="◁ Отмена", callback_data="admin_tasks")],
    ])

def kb_task_confirm() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Опубликовать",
            callback_data="task_publish_confirm",
            icon_custom_emoji_id="5963103826075456248",
        ),
        InlineKeyboardButton(
            text="Отмена",
            callback_data="admin_tasks",
            icon_custom_emoji_id="5870657884844462243",
        ),
    ]])


async def kb_media_list() -> InlineKeyboardMarkup:
    rows = []
    for i in range(0, len(MEDIA_KEYS), 2):
        row = []
        for key, label in MEDIA_KEYS[i:i+2]:
            m = await get_media(key)
            btn = InlineKeyboardButton(text=label, callback_data=f"setmedia_{key}")
            if m:
                btn.icon_custom_emoji_id = "5870633910337015697"
            row.append(btn)
        rows.append(row)
    rows.append([InlineKeyboardButton(text="◁ Назад", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

# ══════════════════════════════════════════════════════════
#  ТЕКСТЫ
# ══════════════════════════════════════════════════════════

def txt_main(user: dict, stats: dict | None = None) -> str:
    bal   = user.get("balance", 0)
    total = user.get("total_earned", 0)
    completed = stats.get("completed", 0) if stats else 0
    withdrawn = stats.get("withdrawn", 0.0) if stats else 0.0
    return (
        '<tg-emoji emoji-id="5872863028428410654">❤️</tg-emoji> '
        '<b>Здесь ты сможешь заработать бабосик выполняя задания бота)</b>\n\n'
        '<blockquote>'
        '<tg-emoji emoji-id="5769126056262898415">👛</tg-emoji> '
        f'<b>Баланс:</b> {bal:.2f}₽\n'
        '<tg-emoji emoji-id="5902206159095339799">💸</tg-emoji> '
        f'<b>Выведено:</b> {withdrawn:.2f}₽\n'
        '<tg-emoji emoji-id="5936143551854285132">📊</tg-emoji> '
        f'<b>Всего заработано:</b> {total:.2f}₽\n'
        '<tg-emoji emoji-id="5843596438373667352">✅</tg-emoji> '
        f'<b>Выполнено:</b> {completed}'
        '</blockquote>'
    )


def txt_task(task: dict) -> str:
    task_type = task.get("task_type", "infinite")
    max_comp  = task.get("max_completions", 0)

    if task_type == "infinite":
        type_line = '<tg-emoji emoji-id="6048407885233263063">♾</tg-emoji> <b>Бесконечное</b>'
    elif task_type == "onetime":
        type_line = '<tg-emoji emoji-id="5769230088960741619">1️⃣</tg-emoji> <b>Одноразовое</b>'
    else:
        # Считаем сколько уже выполнено (одобрено)
        with sqlite3.connect(DB_PATH) as con:
            done_count = con.execute(
                "SELECT COUNT(*) FROM completions WHERE task_id=? AND status='approved'",
                (task["id"],)
            ).fetchone()[0]
        type_line = (
            f'<tg-emoji emoji-id="5870921681735781843">📊</tg-emoji> '
            f'<b>Количественное: {done_count}/{max_comp}</b>'
        )

    return (
        f'<tg-emoji emoji-id="5904219717073114606">📦</tg-emoji> '
        f'<b>{task["title"]}</b>\n\n'
        f'<blockquote>{task["description"]}</blockquote>\n\n'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Награда:</b> <code>{task["reward"]:.0f}₽</code>\n'
        + type_line
    )

# ══════════════════════════════════════════════════════════
#  КОМАНДЫ /start  /help
# ══════════════════════════════════════════════════════════

@dp.message(CommandStart())
async def cmd_start(msg: Message, state: FSMContext):
    if db_is_banned(msg.from_user.id):
        return
    if not is_admin(msg.from_user.id) and not await is_subscribed(msg.from_user.id):
        await send_subscribe_wall(msg.chat.id)
        return
    await state.clear()
    loop = asyncio.get_running_loop()

    # Обработка реферальной ссылки
    args = msg.text.split() if msg.text else []
    ref_tg_id = None
    if len(args) > 1 and args[1].startswith("ref_"):
        try:
            ref_tg_id = int(args[1].removeprefix("ref_"))
        except ValueError:
            pass

    user = await loop.run_in_executor(
        None, db_get_or_create_user,
        msg.from_user.id, msg.from_user.username, msg.from_user.full_name,
    )

    # Записываем реферера если ещё не был зарегистрирован
    if ref_tg_id and ref_tg_id != msg.from_user.id:
        with sqlite3.connect(DB_PATH) as con:
            no_ref = con.execute(
                "SELECT referred_by FROM users WHERE tg_id=?", (msg.from_user.id,)
            ).fetchone()
            if no_ref and no_ref[0] is None:
                ref_user = con.execute(
                    "SELECT id FROM users WHERE tg_id=?", (ref_tg_id,)
                ).fetchone()
                if ref_user:
                    con.execute(
                        "UPDATE users SET referred_by=? WHERE tg_id=?",
                        (ref_user[0], msg.from_user.id)
                    )
                    con.commit()

    stats = await loop.run_in_executor(None, db_get_user_main_stats, msg.from_user.id)
    await send_with_media(msg.chat.id, "main_menu", txt_main(user, stats), reply_markup=kb_main(msg.from_user.id))

@dp.message(Command("admin"))
async def cmd_admin(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    await state.clear()
    loop  = asyncio.get_running_loop()
    stats = await loop.run_in_executor(None, db_get_stats)
    ref_percent = db_get_setting("ref_percent", "10")
    text = (
        '<tg-emoji emoji-id="5870930636742595124">📊</tg-emoji> '
        '<b>Статистика</b>\n\n'
        '<blockquote>'
        f'<tg-emoji emoji-id="5870772616305839506">👥</tg-emoji> '
        f'<b>Пользователей:</b> {stats["users"]}\n'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Выплат:</b> {stats["payouts"]}\n'
        f'<tg-emoji emoji-id="5879814368572478751">🏧</tg-emoji> '
        f'<b>Сумма выплат:</b> {stats["payouts_sum"]:.0f}₽\n'
        f'<tg-emoji emoji-id="5902206159095339799">💸</tg-emoji> '
        f'<b>Реф процент:</b> {ref_percent}%'
        '</blockquote>'
    )
    await send_with_media(msg.chat.id, "admin_panel", text, reply_markup=kb_admin_panel())

@dp.message(Command("help"))
async def cmd_help(msg: Message):
    if db_is_banned(msg.from_user.id):
        return
    if not is_admin(msg.from_user.id) and not await is_subscribed(msg.from_user.id):
        await send_subscribe_wall(msg.chat.id)
        return
    text = (
        '<tg-emoji emoji-id="6028435952299413210">ℹ</tg-emoji> <b>Помощь</b>\n\n'
        '<blockquote><tg-emoji emoji-id="6034969813032374911">📄</tg-emoji>'
        '<b> Задания - выполняй задания и получай оплату на баланс</b></blockquote>\n'
        '<blockquote><tg-emoji emoji-id="5769126056262898415">👛</tg-emoji>'
        '<b> Вывод - выводи деньги на карту или CryptoBot</b></blockquote>\n'
        '<blockquote><tg-emoji emoji-id="5963103826075456248">⬆️</tg-emoji>'
        '<b> В ответ на задания вы сможете прислать ответ в любом виде: текст, файл и тд..</b></blockquote>\n'
        '<blockquote><tg-emoji emoji-id="5775896410780079073">🕓</tg-emoji>'
        '<b> Обработка проверки задания и платежа обрабатывается в течении 24 часов, обычно быстро)</b></blockquote>\n\n'
        f'<tg-emoji emoji-id="6028435952299413210">ℹ</tg-emoji> '
        f'<b>Мин сумма вывода: {MIN_WITHDRAWAL}₽</b>'
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Поддержка",
            url=SUPPORT_LINK,
            icon_custom_emoji_id="5778208881301787450",
        )
    ]])
    await send_with_media(msg.chat.id, "help_menu", text, reply_markup=kb)

# ══════════════════════════════════════════════════════════
#  ГЛАВНОЕ МЕНЮ (callback)
# ══════════════════════════════════════════════════════════

@dp.callback_query(F.data == "main_menu")
async def cb_main_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    loop = asyncio.get_running_loop()
    user = await loop.run_in_executor(
        None, db_get_or_create_user,
        cb.from_user.id, cb.from_user.username, cb.from_user.full_name,
    )
    stats = await loop.run_in_executor(None, db_get_user_main_stats, cb.from_user.id)
    await edit_with_media(cb.message, "main_menu", txt_main(user, stats), reply_markup=kb_main(cb.from_user.id))
    await cb.answer()


@dp.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery):
    await cb.answer()

@dp.callback_query(F.data == "help_menu")
async def cb_help_menu(cb: CallbackQuery):
    text = (
        '<tg-emoji emoji-id="6028435952299413210">ℹ</tg-emoji> <b>Помощь</b>\n\n'
        '<blockquote><tg-emoji emoji-id="6034969813032374911">📄</tg-emoji>'
        '<b> Задания - выполняй задания и получай оплату на баланс</b></blockquote>\n'
        '<blockquote><tg-emoji emoji-id="5769126056262898415">👛</tg-emoji>'
        '<b> Вывод - выводи деньги на карту или CryptoBot</b></blockquote>\n'
        '<blockquote><tg-emoji emoji-id="5963103826075456248">⬆️</tg-emoji>'
        '<b> В ответ на задания вы сможете прислать ответ в любом виде: текст, файл и тд..</b></blockquote>\n'
        '<blockquote><tg-emoji emoji-id="5775896410780079073">🕓</tg-emoji>'
        '<b> Обработка проверки задания и платежа обрабатывается в течении 24 часов, обычно быстро)</b></blockquote>\n\n'
        f'<tg-emoji emoji-id="6028435952299413210">ℹ</tg-emoji> '
        f'<b>Мин сумма вывода: {MIN_WITHDRAWAL}₽</b>'
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="Поддержка",
            url=SUPPORT_LINK,
            icon_custom_emoji_id="5778208881301787450",
        )],
        [InlineKeyboardButton(text="◁ Назад", callback_data="main_menu")],
    ])
    await edit_with_media(cb.message, "help_menu", text, reply_markup=kb)
    await cb.answer()

# ══════════════════════════════════════════════════════════
#  ЗАДАНИЯ (пользователь)
# ══════════════════════════════════════════════════════════

@dp.callback_query(F.data == "tasks_list")
async def cb_tasks_list(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    loop = asyncio.get_running_loop()
    tasks = await loop.run_in_executor(None, db_get_active_tasks)
    user  = await loop.run_in_executor(None, db_get_user, cb.from_user.id)

    if not tasks:
        no_tasks = (
            '<blockquote><tg-emoji emoji-id="6039400853482246862">📥</tg-emoji> '
            '<b>Активных заданий еще нет</b></blockquote>'
        )
        await edit_with_media(cb.message, "tasks_list", no_tasks,
                              reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                                  [InlineKeyboardButton(text="◁ Назад", callback_data="main_menu")]
                              ]))
        await cb.answer()
        return

    done_ids = await loop.run_in_executor(None, db_completed_task_ids, user.get("id")) if user and user.get("id") else set()
    text = (
        '<blockquote><tg-emoji emoji-id="6034969813032374911">📦</tg-emoji> '
        '<b>Доступные задания</b></blockquote>'
    )
    await edit_with_media(cb.message, "tasks_list", text, reply_markup=kb_tasks_list(tasks, done_ids))
    await cb.answer()

@dp.callback_query(F.data == "referral_menu")
async def cb_referral_menu(cb: CallbackQuery):
    loop = asyncio.get_running_loop()
    ref_stats = await loop.run_in_executor(None, db_get_ref_stats, cb.from_user.id)
    ref_percent = await loop.run_in_executor(None, db_get_setting, "ref_percent", "10")
    bot_info = await bot.get_me()
    ref_link = f"https://t.me/{bot_info.username}?start=ref_{cb.from_user.id}"

    text = (
        f'<tg-emoji emoji-id="6033125983572201397">👥</tg-emoji> '
        f'<b>Реферальная система</b>\n\n'
        f'<blockquote>'
        f'<tg-emoji emoji-id="5870772616305839506">👥</tg-emoji> '
        f'<b>Приглашено:</b> {ref_stats["count"]}\n'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Заработано с рефок:</b> {ref_stats["earned"]:.2f}₽\n'
        f'<tg-emoji emoji-id="5902206159095339799">💸</tg-emoji> '
        f'<b>Ваш процент:</b> {ref_percent}%'
        f'</blockquote>\n\n'
        f'<tg-emoji emoji-id="6028435952299413210">ℹ</tg-emoji> '
        f'<b>За каждое выполненное задание вашим рефералом вы получаете {ref_percent}% от награды</b>'
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="Пригласить",
            url=f"https://t.me/share/url?url={quote(ref_link)}&text={quote('Тут бабосик дают за выполнение заданий')}",
            icon_custom_emoji_id="6033125983572201397",
        )],
        [InlineKeyboardButton(text="◁ Назад", callback_data="main_menu")],
    ])
    await edit_with_media(cb.message, "referral_menu", text, reply_markup=kb)
    await cb.answer()

@dp.callback_query(F.data.startswith("task_view_"))
async def cb_task_view(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    task_id = int(cb.data[len("task_view_"):] if cb.data.startswith("task_view_") else cb.data)
    loop    = asyncio.get_running_loop()
    task    = await loop.run_in_executor(None, db_get_task, task_id)
    if not task:
        await cb.answer("Задание уже неактуально", show_alert=True)
        return

    user = await loop.run_in_executor(None, db_get_user, cb.from_user.id)
    if task.get("task_type") == "quantitative":
        done = False
    else:
        done = bool(user and await loop.run_in_executor(None, db_has_completed, user["id"], task_id))
    text = txt_task(task)
    kb   = kb_task_detail(task_id, done)

    # Если у задания своя медиа - показываем её
    if task.get("media_type") and task.get("file_id"):
        if _has_media(cb.message):
            cls = _input_media_cls(task["media_type"])
            if cls:
                try:
                    await cb.message.edit_media(
                        media=cls(media=task["file_id"], caption=text),
                        reply_markup=kb,
                    )
                except Exception:
                    try:
                        await cb.message.delete()
                    except Exception:
                        pass
                    await _send_media(cb.message.chat.id, task["media_type"], task["file_id"], text, kb)
            else:
                try:
                    await cb.message.delete()
                except Exception:
                    pass
                await _send_media(cb.message.chat.id, task["media_type"], task["file_id"], text, kb)
        else:
            try:
                await cb.message.delete()
            except Exception:
                pass
            await _send_media(cb.message.chat.id, task["media_type"], task["file_id"], text, kb)
    else:
        await edit_with_media(cb.message, "task_detail", text, reply_markup=kb)

    await cb.answer()

# ── Отправка ответа на задание ────────────────────────────

@dp.callback_query(F.data.startswith("complete_task_"))
async def cb_complete_task(cb: CallbackQuery, state: FSMContext):
    task_id = int(cb.data[len("complete_task_"):] if cb.data.startswith("complete_task_") else cb.data)
    loop    = asyncio.get_running_loop()
    task    = await loop.run_in_executor(None, db_get_task, task_id)
    if not task:
        await cb.answer("Задание уже неактуально", show_alert=True)
        return

    user = await loop.run_in_executor(None, db_get_user, cb.from_user.id)
    if task.get("task_type") != "quantitative":
        if user and user.get("id") and await loop.run_in_executor(None, db_has_completed, user["id"], task_id):
            await cb.answer()
            return

    await state.update_data(task_id=task_id)
    await state.set_state(TaskComplete.waiting_answer)

    text = (
        f'<tg-emoji emoji-id="5884479287171485878">📦</tg-emoji> '
        f'<b>Задание: {task["title"]}</b>\n\n'
        f'<blockquote>'
        f'<tg-emoji emoji-id="5870753782874246579">✍</tg-emoji> '
        f'<b>Отправь свой ответ в любом формате\n</b>'
        f'<tg-emoji emoji-id="5775896410780079073">🕓</tg-emoji> '
        f'<b>Он уйдёт на проверку админу.</b>'
        f'</blockquote>'
    )
    try:
        sent = await edit_with_media(cb.message, "task_answer", text, reply_markup=kb_cancel("tasks_list"))
        msg_id = sent.message_id if sent else cb.message.message_id
        chat_id = sent.chat.id if sent else cb.message.chat.id
    except Exception as e:
        log.warning(f"edit_with_media в complete_task упал: {e}")
        msg_id = cb.message.message_id
        chat_id = cb.message.chat.id
    await state.update_data(bot_msg_id=msg_id, bot_chat_id=chat_id)
    await cb.answer()


@dp.message(TaskComplete.waiting_answer)
async def process_task_answer(msg: Message, state: FSMContext):
    data = await state.get_data()
    task_id = data.get("task_id")
    bot_msg_id = data.get("bot_msg_id")
    bot_chat_id = data.get("bot_chat_id")
    loop = asyncio.get_running_loop()

    task = await loop.run_in_executor(None, db_get_task, task_id)
    user = await loop.run_in_executor(None, db_get_user, msg.from_user.id)
    if not task or not user:
        await state.clear()
        return

    # Разбираем тип ответа
    answer_text = answer_media_type = answer_file_id = None
    if msg.text:
        answer_text = msg.text
    elif msg.photo:
        answer_file_id, answer_media_type = msg.photo[-1].file_id, "photo"
        answer_text = msg.caption or ""
    elif msg.video:
        answer_file_id, answer_media_type = msg.video.file_id, "video"
        answer_text = msg.caption or ""
    elif msg.animation:
        answer_file_id, answer_media_type = msg.animation.file_id, "animation"
        answer_text = msg.caption or ""
    elif msg.document:
        answer_file_id, answer_media_type = msg.document.file_id, "document"
        answer_text = msg.caption or ""
    elif msg.voice:
        answer_file_id, answer_media_type = msg.voice.file_id, "voice"
    elif msg.video_note:
        answer_file_id, answer_media_type = msg.video_note.file_id, "video_note"
    elif msg.sticker:
        answer_file_id, answer_media_type = msg.sticker.file_id, "sticker"
    else:
        await msg.answer(
            '<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> '
            'Неподдерживаемый тип. Отправь текст или медиа.'
        )
        return

    completion_id = await loop.run_in_executor(
        None, db_create_completion,
        user.get("id"), task_id, answer_text, answer_media_type, answer_file_id,
    )
    if completion_id is None:
        await state.clear()
        await msg.answer(
            '<blockquote><tg-emoji emoji-id="5775896410780079073">🕓</tg-emoji> '
            '<b>Подожди, твой предыдущий ответ ещё на проверке</b></blockquote>'
        )
        return

    await state.clear()

    # Формируем сообщение для канала счетов
    uname = f"@{msg.from_user.username}" if msg.from_user.username else f"#{msg.from_user.id}"
    info = (
        f'<b>Новое выполнение</b>\n\n'
        f'<blockquote>'
        f'<b>Задание:</b> {task["title"]}\n'
        f'<b>Пользователь:</b> {uname}\n'
        f'<b>Награда:</b> {task["reward"]:.0f}₽'
        f'</blockquote>'
    )
    if answer_text:
        info += (
            f'\n\n<b>Ответ:</b>\n<blockquote>{answer_text}</blockquote>'
        )

    kb = kb_invoice(completion_id)
    channel_msg = None

    try:
        if answer_media_type == "video_note":
            channel_msg = await bot.send_message(ANSWERS_CHANNEL_ID, info, reply_markup=kb)
            await bot.send_video_note(ANSWERS_CHANNEL_ID, answer_file_id)
        elif answer_media_type in ("photo", "video", "animation", "document", "voice", "sticker"):
            fn_map = {
                "photo":     bot.send_photo,
                "video":     bot.send_video,
                "animation": bot.send_animation,
                "document":  bot.send_document,
                "voice":     bot.send_voice,
                "sticker":   bot.send_sticker,
            }
            fn = fn_map.get(answer_media_type)
            if fn:
                kw = {} if answer_media_type == "sticker" else {"caption": info, "reply_markup": kb}
                channel_msg = await fn(ANSWERS_CHANNEL_ID, answer_file_id, **kw)
                if answer_media_type == "sticker":
                    channel_msg = await bot.send_message(ANSWERS_CHANNEL_ID, info, reply_markup=kb)
            else:
                channel_msg = await bot.send_message(ANSWERS_CHANNEL_ID, info, reply_markup=kb)
        else:
            channel_msg = await bot.send_message(ANSWERS_CHANNEL_ID, info, reply_markup=kb)
    except Exception as e:
        log.error(f"Ошибка отправки в канал счетов: {e}")

    if channel_msg:
        await loop.run_in_executor(None, db_set_completion_channel_msg, completion_id, channel_msg.message_id)

    confirm_text = (
        '<blockquote><tg-emoji emoji-id="5775896410780079073">🕓</tg-emoji> '
        '<b>Ответ отправлен на проверку</b></blockquote>'
    )
    confirm_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="В меню",
            callback_data="main_menu",
            icon_custom_emoji_id="5873147866364514353",
        )
    ]])

    # Загружаем медиа для "Задание отправлено"
    submitted_media = await get_media("task_submitted")
    confirm_msg = None

    if submitted_media:
        # Есть медиа для task_submitted - меняем и медиа и подпись
        cls = _input_media_cls(submitted_media["media_type"])
        if cls:
            try:
                confirm_msg = await bot.edit_message_media(
                    chat_id=bot_chat_id,
                    message_id=bot_msg_id,
                    media=cls(media=submitted_media["file_id"], caption=confirm_text),
                    reply_markup=confirm_kb,
                )
            except Exception:
                try:
                    await bot.delete_message(chat_id=bot_chat_id, message_id=bot_msg_id)
                except Exception:
                    pass
                confirm_msg = await _send_media(
                    msg.chat.id,
                    submitted_media["media_type"],
                    submitted_media["file_id"],
                    confirm_text,
                    confirm_kb,
                )
    else:
        # Нет медиа для task_submitted - убираем медиа, шлём текст
        try:
            await bot.delete_message(chat_id=bot_chat_id, message_id=bot_msg_id)
        except Exception:
            pass
        confirm_msg = await bot.send_message(
            msg.chat.id,
            confirm_text,
            reply_markup=confirm_kb,
        )

    # Удаляем сообщение пользователя (его ответ)
    try:
        await msg.delete()
    except Exception:
        pass
    # Сохраняем ID этого сообщения в БД
    with sqlite3.connect(DB_PATH) as con:
        con.execute(
            "UPDATE completions SET user_confirm_msg_id=? WHERE id=?",
            (confirm_msg.message_id, completion_id)
        )
        con.commit()

# ══════════════════════════════════════════════════════════
#  КАНАЛ СЧЕТОВ: ОДОБРИТЬ / ОТКЛОНИТЬ
# ══════════════════════════════════════════════════════════

@dp.callback_query(F.data.startswith("inv_approve_"))
async def cb_inv_approve(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return

    completion_id = int(cb.data[len("inv_approve_"):] if cb.data.startswith("inv_approve_") else cb.data)
    loop          = asyncio.get_running_loop()
    completion    = await loop.run_in_executor(None, db_get_completion, completion_id)

    if not completion:
        await cb.answer("Запись не найдена", show_alert=True)
        return
    if completion["status"] != "pending":
        await cb.answer("Уже обработано", show_alert=True)
        return

    task = await loop.run_in_executor(None, db_get_task, completion["task_id"])
    if not task:
        await cb.answer("Задание уже неактуально", show_alert=True)
        return

    await loop.run_in_executor(None, db_update_completion_status, completion_id, "approved")
    user_rec = await loop.run_in_executor(None, db_get_user_by_id, completion["user_id"])

    # Начисляем в total_earned
    if user_rec:
        with sqlite3.connect(DB_PATH) as con:
            con.execute(
                "UPDATE users SET total_earned = total_earned + ? WHERE tg_id=?",
                (task["reward"], user_rec["tg_id"])
            )
            con.commit()
        # Если одноразовое - удаляем задание после одобрения
        if task.get("task_type") == "onetime":
            await loop.run_in_executor(None, db_delete_task, task["id"])

        # Если количественное - проверяем достигнут ли лимит
        elif task.get("task_type") == "quantitative":
            with sqlite3.connect(DB_PATH) as con:
                done_count = con.execute(
                    "SELECT COUNT(*) FROM completions WHERE task_id=? AND status='approved'",
                    (task["id"],)
                ).fetchone()[0]
            if done_count >= task.get("max_completions", 0):
                await loop.run_in_executor(None, db_delete_task, task["id"])

    user_rec = await loop.run_in_executor(None, db_get_user_by_id, completion["user_id"])

    if user_rec:
        await loop.run_in_executor(None, db_add_balance, user_rec["tg_id"], task["reward"])

        # Начисляем реферальный бонус
        try:
            ref_percent_str = db_get_setting("ref_percent", "10")
            ref_percent_val = float(ref_percent_str)
            with sqlite3.connect(DB_PATH) as con:
                ref_row = con.execute(
                    "SELECT referred_by FROM users WHERE id=?", (completion["user_id"],)
                ).fetchone()
                if ref_row and ref_row[0]:
                    referrer_row = con.execute(
                        "SELECT tg_id FROM users WHERE id=?", (ref_row[0],)
                    ).fetchone()
                    if referrer_row:
                        bonus = round(task["reward"] * ref_percent_val / 100, 2)
                        referrer_tg_id = referrer_row[0]
                        con.execute(
                            "UPDATE users SET balance = balance + ?, total_earned = total_earned + ? WHERE tg_id=?",
                            (bonus, bonus, referrer_tg_id)
                        )
                        con.execute(
                            "INSERT INTO ref_payouts (referrer_id, from_user, amount) VALUES (?,?,?)",
                            (ref_row[0], completion["user_id"], bonus)
                        )
                        con.commit()
                        bonus_text = (
                            f'<blockquote><tg-emoji emoji-id="5890848474563352982">💰</tg-emoji> '
                            f'<b>С рефки капнул бабос: {bonus:.0f}₽</b></blockquote>'
                        )
                        bonus_kb = InlineKeyboardMarkup(inline_keyboard=[[
                            InlineKeyboardButton(
                                text="В меню",
                                callback_data="main_menu",
                                icon_custom_emoji_id="5873147866364514353",
                            )
                        ]])
                        try:
                            await send_with_media(referrer_tg_id, "ref_bonus", bonus_text, reply_markup=bonus_kb)
                        except Exception as e:
                            log.warning(f"Не удалось отправить реф бонус: {e}")
        except Exception as e:
            log.warning(f"Ошибка реф системы: {e}")

        approve_text = (
            f'<tg-emoji emoji-id="6041731551845159060">🎉</tg-emoji> '
            f'<b>Задание выполнено)</b>\n\n'
            f'<blockquote>'
            f'<tg-emoji emoji-id="6037475557082403885">📁</tg-emoji> '
            f'<b>Задание: {task["title"]}</b>\n'
            f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
            f'<b>Начислено:</b> <code>{task["reward"]:.0f}</code><b>₽</b>'
            f'</blockquote>'
        )
        approve_kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="В меню",
                callback_data="main_menu",
                icon_custom_emoji_id="5873147866364514353",
            )
        ]])
        confirm_msg_id = completion.get("user_confirm_msg_id")
        try:
            approved_media = await get_media("payment_approved")
            if confirm_msg_id and approved_media:
                cls = _input_media_cls(approved_media["media_type"])
                try:
                    await bot.edit_message_media(
                        chat_id=user_rec["tg_id"],
                        message_id=confirm_msg_id,
                        media=cls(media=approved_media["file_id"], caption=approve_text),
                        reply_markup=approve_kb,
                    )
                except Exception:
                    try:
                        await bot.delete_message(chat_id=user_rec["tg_id"], message_id=confirm_msg_id)
                    except Exception:
                        pass
                    await _send_media(user_rec["tg_id"], approved_media["media_type"], approved_media["file_id"],
                                      approve_text, approve_kb)
            elif confirm_msg_id:
                try:
                    await bot.edit_message_text(approve_text, chat_id=user_rec["tg_id"], message_id=confirm_msg_id,
                                                reply_markup=approve_kb)
                except Exception:
                    try:
                        await bot.delete_message(chat_id=user_rec["tg_id"], message_id=confirm_msg_id)
                    except Exception:
                        pass
                    await bot.send_message(user_rec["tg_id"], approve_text, reply_markup=approve_kb)
            else:
                await send_with_media(user_rec["tg_id"], "payment_approved", approve_text, reply_markup=approve_kb)
        except Exception as e:
            log.warning(f"Не удалось уведомить пользователя: {e}")

    # Обновляем сообщение в канале - убираем кнопки
    try:
        done_kb = kb_invoice_done("Выплачено", "5870633910337015697")
        await cb.message.edit_reply_markup(reply_markup=done_kb)
    except Exception as e:
        log.warning(f"Не удалось обновить сообщение канала: {e}")

    await cb.answer()


@dp.callback_query(F.data.startswith("inv_reject_"))
async def cb_inv_reject(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return

    completion_id = int(cb.data[len("inv_reject_"):] if cb.data.startswith("inv_reject_") else cb.data)
    loop          = asyncio.get_running_loop()
    completion    = await loop.run_in_executor(None, db_get_completion, completion_id)

    if not completion:
        await cb.answer("Запись не найдена", show_alert=True)
        return
    if completion["status"] != "pending":
        await cb.answer("Уже обработано", show_alert=True)
        return

    task = await loop.run_in_executor(None, db_get_task, completion["task_id"])
    await loop.run_in_executor(None, db_update_completion_status, completion_id, "rejected")
    user_rec = await loop.run_in_executor(None, db_get_user_by_id, completion["user_id"])

    if user_rec:
        task_name = task["title"] if task else "-"
        reject_text = (
            f'<tg-emoji emoji-id="5774077015388852135">❌</tg-emoji> '
            f'<b>Задание провалено(</b>\n\n'
            f'<blockquote>'
            f'<tg-emoji emoji-id="6037475557082403885">📁</tg-emoji> '
            f'<b>Задание: {task_name}</b>\n'
            f'<tg-emoji emoji-id="6030657343744644592">🔁</tg-emoji> '
            f'<b>Попробуй ещё раз</b>'
            f'</blockquote>'
        )
        reject_kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="В меню",
                callback_data="main_menu",
                icon_custom_emoji_id="5873147866364514353",
            )
        ]])
        # Пробуем отредактировать сообщение "Ответ отправлен на проверку"
        confirm_msg_id = completion.get("user_confirm_msg_id")
        try:
            rejected_media = await get_media("payment_rejected")
            if confirm_msg_id and rejected_media:
                cls = _input_media_cls(rejected_media["media_type"])
                try:
                    await bot.edit_message_media(
                        chat_id=user_rec["tg_id"],
                        message_id=confirm_msg_id,
                        media=cls(media=rejected_media["file_id"], caption=reject_text),
                        reply_markup=reject_kb,
                    )
                except Exception:
                    try:
                        await bot.delete_message(chat_id=user_rec["tg_id"], message_id=confirm_msg_id)
                    except Exception:
                        pass
                    await _send_media(user_rec["tg_id"], rejected_media["media_type"], rejected_media["file_id"],
                                      reject_text, reject_kb)
            elif confirm_msg_id:
                try:
                    await bot.edit_message_text(reject_text, chat_id=user_rec["tg_id"], message_id=confirm_msg_id,
                                                reply_markup=reject_kb)
                except Exception:
                    try:
                        await bot.delete_message(chat_id=user_rec["tg_id"], message_id=confirm_msg_id)
                    except Exception:
                        pass
                    await bot.send_message(user_rec["tg_id"], reject_text, reply_markup=reject_kb)
            else:
                await send_with_media(user_rec["tg_id"], "payment_rejected", reject_text, reply_markup=reject_kb)
        except Exception as e:
            log.warning(f"Не удалось уведомить пользователя: {e}")

    try:
        done_kb = kb_invoice_done("Отклонено", "5870657884844462243")
        await cb.message.edit_reply_markup(reply_markup=done_kb)
    except Exception as e:
        log.warning(f"Не удалось обновить сообщение канала: {e}")

    await cb.answer()

# ══════════════════════════════════════════════════════════
#  ВЫВОД СРЕДСТВ
# ══════════════════════════════════════════════════════════

@dp.callback_query(F.data == "withdrawal_menu")
async def cb_withdrawal_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    loop = asyncio.get_running_loop()
    user = await loop.run_in_executor(None, db_get_user, cb.from_user.id)
    bal  = user.get("balance", 0.0) if user else 0.0
    if bal < MIN_WITHDRAWAL:
        await cb.answer(
            f"Недостаточно средств\n\nВаш баланс: {bal:.2f}₽\nМинимум для вывода: {MIN_WITHDRAWAL}₽",
            show_alert=True
        )
        return

    text = (
        f'<tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> '
        f'<b>Выбери способ вывода:</b>\n\n'
        f'<blockquote>'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Баланс:</b> <code>{bal:.2f}₽</code>\n'
        f'<tg-emoji emoji-id="6028435952299413210">ℹ</tg-emoji> '
        f'<b>Минимум для вывода:</b> <code>{MIN_WITHDRAWAL}₽</code>'
        f'</blockquote>'
    )
    await edit_with_media(cb.message, "withdrawal_menu", text, reply_markup=kb_withdrawal())
    await cb.answer()


async def _start_withdraw(cb: CallbackQuery, state: FSMContext, method: str,
                          media_key: str, icon_id: str, method_name: str):
    loop = asyncio.get_running_loop()
    user = await loop.run_in_executor(None, db_get_user, cb.from_user.id)
    bal  = user["balance"] if user else 0.0

    if bal < MIN_WITHDRAWAL:
        await cb.answer(f"❌ На балансе недостаточно средств!\n\nМинимальная сумма для вывода: {MIN_WITHDRAWAL}₽", show_alert=True)
        return

    await state.update_data(withdraw_method=method, withdraw_balance=bal)
    await state.set_state(WithdrawState.amount)

    text = (
        f'<blockquote>'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Введи сумму для вывода, "мин.</b> <code>{MIN_WITHDRAWAL}</code>₽<b>", доступно:</b> <code>{bal:.2f}</code><b>₽</b>'
        f'</blockquote>'
    )
    sent = await edit_with_media(cb.message, media_key, text, reply_markup=kb_cancel("withdrawal_menu"))
    msg_id  = sent.message_id if sent else cb.message.message_id
    chat_id = sent.chat.id    if sent else cb.message.chat.id
    await state.update_data(bot_msg_id=msg_id, bot_chat_id=chat_id)
    await cb.answer()


@dp.callback_query(F.data == "withdraw_card")
async def cb_withdraw_card(cb: CallbackQuery, state: FSMContext):
    await _start_withdraw(cb, state, "card", "withdrawal_card", "5879814368572478751", "Карта")


@dp.callback_query(F.data == "withdraw_crypto")
async def cb_withdraw_crypto(cb: CallbackQuery, state: FSMContext):
    await _start_withdraw(cb, state, "crypto", "withdrawal_crypto", "5260752406890711732", "CryptoBot")


@dp.message(WithdrawState.amount)
async def process_withdraw_amount(msg: Message, state: FSMContext):
    data = await state.get_data()
    error_msg_id = data.get("error_msg_id")

    # Удаляем предыдущее сообщение об ошибке
    if error_msg_id:
        try:
            await bot.delete_message(chat_id=msg.chat.id, message_id=error_msg_id)
        except Exception:
            pass
        await state.update_data(error_msg_id=None)

    try:
        await msg.delete()
    except Exception:
        pass

    try:
        amount = float(msg.text.replace(",", ".").strip())
        if amount <= 0:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        err = await bot.send_message(msg.chat.id,
            '<blockquote><tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> '
            '<b>Введи корректную сумму.</b></blockquote>')
        await state.update_data(error_msg_id=err.message_id)
        return

    if amount < MIN_WITHDRAWAL:
        err = await bot.send_message(msg.chat.id,
                                     f'<blockquote><tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> '
                                     f'<b>Минимальная сумма вывода: </b><code>{MIN_WITHDRAWAL}₽</code></blockquote>')
        await state.update_data(error_msg_id=err.message_id)
        return

    loop = asyncio.get_running_loop()
    user = await loop.run_in_executor(None, db_get_user, msg.from_user.id)
    if not user or user["balance"] < amount:
        err = await bot.send_message(msg.chat.id,
            '<blockquote><tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> '
            '<b>Недостаточно средств на балансе.</b></blockquote>')
        await state.update_data(error_msg_id=err.message_id)
        return

    data        = await state.get_data()
    method      = data.get("withdraw_method", "card")
    bot_msg_id  = data.get("bot_msg_id")
    bot_chat_id = data.get("bot_chat_id")

    await state.update_data(withdraw_amount=amount)

    if method == "crypto":
        withdrawal_id = await loop.run_in_executor(
            None, db_create_withdrawal, user["id"], amount, method, "CryptoBot"
        )
        await state.clear()

        uname = f"@{msg.from_user.username}" if msg.from_user.username else f"#{msg.from_user.id}"
        crypto_text = (
            f'<b>Заявка на вывод</b>\n\n'
            f'<blockquote>'
            f'<b>Пользователь:</b> {uname}\n'
            f'<b>Сумма:</b> {amount:.2f}₽\n'
            f'<b>Способ:</b> CryptoBot'
            f'</blockquote>'
        )
        try:
            await bot.send_message(
                INVOICE_CHANNEL_ID, crypto_text,
                reply_markup=kb_card_invoice(withdrawal_id)
            )
        except Exception as e:
            log.error(f"Ошибка отправки в канал выплат: {e}")

        crypto_confirm_text = (
            f'<tg-emoji emoji-id="5983150113483134607">⏰</tg-emoji> '
            f'<b>Ожидайте подтверждения выплаты</b>\n\n'
            f'<blockquote>'
            f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
            f'<b>Сумма:</b> {amount:.2f}₽\n'
            f'<tg-emoji emoji-id="5260752406890711732">👾</tg-emoji> '
            f'<b>Способ:</b> CryptoBot'
            f'</blockquote>'
        )
        tasks_kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="В меню",
                callback_data="main_menu",
                icon_custom_emoji_id="5873147866364514353",
            )
        ]])
        confirm_sent = await edit_by_id_with_media(bot_chat_id, bot_msg_id, "withdrawal_crypto_confirm",
                                                   crypto_confirm_text, tasks_kb)

        with sqlite3.connect(DB_PATH) as con:
            con.execute(
                "UPDATE withdrawals SET user_confirm_msg_id=? WHERE id=?",
                (confirm_sent.message_id, withdrawal_id)
            )
            con.commit()
        return

        # Карта - спрашиваем номер карты
    await state.set_state(WithdrawState.details)
    text = '<blockquote><tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> <b>Введи номер карты или телефона СБП:</b></blockquote>'
    sent = await edit_by_id_with_media(bot_chat_id, bot_msg_id, "withdrawal_card_number", text,
                                       kb_cancel("withdrawal_menu"))
    await state.update_data(bot_msg_id=sent.message_id, bot_chat_id=sent.chat.id)


@dp.message(WithdrawState.details)
async def process_withdraw_details(msg: Message, state: FSMContext):
    card = (msg.text or "").strip()
    if not card:
        await msg.answer('<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> Введи корректный номер карты.')
        return

    data        = await state.get_data()
    bot_msg_id  = data.get("bot_msg_id")
    bot_chat_id = data.get("bot_chat_id")

    await state.update_data(withdraw_card=card)
    await state.set_state(WithdrawState.fio)

    try:
        await msg.delete()
    except Exception:
        pass

    text = '<blockquote><tg-emoji emoji-id="6035084557378654059">👤</tg-emoji> <b>Введи ФИО получателя:</b></blockquote>'
    sent = await edit_by_id_with_media(bot_chat_id, bot_msg_id, "withdrawal_fio", text, kb_cancel("withdrawal_menu"))
    await state.update_data(bot_msg_id=sent.message_id, bot_chat_id=sent.chat.id)

@dp.message(WithdrawState.fio)
async def process_withdraw_fio(msg: Message, state: FSMContext):
    fio = (msg.text or "").strip()
    if not fio:
        await msg.answer('<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> Введи ФИО.')
        return

    data        = await state.get_data()
    bot_msg_id  = data.get("bot_msg_id")
    bot_chat_id = data.get("bot_chat_id")

    await state.update_data(withdraw_fio=fio)
    await state.set_state(WithdrawState.bank)

    try:
        await msg.delete()
    except Exception:
        pass

    text = '<blockquote><tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> <b>Введи название банка:</b></blockquote>'
    sent = await edit_by_id_with_media(bot_chat_id, bot_msg_id, "withdrawal_bank", text, kb_cancel("withdrawal_menu"))
    await state.update_data(bot_msg_id=sent.message_id, bot_chat_id=sent.chat.id)


@dp.message(WithdrawState.bank)
async def process_withdraw_bank(msg: Message, state: FSMContext):
    bank = (msg.text or "").strip()
    if not bank:
        await msg.answer('<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> Введи название банка.')
        return

    data        = await state.get_data()
    amount      = data.get("withdraw_amount", 0.0)
    card        = data.get("withdraw_card", "")
    fio         = data.get("withdraw_fio", "")
    bot_msg_id  = data.get("bot_msg_id")
    bot_chat_id = data.get("bot_chat_id")

    loop = asyncio.get_running_loop()
    user = await loop.run_in_executor(None, db_get_user, msg.from_user.id)
    if not user or user["balance"] < amount:
        await msg.answer('<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> Недостаточно средств.')
        await state.clear()
        return

    details = f"{card} | {fio} | {bank}"
    uname   = f"@{msg.from_user.username}" if msg.from_user.username else f"#{msg.from_user.id}"

    withdrawal_id = await loop.run_in_executor(
        None, db_create_withdrawal, user["id"], amount, "card", details
    )
    await state.clear()

    card_text = (
        f'<b>Заявка на вывод</b>\n\n'
        f'<blockquote>'
        f'<b>Пользователь:</b> {uname}\n'
        f'<b>Сумма:</b> {amount:.2f}₽\n'
        f'<b>Карта:</b> {card}\n'
        f'<b>ФИО:</b> {fio}\n'
        f'<b>Банк:</b> {bank}'
        f'</blockquote>'
    )
    try:
        await bot.send_message(
            INVOICE_CHANNEL_ID, card_text,
            reply_markup=kb_card_invoice(withdrawal_id)
        )
    except Exception as e:
        log.error(f"Ошибка отправки в канал карт: {e}")

    try:
        await msg.delete()
    except Exception:
        pass

    tasks_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="В меню",
            callback_data="main_menu",
            icon_custom_emoji_id="5873147866364514353",
        )
    ]])
    confirm_text = (
        f'<tg-emoji emoji-id="5983150113483134607">⏰</tg-emoji> '
        f'<b>Ожидайте подтверждения выплаты</b>\n\n'
        f'<blockquote>'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Сумма:</b> {amount:.2f}₽\n'
        f'<tg-emoji emoji-id="5769126056262898415">👛</tg-emoji> '
        f'<b>Карта:</b> {card}\n'
        f'<tg-emoji emoji-id="6035084557378654059">👤</tg-emoji> '
        f'<b>ФИО:</b> {fio}\n'
        f'<tg-emoji emoji-id="5873147866364514353">🏘</tg-emoji> '
        f'<b>Банк:</b> {bank}'
        f'</blockquote>'
    )
    confirm_sent = await edit_by_id_with_media(bot_chat_id, bot_msg_id, "withdrawal_card_confirm", confirm_text, tasks_kb)

    with sqlite3.connect(DB_PATH) as con:
        con.execute(
            "UPDATE withdrawals SET user_confirm_msg_id=? WHERE id=?",
            (confirm_sent.message_id, withdrawal_id)
        )
        con.commit()

# ══════════════════════════════════════════════════════════
#  АДМИН ПАНЕЛЬ
# ══════════════════════════════════════════════════════════

@dp.callback_query(F.data == "admin_panel")
async def cb_admin_panel(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    await state.clear()

    loop  = asyncio.get_running_loop()
    stats = await loop.run_in_executor(None, db_get_stats)

    ref_percent = db_get_setting("ref_percent", "10")
    text = (
        '<tg-emoji emoji-id="5870930636742595124">📊</tg-emoji> '
        '<b>Статистика</b>\n\n'
        '<blockquote>'
        f'<tg-emoji emoji-id="5870772616305839506">👥</tg-emoji> '
        f'<b>Пользователей:</b> {stats["users"]}\n'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Выплат:</b> {stats["payouts"]}\n'
        f'<tg-emoji emoji-id="5879814368572478751">🏧</tg-emoji> '
        f'<b>Сумма выплат:</b> {stats["payouts_sum"]:.0f}₽\n'
        f'<tg-emoji emoji-id="5902206159095339799">💸</tg-emoji> '
        f'<b>Реф процент:</b> {ref_percent}%'
        '</blockquote>'
    )
    await edit_with_media(cb.message, "admin_panel", text, reply_markup=kb_admin_panel())
    await cb.answer()

@dp.callback_query(F.data == "admin_ref_percent")
async def cb_admin_ref_percent(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    current = db_get_setting("ref_percent", "10")
    await state.set_state(AdminRefPercent.waiting)
    text = (
        f'<blockquote><tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> '
        f'<b>Введи новый процент:</b></blockquote>'
    )
    try:
        sent = await cb.message.edit_text(text, reply_markup=kb_cancel("admin_panel"))
    except Exception:
        sent = await bot.send_message(cb.from_user.id, text, reply_markup=kb_cancel("admin_panel"))
    await state.update_data(step_msg_id=sent.message_id, step_chat_id=sent.chat.id)
    await cb.answer()


@dp.message(AdminRefPercent.waiting)
async def process_ref_percent(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    try:
        val = float(msg.text.replace(",", ".").strip())
        if val <= 0 or val > 100:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        await msg.answer(
            '<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> '
            'Введи число от 1 до 100.'
        )
        return

    data = await state.get_data()
    step_msg_id  = data.get("step_msg_id")
    step_chat_id = data.get("step_chat_id")

    db_set_setting("ref_percent", str(val))
    await state.clear()

    try:
        await msg.delete()
    except Exception:
        pass
    if step_msg_id and step_chat_id:
        try:
            await bot.delete_message(chat_id=step_chat_id, message_id=step_msg_id)
        except Exception:
            pass

    loop = asyncio.get_running_loop()
    stats = await loop.run_in_executor(None, db_get_stats)
    text = (
        '<tg-emoji emoji-id="5870930636742595124">📊</tg-emoji> '
        '<b>Статистика</b>\n\n'
        '<blockquote>'
        f'<tg-emoji emoji-id="5870772616305839506">👥</tg-emoji> '
        f'<b>Пользователей:</b> {stats["users"]}\n'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Выплат:</b> {stats["payouts"]}\n'
        f'<tg-emoji emoji-id="5879814368572478751">🏧</tg-emoji> '
        f'<b>Сумма выплат:</b> {stats["payouts_sum"]:.0f}₽\n'
        f'<tg-emoji emoji-id="5902206159095339799">💸</tg-emoji> '
        f'<b>Реф процент:</b> {val:.0f}%'
        '</blockquote>'
    )
    await bot.send_message(msg.from_user.id, text, reply_markup=kb_admin_panel())

# ── Задания ───────────────────────────────────────────────

@dp.callback_query(F.data == "admin_tasks")
async def cb_admin_tasks(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    await state.clear()

    loop  = asyncio.get_running_loop()
    tasks = await loop.run_in_executor(None, db_get_active_tasks)

    text = (
        '<blockquote><tg-emoji emoji-id="6034969813032374911">📦</tg-emoji> '
        '<b>Управление заданиями</b></blockquote>'
    )
    await edit_with_media(cb.message, "tasks_admin", text, reply_markup=kb_admin_tasks(tasks))
    await cb.answer()


@dp.callback_query(F.data.startswith("admin_task_view_"))
async def cb_admin_task_view(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    task_id = int(cb.data[len("admin_task_view_"):] if cb.data.startswith("admin_task_view_") else cb.data)
    loop    = asyncio.get_running_loop()
    task    = await loop.run_in_executor(None, db_get_task, task_id)
    if not task:
        await cb.answer("Задание уже неактуально", show_alert=True)
        return

    text = (
        f'<tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> '
        f'<b>Инфа о заданке</b>\n\n'
        f'<blockquote>'
        f'<tg-emoji emoji-id="6037475557082403885">📁</tg-emoji> '
        f'<b>Задание:</b> {task["title"]}\n'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Награда:</b> {task["reward"]:.0f}₽\n'
        f'<tg-emoji emoji-id="6028435952299413210">ℹ️</tg-emoji> '
        f'<b>Тип:</b> {"Бесконечное" if task.get("task_type") == "infinite" else "Одноразовое"}'
        f'</blockquote>'
    )
    if task.get("media_type") and task.get("file_id"):
        try:
            await cb.message.delete()
        except Exception:
            pass
        await _send_media(cb.message.chat.id, task["media_type"], task["file_id"], text, kb_admin_task_view(task_id))
    else:
        await edit_with_media(cb.message, "task_detail", text, reply_markup=kb_admin_task_view(task_id))
    await cb.answer()


@dp.callback_query(F.data.startswith("admin_task_deactivate_"))
async def cb_admin_task_deactivate(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    task_id = int(cb.data[len("admin_task_deactivate_"):] if cb.data.startswith("admin_task_deactivate_") else cb.data)
    loop    = asyncio.get_running_loop()
    await loop.run_in_executor(None, db_deactivate_task, task_id)
    await cb.answer()

    tasks = await loop.run_in_executor(None, db_get_active_tasks)
    text = (
        '<blockquote><tg-emoji emoji-id="6034969813032374911">📦</tg-emoji> '
        '<b>Управление заданиями</b></blockquote>'
    )
    await edit_with_media(cb.message, "tasks_admin", text, reply_markup=kb_admin_tasks(tasks))

# ── Редактирование задания ────────────────────────────────

@dp.callback_query(F.data.startswith("admin_edit_title_"))
async def cb_admin_edit_title(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    task_id = int(cb.data[len("admin_edit_title_"):])
    await state.set_state(TaskEdit.title)
    await state.update_data(edit_task_id=task_id)

    try:
        await cb.message.delete()
    except Exception:
        pass

    text = (
        '<blockquote><tg-emoji emoji-id="5870676941614354370">🖋</tg-emoji> '
        '<b>Введи новое название задания:</b></blockquote>'
    )
    sent = await bot.send_message(cb.from_user.id, text, reply_markup=kb_cancel(f"admin_task_view_{task_id}"))
    await state.update_data(step_msg_id=sent.message_id, step_chat_id=sent.chat.id)
    await cb.answer()

@dp.message(TaskEdit.title)
async def process_edit_title(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    data    = await state.get_data()
    task_id = data.get("edit_task_id")
    new_val = (msg.text or "").strip()
    if not new_val:
        await msg.answer('<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> Название не может быть пустым.')
        return

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, db_update_task_field, task_id, "title", new_val)
    await _edit_task_broadcasts(task_id)
    await state.clear()

    try:
        await msg.delete()
    except Exception:
        pass
    try:
        await bot.delete_message(chat_id=data["step_chat_id"], message_id=data["step_msg_id"])
    except Exception:
        pass

    task = await loop.run_in_executor(None, db_get_task, task_id)
    await _send_admin_task_card(msg.from_user.id, task)


@dp.callback_query(F.data.startswith("admin_edit_desc_"))
async def cb_admin_edit_desc(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    task_id = int(cb.data[len("admin_edit_desc_"):])
    await state.set_state(TaskEdit.description)
    await state.update_data(edit_task_id=task_id)

    try:
        await cb.message.delete()
    except Exception:
        pass

    text = (
        '<blockquote><tg-emoji emoji-id="5870753782874246579">✍</tg-emoji> '
        '<b>Введи новое описание задания:</b></blockquote>'
    )
    sent = await bot.send_message(cb.from_user.id, text, reply_markup=kb_cancel(f"admin_task_view_{task_id}"))
    await state.update_data(step_msg_id=sent.message_id, step_chat_id=sent.chat.id)
    await cb.answer()


@dp.message(TaskEdit.description)
async def process_edit_desc(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    data    = await state.get_data()
    task_id = data.get("edit_task_id")
    new_val = (msg.text or "").strip()
    if not new_val:
        await msg.answer('<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> Описание не может быть пустым.')
        return

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, db_update_task_field, task_id, "description", new_val)
    await _edit_task_broadcasts(task_id)
    await state.clear()

    try:
        await msg.delete()
    except Exception:
        pass
    try:
        await bot.delete_message(chat_id=data["step_chat_id"], message_id=data["step_msg_id"])
    except Exception:
        pass

    task = await loop.run_in_executor(None, db_get_task, task_id)
    await _send_admin_task_card(msg.from_user.id, task)


@dp.callback_query(F.data.startswith("admin_edit_price_"))
async def cb_admin_edit_price(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    task_id = int(cb.data[len("admin_edit_price_"):])
    await state.set_state(TaskEdit.price)
    await state.update_data(edit_task_id=task_id)

    try:
        await cb.message.delete()
    except Exception:
        pass

    text = (
        '<blockquote><tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        '<b>Введи новую цену задания:</b></blockquote>'
    )
    sent = await bot.send_message(cb.from_user.id, text, reply_markup=kb_cancel(f"admin_task_view_{task_id}"))
    await state.update_data(step_msg_id=sent.message_id, step_chat_id=sent.chat.id)
    await cb.answer()


@dp.message(TaskEdit.price)
async def process_edit_price(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    data = await state.get_data()
    task_id = data.get("edit_task_id")
    try:
        new_val = float((msg.text or "").replace(",", ".").strip())
        if new_val <= 0:
            raise ValueError
    except (ValueError, TypeError):
        await msg.answer('<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> Введи корректную сумму.')
        return

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, db_update_task_field, task_id, "reward", new_val)
    await _edit_task_broadcasts(task_id)
    await state.clear()

    try:
        await msg.delete()
    except Exception:
        pass
    try:
        await bot.delete_message(chat_id=data["step_chat_id"], message_id=data["step_msg_id"])
    except Exception:
        pass

    task = await loop.run_in_executor(None, db_get_task, task_id)
    await _send_admin_task_card(msg.from_user.id, task)


async def _send_admin_task_card(admin_id: int, task: dict, delete_msg_id: int = None, delete_chat_id: int = None):
    """Отправляет карточку задания в админку после редактирования."""
    task_id = task["id"]

    if delete_msg_id and delete_chat_id:
        try:
            await bot.delete_message(chat_id=delete_chat_id, message_id=delete_msg_id)
        except Exception:
            pass

    text = (
        f'<tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> '
        f'<b>Инфа о заданке</b>\n\n'
        f'<blockquote>'
        f'<tg-emoji emoji-id="6037475557082403885">📁</tg-emoji> '
        f'<b>Задание:</b> {task["title"]}\n'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Награда:</b> {task["reward"]:.0f}₽\n'
        f'<tg-emoji emoji-id="6028435952299413210">ℹ️</tg-emoji> '
        f'<b>Тип:</b> {"Бесконечное" if task.get("task_type") == "infinite" else "Одноразовое"}'
        f'</blockquote>'
    )
    if task.get("media_type") and task.get("file_id"):
        await _send_media(admin_id, task["media_type"], task["file_id"], text, kb_admin_task_view(task_id))
    else:
        await bot.send_message(admin_id, text, reply_markup=kb_admin_task_view(task_id))


async def _edit_task_broadcasts(task_id: int):
    """Редактирует все разосланные сообщения о задании у пользователей."""
    loop      = asyncio.get_running_loop()
    task      = await loop.run_in_executor(None, db_get_task, task_id)
    if not task:
        return
    broadcasts = await loop.run_in_executor(None, db_get_task_broadcasts, task_id)

    task_type = task.get("task_type", "infinite")
    max_comp  = task.get("max_completions", 0)

    if task_type == "infinite":
        type_line = '<tg-emoji emoji-id="6048407885233263063">♾</tg-emoji> <b>Бесконечное</b>'
    elif task_type == "onetime":
        type_line = '<tg-emoji emoji-id="5769230088960741619">1️⃣</tg-emoji> <b>Одноразовое</b>'
    else:
        with sqlite3.connect(DB_PATH) as con:
            done_count = con.execute(
                "SELECT COUNT(*) FROM completions WHERE task_id=? AND status='approved'",
                (task_id,)
            ).fetchone()[0]
        type_line = (
            f'<tg-emoji emoji-id="5870921681735781843">📊</tg-emoji> '
            f'<b>Количественное: {done_count}/{max_comp}</b>'
        )

    new_text = (
        f'<tg-emoji emoji-id="5904219717073114606">📦</tg-emoji> '
        f'<b>{task["title"]}</b>\n\n'
        f'<blockquote>{task["description"]}</blockquote>\n\n'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Награда:</b> <code>{task["reward"]:.0f}₽</code>\n'
        + type_line
    )
    complete_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Отправить ответ",
            callback_data=f"complete_task_{task_id}",
            icon_custom_emoji_id="5963103826075456248",
        )
    ]])

    media_type = task.get("media_type")
    file_id    = task.get("file_id")

    for bc in broadcasts:
        try:
            if media_type and file_id:
                cls = _input_media_cls(media_type)
                if cls:
                    await bot.edit_message_media(
                        chat_id=bc["user_tg_id"],
                        message_id=bc["message_id"],
                        media=cls(media=file_id, caption=new_text),
                        reply_markup=complete_kb,
                    )
            else:
                await bot.edit_message_text(
                    new_text,
                    chat_id=bc["user_tg_id"],
                    message_id=bc["message_id"],
                    reply_markup=complete_kb,
                )
        except Exception:
            pass
        await asyncio.sleep(0.03)

# ── Создание задания ──────────────────────────────────────

@dp.callback_query(F.data == "admin_task_create")
async def cb_admin_task_create(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    await state.set_state(TaskCreate.title)
    text = (
        '<blockquote><tg-emoji emoji-id="5870676941614354370">🖋</tg-emoji> '
        '<b>Шаг 1 из 3 - Введи название задания:</b></blockquote>'
    )
    sent = await edit_with_media(cb.message, "tasks_admin", text, reply_markup=kb_cancel("admin_tasks"))
    msg_id  = sent.message_id if sent else cb.message.message_id
    chat_id = sent.chat.id    if sent else cb.message.chat.id
    await state.update_data(bot_msg_id=msg_id, bot_chat_id=chat_id)
    await cb.answer()


@dp.message(TaskCreate.title)
async def process_task_title(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    await state.update_data(title=msg.text.strip())
    await state.set_state(TaskCreate.description)

    data        = await state.get_data()
    bot_msg_id  = data.get("bot_msg_id")
    bot_chat_id = data.get("bot_chat_id")

    try:
        await msg.delete()
    except Exception:
        pass

    text = (
        '<blockquote><tg-emoji emoji-id="5870676941614354370">🖋</tg-emoji> '
        '<b>Шаг 2 из 3 - Введи описание задания:</b></blockquote>'
    )
    try:
        sent = await bot.edit_message_text(
            text, chat_id=bot_chat_id, message_id=bot_msg_id,
            reply_markup=kb_cancel("admin_tasks")
        )
    except Exception:
        sent = await msg.answer(text, reply_markup=kb_cancel("admin_tasks"))
    await state.update_data(bot_msg_id=sent.message_id, bot_chat_id=sent.chat.id)


@dp.message(TaskCreate.description)
async def process_task_description(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    await state.update_data(description=msg.text.strip())
    await state.set_state(TaskCreate.reward)

    data        = await state.get_data()
    bot_msg_id  = data.get("bot_msg_id")
    bot_chat_id = data.get("bot_chat_id")

    try:
        await msg.delete()
    except Exception:
        pass

    text = (
        '<blockquote><tg-emoji emoji-id="5870676941614354370">🖋</tg-emoji> '
        '<b>Шаг 3 из 3 - Введи сумму награды:</b></blockquote>'
    )
    try:
        sent = await bot.edit_message_text(
            text, chat_id=bot_chat_id, message_id=bot_msg_id,
            reply_markup=kb_cancel("admin_tasks")
        )
    except Exception:
        sent = await msg.answer(text, reply_markup=kb_cancel("admin_tasks"))
    await state.update_data(bot_msg_id=sent.message_id, bot_chat_id=sent.chat.id)


@dp.message(TaskCreate.reward)
async def process_task_reward(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    try:
        reward = float(msg.text.replace(",", ".").strip())
        if reward <= 0:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        await msg.answer('<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> Введи корректную сумму.')
        return

    await state.update_data(reward=reward)
    await state.set_state(TaskCreate.task_type)

    data        = await state.get_data()
    bot_msg_id  = data.get("bot_msg_id")
    bot_chat_id = data.get("bot_chat_id")

    try:
        await msg.delete()
    except Exception:
        pass

    text = (
        '<blockquote><tg-emoji emoji-id="6037475557082403885">📦</tg-emoji> '
        '<b>Выбери тип задания:</b></blockquote>'
    )
    try:
        sent = await bot.edit_message_text(
            text, chat_id=bot_chat_id, message_id=bot_msg_id,
            reply_markup=kb_task_type()
        )
    except Exception:
        sent = await msg.answer(text, reply_markup=kb_task_type())
    await state.update_data(bot_msg_id=sent.message_id, bot_chat_id=sent.chat.id)

@dp.callback_query(F.data == "task_type_infinite", TaskCreate.task_type)
async def cb_task_type_infinite(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    await state.update_data(task_type="infinite")
    await state.set_state(TaskCreate.media)
    sent = await cb.message.edit_text(
        '<tg-emoji emoji-id="6035128606563241721">🖼</tg-emoji> '
        '<b>Медиа "необязательно"</b>\n\n'
        '<blockquote><tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> '
        '<b>Отправь фото, видео или GIF для задания,\n'
        'или нажми «Пропустить»</b></blockquote>',
        reply_markup=kb_task_media_step(),
    )
    await state.update_data(bot_msg_id=sent.message_id, bot_chat_id=sent.chat.id)
    await cb.answer()


@dp.callback_query(F.data == "task_type_onetime", TaskCreate.task_type)
async def cb_task_type_onetime(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    await state.update_data(task_type="onetime")
    await state.set_state(TaskCreate.media)
    sent = await cb.message.edit_text(
        '<tg-emoji emoji-id="6035128606563241721">🖼</tg-emoji> '
        '<b>Медиа "необязательно"</b>\n\n'
        '<blockquote><tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> '
        '<b>Отправь фото, видео или GIF для задания,\n'
        'или нажми «Пропустить»</b></blockquote>',
        reply_markup=kb_task_media_step(),
    )
    await state.update_data(bot_msg_id=sent.message_id, bot_chat_id=sent.chat.id)
    await cb.answer()

@dp.callback_query(F.data == "task_type_quantitative", TaskCreate.task_type)
async def cb_task_type_quantitative(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    await state.update_data(task_type="quantitative")
    await state.set_state(TaskCreate.max_completions)
    sent = await cb.message.edit_text(
        '<blockquote><tg-emoji emoji-id="5870921681735781843">📊</tg-emoji> '
        '<b>Введи максимальное количество выполнений:</b></blockquote>',
        reply_markup=kb_cancel("admin_tasks"),
    )
    await state.update_data(bot_msg_id=sent.message_id, bot_chat_id=sent.chat.id)
    await cb.answer()


@dp.message(TaskCreate.max_completions)
async def process_task_max_completions(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    try:
        count = int(msg.text.strip())
        if count <= 0:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        await msg.answer('<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> Введи целое число больше 0.')
        return

    await state.update_data(max_completions=count)
    await state.set_state(TaskCreate.media)

    data        = await state.get_data()
    bot_msg_id  = data.get("bot_msg_id")
    bot_chat_id = data.get("bot_chat_id")

    try:
        await msg.delete()
    except Exception:
        pass

    sent = await bot.edit_message_text(
        '<tg-emoji emoji-id="6035128606563241721">🖼</tg-emoji> '
        '<b>Медиа "необязательно"</b>\n\n'
        '<blockquote><tg-emoji emoji-id="5893057118545646106">📰</tg-emoji> '
        '<b>Отправь фото, видео или GIF для задания,\n'
        'или нажми «Пропустить»</b></blockquote>',
        chat_id=bot_chat_id, message_id=bot_msg_id,
        reply_markup=kb_task_media_step(),
    )
    await state.update_data(bot_msg_id=sent.message_id, bot_chat_id=sent.chat.id)

@dp.callback_query(F.data == "task_skip_media")
async def cb_task_skip_media(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    await state.update_data(media_type=None, file_id=None)
    await _send_task_preview(cb.message, state, cb.from_user.id)
    await cb.answer()


@dp.message(TaskCreate.media, F.photo | F.video | F.animation)
async def process_task_media(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    if msg.photo:
        fid, mtype = msg.photo[-1].file_id, "photo"
    elif msg.video:
        fid, mtype = msg.video.file_id, "video"
    else:
        fid, mtype = msg.animation.file_id, "animation"
    await state.update_data(media_type=mtype, file_id=fid)

    data        = await state.get_data()
    bot_msg_id  = data.get("bot_msg_id")
    bot_chat_id = data.get("bot_chat_id")

    try:
        await msg.delete()
    except Exception:
        pass
    try:
        await bot.delete_message(chat_id=bot_chat_id, message_id=bot_msg_id)
    except Exception:
        pass

    await _send_task_preview(msg, state, msg.from_user.id)


@dp.message(TaskCreate.media)
async def process_task_media_wrong(msg: Message):
    if not is_admin(msg.from_user.id):
        return
    await msg.answer(
        '<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> '
        'Отправь фото, видео или GIF, или нажми «Пропустить».',
        reply_markup=kb_task_media_step(),
    )


async def _send_task_preview(prev_msg, state: FSMContext, user_id: int):
    """Показывает предпросмотр задания перед публикацией."""
    data        = await state.get_data()
    title       = data.get("title", "")
    description = data.get("description", "")
    reward      = data.get("reward", 0)
    media_type  = data.get("media_type")
    file_id     = data.get("file_id")

    task_type = data.get("task_type", "infinite")
    max_completions = data.get("max_completions", 0)

    if task_type == "infinite":
        type_line = '<tg-emoji emoji-id="6048407885233263063">♾</tg-emoji> <b>Бесконечное</b>'
    elif task_type == "onetime":
        type_line = '<tg-emoji emoji-id="5769230088960741619">1️⃣</tg-emoji> <b>Одноразовое</b>'
    else:
        type_line = (
            f'<tg-emoji emoji-id="5870921681735781843">📊</tg-emoji> '
            f'<b>Количественное: 0/{max_completions}</b>'
        )

    preview = (
            '<tg-emoji emoji-id="5870930636742595124">📊</tg-emoji> '
            '<b>Предпросмотр задания:</b>\n\n'
            f'<tg-emoji emoji-id="5904219717073114606">📦</tg-emoji> '
            f'<b>{title}</b>\n\n'
            f'<blockquote>{description}</blockquote>\n\n'
            f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
            f'<b>Награда:</b> <code>{reward:.0f}₽</code>\n'
            + type_line
    )
    kb = kb_task_confirm()

    try:
        await prev_msg.delete()
    except Exception:
        pass

    if media_type and file_id:
        await _send_media(user_id, media_type, file_id, preview, kb)
    else:
        await bot.send_message(user_id, preview, reply_markup=kb)


@dp.callback_query(F.data == "task_publish_confirm")
async def cb_task_publish_confirm(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return

    data = await state.get_data()
    title       = data.get("title", "")
    description = data.get("description", "")
    reward      = data.get("reward", 0)
    task_type   = data.get("task_type", "infinite")
    media_type  = data.get("media_type")
    file_id     = data.get("file_id")
    await state.clear()

    loop            = asyncio.get_running_loop()
    max_completions = data.get("max_completions", 0)
    task_id = await loop.run_in_executor(
        None, db_create_task, title, description, reward, media_type, file_id, task_type, max_completions
    )
    uids = await loop.run_in_executor(None, db_all_tg_ids)

    if task_type == "infinite":
        type_line = '<tg-emoji emoji-id="6048407885233263063">♾</tg-emoji> <b>Бесконечное</b>'
    elif task_type == "onetime":
        type_line = '<tg-emoji emoji-id="5769230088960741619">1️⃣</tg-emoji> <b>Одноразовое</b>'
    else:
        type_line = (
            f'<tg-emoji emoji-id="5870921681735781843">📊</tg-emoji> '
            f'<b>Количественное: 0/{max_completions}</b>'
        )

    task_msg = (
        f'<tg-emoji emoji-id="5904219717073114606">📦</tg-emoji> '
        f'<b>{title}</b>\n\n'
        f'<blockquote>{description}</blockquote>\n\n'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Награда:</b> <code>{reward:.0f}₽</code>\n'
        + type_line
    )
    complete_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Отправить ответ",
            callback_data=f"complete_task_{task_id}",
            icon_custom_emoji_id="5963103826075456248",
        )
    ]])

    await cb.answer("Публикуем...", show_alert=False)

    sent = 0
    for uid in uids:
        try:
            if media_type and file_id:
                sent_msg = await _send_media(uid, media_type, file_id, task_msg, complete_kb)
            else:
                sent_msg = await bot.send_message(uid, task_msg, reply_markup=complete_kb)
            if sent_msg:
                await loop.run_in_executor(
                    None, db_save_task_broadcast, task_id, uid, sent_msg.message_id
                )
            sent += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)

    try:
        await cb.message.delete()
    except Exception:
        pass

    await bot.send_message(
        cb.from_user.id,
        f'<blockquote><tg-emoji emoji-id="5870772616305839506">👥</tg-emoji> '
        f'<b>Новое задание было отправлено: {sent} пользователям</b></blockquote>',
        reply_markup=kb_admin_panel(),
    )

# ══════════════════════════════════════════════════════════
#  АДМИН: УПРАВЛЕНИЕ МЕДИА
# ══════════════════════════════════════════════════════════

@dp.callback_query(F.data == "admin_media")
async def cb_admin_media(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    await state.clear()

    text = (
        '<blockquote><tg-emoji emoji-id="6035128606563241721">🖼</tg-emoji> '
        '<b>Настройка медиа</b></blockquote>'
    )
    kb = await kb_media_list()

    if _has_media(cb.message):
        try:
            await cb.message.delete()
        except Exception:
            pass
        await bot.send_message(cb.from_user.id, text, reply_markup=kb)
    else:
        try:
            await cb.message.edit_text(text, reply_markup=kb)
        except Exception:
            await bot.send_message(cb.from_user.id, text, reply_markup=kb)

    await cb.answer()


@dp.callback_query(F.data.startswith("setmedia_"))
async def cb_setmedia(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return

    media_key = cb.data[len("setmedia_"):] if cb.data.startswith("setmedia_") else cb.data
    await state.update_data(media_key=media_key)
    await state.set_state(AdminMediaForm.set_media_file)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="Удалить медиа",
            callback_data=f"delmedia_{media_key}",
            icon_custom_emoji_id="5870875489362513438",
        )],
        [InlineKeyboardButton(text="◁ Назад", callback_data="admin_media")],
    ])
    prompt = (
        '<blockquote><tg-emoji emoji-id="6035128606563241721">🖼</tg-emoji> '
        '<b>Отправь фото, видео или GIF для этого раздела:</b></blockquote>'
    )

    media = await get_media(media_key)
    if media:
        try:
            await cb.message.delete()
        except Exception:
            pass
        sent = await _send_media(cb.from_user.id, media["media_type"], media["file_id"], prompt, kb)
    else:
        try:
            sent = await cb.message.edit_text(prompt, reply_markup=kb)
        except Exception:
            sent = await bot.send_message(cb.from_user.id, prompt, reply_markup=kb)

    if sent:
        await state.update_data(prompt_msg_id=sent.message_id, prompt_chat_id=sent.chat.id)

    await cb.answer()


@dp.message(AdminMediaForm.set_media_file, F.photo | F.video | F.animation)
async def process_admin_media_file(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return

    data      = await state.get_data()
    media_key = data.get("media_key")

    if msg.photo:
        fid, mtype = msg.photo[-1].file_id, "photo"
    elif msg.video:
        fid, mtype = msg.video.file_id, "video"
    else:
        fid, mtype = msg.animation.file_id, "animation"

    data = await state.get_data()
    prompt_msg_id = data.get("prompt_msg_id")
    prompt_chat_id = data.get("prompt_chat_id")

    await set_media(media_key, mtype, fid)
    await state.clear()

    try:
        await msg.delete()
    except Exception:
        pass

    if prompt_msg_id and prompt_chat_id:
        try:
            await bot.delete_message(chat_id=prompt_chat_id, message_id=prompt_msg_id)
        except Exception:
            pass

    text = (
        '<blockquote><tg-emoji emoji-id="6035128606563241721">🖼</tg-emoji> '
        '<b>Настройка медиа</b></blockquote>'
    )
    kb = await kb_media_list()
    await bot.send_message(msg.from_user.id, text, reply_markup=kb)


@dp.callback_query(F.data.startswith("delmedia_"))
async def cb_delmedia(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return

    media_key = cb.data[len("delmedia_"):] if cb.data.startswith("delmedia_") else cb.data
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, _db_del_media, media_key)
    await state.clear()

    try:
        await cb.message.delete()
    except Exception:
        pass

    text = (
        '<blockquote><tg-emoji emoji-id="6035128606563241721">🖼</tg-emoji> '
        '<b>Настройка медиа</b></blockquote>'
    )
    kb = await kb_media_list()
    await bot.send_message(cb.from_user.id, text, reply_markup=kb)
    await cb.answer(
        '<tg-emoji emoji-id="5870633910337015697">✅</tg-emoji> Медиа удалено'
    )

# ══════════════════════════════════════════════════════════
#  ЗАПУСК
# ══════════════════════════════════════════════════════════

@dp.callback_query(F.data.startswith("card_approve_"))
async def cb_card_approve(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return

    withdrawal_id = int(cb.data[len("card_approve_"):] if cb.data.startswith("card_approve_") else cb.data)
    loop   = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, db_approve_card_withdrawal, withdrawal_id)

    if not result:
        await cb.answer("Уже обработано или не найдено", show_alert=True)
        return

    user_rec = result["user"]
    amount   = result["amount"]

    # Уведомляем пользователя
    approve_text = (
        f'<blockquote><tg-emoji emoji-id="5870633910337015697">✅</tg-emoji> '
        f'<b>Выплата на {amount:.0f}₽ подтверждена)</b></blockquote>'
    )
    approve_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="В меню",
            callback_data="main_menu",
            icon_custom_emoji_id="5873147866364514353",
        )
    ]])
    # Берём ID сообщения "Ожидайте подтверждения"
    with sqlite3.connect(DB_PATH) as con:
        row = con.execute(
            "SELECT user_confirm_msg_id FROM withdrawals WHERE id=?", (withdrawal_id,)
        ).fetchone()
        confirm_msg_id = row[0] if row else None
    try:
        if confirm_msg_id:
            await edit_by_id_with_media(user_rec["tg_id"], confirm_msg_id, "withdrawal_card_approved", approve_text,
                                        approve_kb)
        else:
            await send_with_media(user_rec["tg_id"], "withdrawal_card_approved", approve_text, reply_markup=approve_kb)
    except Exception as e:
        log.warning(f"Не удалось уведомить пользователя: {e}")

    # Обновляем сообщение в канале
    try:
        await cb.message.edit_reply_markup(
            reply_markup=kb_invoice_done("Выплачено", "5870633910337015697"),
        )
    except Exception:
        pass

    await cb.answer()


@dp.callback_query(F.data.startswith("card_reject_"))
async def cb_card_reject(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return

    withdrawal_id = int(cb.data[len("card_reject_"):] if cb.data.startswith("card_reject_") else cb.data)
    loop = asyncio.get_running_loop()

    with sqlite3.connect(DB_PATH) as con:
        row = con.execute("SELECT * FROM withdrawals WHERE id=?", (withdrawal_id,)).fetchone()
        if not row:
            await cb.answer("Не найдено", show_alert=True)
            return
        w = _row_to_dict(con, "withdrawals", row)
        if w.get("status") != "pending":
            await cb.answer("Уже обработано", show_alert=True)
            return
        con.execute("UPDATE withdrawals SET status='rejected' WHERE id=?", (withdrawal_id,))
        con.commit()
        user_row = con.execute("SELECT * FROM users WHERE id=?", (w["user_id"],)).fetchone()
        user_rec = _row_to_dict(con, "users", user_row) if user_row else None

    if user_rec:
        reject_text = (
            f'<blockquote><tg-emoji emoji-id="5774077015388852135">❌</tg-emoji> '
            f'<b>Заявка на вывод {w["amount"]:.0f}₽ отклонена</b></blockquote>'
        )
        reject_kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="В меню",
                callback_data="main_menu",
                icon_custom_emoji_id="5873147866364514353",
            )
        ]])
        # Берём ID сообщения "Ожидайте подтверждения"
        with sqlite3.connect(DB_PATH) as con:
            row = con.execute(
                "SELECT user_confirm_msg_id FROM withdrawals WHERE id=?", (withdrawal_id,)
            ).fetchone()
            confirm_msg_id = row[0] if row else None
        try:
            if confirm_msg_id:
                await edit_by_id_with_media(user_rec["tg_id"], confirm_msg_id, "withdrawal_card_rejected", reject_text,
                                            reject_kb)
            else:
                await send_with_media(user_rec["tg_id"], "withdrawal_card_rejected", reject_text,
                                      reply_markup=reject_kb)
        except Exception as e:
            log.warning(f"Не удалось уведомить пользователя: {e}")

    try:
        await cb.message.edit_reply_markup(
            reply_markup=kb_invoice_done("Отклонено", "5870657884844462243"),
        )
    except Exception:
        pass

    await cb.answer()

# ══════════════════════════════════════════════════════════
#  АДМИН: ЮЗЕРЫ
# ══════════════════════════════════════════════════════════

def kb_admin_users(users: list, page: int, total: int) -> InlineKeyboardMarkup:
    PER_PAGE = 10
    rows = []
    for u in users:
        name  = u.get("full_name") or u.get("username") or str(u["tg_id"])
        total_earned = u.get("total_earned", 0)
        rows.append([InlineKeyboardButton(
            text=f"{name} - {total_earned:.0f}₽",
            callback_data=f"admin_user_{u['tg_id']}",
            icon_custom_emoji_id="5870994129244131212",
        )])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◁", callback_data=f"admin_users_{page - 1}"))
    if (page + 1) * PER_PAGE < total:
        nav.append(InlineKeyboardButton(text="▷", callback_data=f"admin_users_{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="◁ Назад", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_admin_user_detail(tg_id: int, is_banned: bool = False) -> InlineKeyboardMarkup:
    if is_banned:
        ban_btn = InlineKeyboardButton(
            text="Разбанить",
            callback_data=f"admin_unban_{tg_id}",
            icon_custom_emoji_id="6037496202990194718",
        )
    else:
        ban_btn = InlineKeyboardButton(
            text="Забанить",
            callback_data=f"admin_ban_{tg_id}",
            icon_custom_emoji_id="6037249452824072506",
        )
    return InlineKeyboardMarkup(inline_keyboard=[
        [ban_btn],
        [InlineKeyboardButton(
            text="◁ Назад к списку",
            callback_data="admin_users_0",
        )],
    ])


@dp.callback_query(F.data.startswith("admin_users_"))
async def cb_admin_users(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    page = int(cb.data.split("_")[-1])
    loop  = asyncio.get_running_loop()
    users, total = await loop.run_in_executor(None, db_get_all_users_paginated, page)

    text = (
        f'<blockquote>'
        f'<tg-emoji emoji-id="5870772616305839506">👥</tg-emoji> '
        f'<b>Пользователи: {total}</b>'
        f'</blockquote>'
    )
    try:
        await cb.message.edit_text(text, reply_markup=kb_admin_users(users, page, total))
    except Exception:
        await bot.send_message(cb.from_user.id, text, reply_markup=kb_admin_users(users, page, total))
    await cb.answer()


@dp.callback_query(F.data.startswith("admin_user_"))
async def cb_admin_user_detail(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    tg_id    = int(cb.data[len("admin_user_"):] if cb.data.startswith("admin_user_") else cb.data)
    loop     = asyncio.get_running_loop()
    user     = await loop.run_in_executor(None, db_get_user, tg_id)
    if not user:
        await cb.answer("Пользователь не найден", show_alert=True)
        return

    uname    = f"@{user['username']}" if user.get("username") else "-"
    name     = user.get("full_name") or "-"
    bal      = user.get("balance", 0)
    total    = user.get("total_earned", 0)

    # Считаем выполненные задания
    with sqlite3.connect(DB_PATH) as con:
        tasks_done = con.execute(
            "SELECT COUNT(*) FROM completions WHERE user_id=? AND status='approved'",
            (user["id"],)
        ).fetchone()[0]

    text = (
        '<tg-emoji emoji-id="5870994129244131212">👤</tg-emoji> '
        '<b>Информация о пользователе</b>\n\n'
        '<blockquote>'
        f'<tg-emoji emoji-id="6037397706505195857">👁</tg-emoji> <b>ID:</b> <code>{tg_id}</code>\n'
        f'<tg-emoji emoji-id="6032949275732742941">👤</tg-emoji> <b>Username:</b> {uname}\n'
        f'<tg-emoji emoji-id="5870994129244131212">👤</tg-emoji> <b>Имя:</b> {name}\n'
        f'<tg-emoji emoji-id="5769126056262898415">👛</tg-emoji> <b>Баланс:</b> <code>{bal:.2f}₽</code>\n'
        f'<tg-emoji emoji-id="5870921681735781843">📊</tg-emoji> <b>Доход:</b> <code>{total:.2f}₽</code>\n'
        f'<tg-emoji emoji-id="5870633910337015697">✅</tg-emoji> <b>Выполнено заданий:</b> <code>{tasks_done}</code>'
        '</blockquote>'
    )
    banned_flag = bool(user.get("banned", 0))
    try:
        await cb.message.edit_text(text, reply_markup=kb_admin_user_detail(tg_id, banned_flag))
    except Exception:
        await bot.send_message(cb.from_user.id, text, reply_markup=kb_admin_user_detail(tg_id, banned_flag))
    await cb.answer()

@dp.callback_query(F.data.startswith("admin_ban_"))
async def cb_admin_ban(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    tg_id = int(cb.data[len("admin_ban_"):] if cb.data.startswith("admin_ban_") else cb.data)
    loop  = asyncio.get_running_loop()
    await loop.run_in_executor(None, db_ban_user, tg_id)
    user = await loop.run_in_executor(None, db_get_user, tg_id)

    uname = f"@{user['username']}" if user and user.get("username") else "-"
    name  = user.get("full_name") or "-" if user else "-"
    bal   = user.get("balance", 0) if user else 0
    total = user.get("total_earned", 0) if user else 0
    with sqlite3.connect(DB_PATH) as con:
        tasks_done = con.execute(
            "SELECT COUNT(*) FROM completions WHERE user_id=? AND status='approved'",
            (user["id"],)
        ).fetchone()[0] if user else 0

    text = (
        '<tg-emoji emoji-id="5870994129244131212">👤</tg-emoji> '
        '<b>Информация о пользователе</b>\n\n'
        '<blockquote>'
        f'<tg-emoji emoji-id="6037397706505195857">👁</tg-emoji> <b>ID:</b> <code>{tg_id}</code>\n'
        f'<tg-emoji emoji-id="6032949275732742941">👤</tg-emoji> <b>Username:</b> {uname}\n'
        f'<tg-emoji emoji-id="5870994129244131212">👤</tg-emoji> <b>Имя:</b> {name}\n'
        f'<tg-emoji emoji-id="5769126056262898415">👛</tg-emoji> <b>Баланс:</b> <code>{bal:.2f}₽</code>\n'
        f'<tg-emoji emoji-id="5870921681735781843">📊</tg-emoji> <b>Доход:</b> <code>{total:.2f}₽</code>\n'
        f'<tg-emoji emoji-id="5870633910337015697">✅</tg-emoji> <b>Выполнено заданий:</b> <code>{tasks_done}</code>\n'
        '</blockquote>'
    )
    try:
        await cb.message.edit_text(text, reply_markup=kb_admin_user_detail(tg_id, is_banned=True))
    except Exception:
        await bot.send_message(cb.from_user.id, text, reply_markup=kb_admin_user_detail(tg_id, is_banned=True))


@dp.callback_query(F.data.startswith("admin_unban_"))
async def cb_admin_unban(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    tg_id = int(cb.data[len("admin_unban_"):] if cb.data.startswith("admin_unban_") else cb.data)
    loop  = asyncio.get_running_loop()
    await loop.run_in_executor(None, db_unban_user, tg_id)
    user = await loop.run_in_executor(None, db_get_user, tg_id)

    uname = f"@{user['username']}" if user and user.get("username") else "-"
    name  = user.get("full_name") or "-" if user else "-"
    bal   = user.get("balance", 0) if user else 0
    total = user.get("total_earned", 0) if user else 0
    with sqlite3.connect(DB_PATH) as con:
        tasks_done = con.execute(
            "SELECT COUNT(*) FROM completions WHERE user_id=? AND status='approved'",
            (user["id"],)
        ).fetchone()[0] if user else 0

    text = (
        '<tg-emoji emoji-id="5870994129244131212">👤</tg-emoji> '
        '<b>Информация о пользователе</b>\n\n'
        '<blockquote>'
        f'<tg-emoji emoji-id="6037397706505195857">👁</tg-emoji> <b>ID:</b> <code>{tg_id}</code>\n'
        f'<tg-emoji emoji-id="6032949275732742941">👤</tg-emoji> <b>Username:</b> {uname}\n'
        f'<tg-emoji emoji-id="5870994129244131212">👤</tg-emoji> <b>Имя:</b> {name}\n'
        f'<tg-emoji emoji-id="5769126056262898415">👛</tg-emoji> <b>Баланс:</b> <code>{bal:.2f}₽</code>\n'
        f'<tg-emoji emoji-id="5870921681735781843">📊</tg-emoji> <b>Доход:</b> <code>{total:.2f}₽</code>\n'
        f'<tg-emoji emoji-id="5870633910337015697">✅</tg-emoji> <b>Выполнено заданий:</b> <code>{tasks_done}</code>'
        '</blockquote>'
    )
    try:
        await cb.message.edit_text(text, reply_markup=kb_admin_user_detail(tg_id, is_banned=False))
    except Exception:
        await bot.send_message(cb.from_user.id, text, reply_markup=kb_admin_user_detail(tg_id, is_banned=False))

# ══════════════════════════════════════════════════════════
#  АДМИН: РАССЫЛКА
# ══════════════════════════════════════════════════════════

def _bc_build_markup(btn_text: str | None, btn_url: str | None, btn_emoji_id: str | None = None) -> InlineKeyboardMarkup | None:
    if btn_text and btn_url:
        btn = InlineKeyboardButton(text=btn_text, url=btn_url)
        if btn_emoji_id:
            btn.icon_custom_emoji_id = btn_emoji_id
        return InlineKeyboardMarkup(inline_keyboard=[[btn]])
    return None


@dp.callback_query(F.data == "admin_broadcast")
async def cb_admin_broadcast(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    await state.set_state(BroadcastForm.waiting_for_text)
    msg = await cb.message.edit_text(
        '<blockquote>'
        '<tg-emoji emoji-id="6039422865189638057">📣</tg-emoji> '
        '<b>Шаг 1 из 3 - Отправь текст сообщения для рассылки:</b>'
        '</blockquote>',
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="◁ Отмена", callback_data="admin_panel")]
        ]),
    )
    await state.update_data(step_msg_id=msg.message_id, step_chat_id=msg.chat.id)
    await cb.answer()


@dp.message(BroadcastForm.waiting_for_text)
async def bc_receive_text(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    data = await state.get_data()
    try:
        await msg.delete()
    except Exception:
        pass

    await state.update_data(
        bc_text=msg.text or msg.caption,
        bc_entities=msg.entities or msg.caption_entities,
    )
    await state.set_state(BroadcastForm.waiting_for_media)

    try:
        await bot.edit_message_text(
            '<blockquote>'
            '<tg-emoji emoji-id="6039422865189638057">📣</tg-emoji> '
            '<b>Шаг 2 из 3 - Отправь фото, видео или GIF (необязательно):</b>'
            '</blockquote>',
            chat_id=data.get("step_chat_id", msg.chat.id),
            message_id=data.get("step_msg_id"),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="Пропустить",
                    callback_data="bc_skip_media",
                    icon_custom_emoji_id="6037622221625626773",
                )],
                [InlineKeyboardButton(text="◁ Отмена", callback_data="admin_panel")],
            ]),
        )
    except Exception:
        step_msg = await bot.send_message(
            msg.chat.id,
            '<blockquote>'
            '<tg-emoji emoji-id="6039422865189638057">📣</tg-emoji> '
            '<b>Шаг 2 из 3 - Отправь фото, видео или GIF (необязательно):</b>'
            '</blockquote>',
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="Пропустить",
                    callback_data="bc_skip_media",
                    icon_custom_emoji_id="6037622221625626773",
                )],
                [InlineKeyboardButton(text="◁ Отмена", callback_data="admin_panel")],
            ]),
        )
        await state.update_data(step_msg_id=step_msg.message_id, step_chat_id=step_msg.chat.id)


@dp.message(BroadcastForm.waiting_for_media, F.photo | F.video | F.animation)
async def bc_receive_media(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    try:
        await msg.delete()
    except Exception:
        pass

    if msg.photo:
        await state.update_data(bc_photo=msg.photo[-1].file_id, bc_video=None, bc_animation=None)
    elif msg.video:
        await state.update_data(bc_photo=None, bc_video=msg.video.file_id, bc_animation=None)
    elif msg.animation:
        await state.update_data(bc_photo=None, bc_video=None, bc_animation=msg.animation.file_id)

    await _bc_ask_button(msg.chat.id, state)


@dp.callback_query(F.data == "bc_skip_media", BroadcastForm.waiting_for_media)
async def bc_skip_media(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    await state.update_data(bc_photo=None, bc_video=None, bc_animation=None)
    await _bc_ask_button(cb.message.chat.id, state)
    await cb.answer()


async def _bc_ask_button(chat_id: int, state: FSMContext):
    await state.set_state(BroadcastForm.waiting_for_btn_text)
    data = await state.get_data()
    text = (
        '<blockquote>'
        '<tg-emoji emoji-id="6039422865189638057">📣</tg-emoji> '
        '<b>Шаг 3 из 3 - Добавить кнопку со ссылкой?</b>'
        '</blockquote>'
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="Добавить кнопку",
            callback_data="bc_add_button",
            icon_custom_emoji_id="5769289093221454192",
        )],
        [InlineKeyboardButton(
            text="Без кнопки",
            callback_data="bc_skip_button",
            icon_custom_emoji_id="6037622221625626773",
        )],
        [InlineKeyboardButton(text="◁ Отмена", callback_data="admin_panel")],
    ])
    try:
        await bot.edit_message_text(
            text,
            chat_id=data.get("step_chat_id", chat_id),
            message_id=data.get("step_msg_id"),
            reply_markup=kb,
        )
    except Exception:
        step_msg = await bot.send_message(chat_id, text, reply_markup=kb)
        await state.update_data(step_msg_id=step_msg.message_id, step_chat_id=step_msg.chat.id)


@dp.callback_query(F.data == "bc_add_button", BroadcastForm.waiting_for_btn_text)
async def bc_add_button(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    text = (
        '<blockquote>'
        '<tg-emoji emoji-id="6039422865189638057">📣</tg-emoji> '
        '<b>Введи текст кнопки:</b>'
        '</blockquote>'
    )
    try:
        await cb.message.edit_text(
            text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◁ Отмена", callback_data="admin_panel")]
            ]),
        )
        await state.update_data(step_msg_id=cb.message.message_id, step_chat_id=cb.message.chat.id)
    except Exception:
        pass
    await cb.answer()


@dp.message(BroadcastForm.waiting_for_btn_text)
async def bc_receive_btn_text(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    data = await state.get_data()
    try:
        await msg.delete()
    except Exception:
        pass

    btn_text     = msg.text or ""
    btn_emoji_id = None

    if msg.entities:
        for entity in msg.entities:
            if entity.type == "custom_emoji":
                btn_emoji_id = entity.custom_emoji_id
                btn_text = (btn_text[:entity.offset] + btn_text[entity.offset + entity.length:]).strip()
                break

    await state.update_data(bc_btn_text=btn_text, bc_btn_emoji_id=btn_emoji_id)
    await state.set_state(BroadcastForm.waiting_for_btn_url)

    text = (
        '<blockquote>'
        '<tg-emoji emoji-id="6039422865189638057">📣</tg-emoji> '
        '<b>Теперь введи ссылку для кнопки (https://...):</b>'
        '</blockquote>'
    )
    try:
        await bot.edit_message_text(
            text,
            chat_id=data.get("step_chat_id", msg.chat.id),
            message_id=data.get("step_msg_id"),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◁ Отмена", callback_data="admin_panel")]
            ]),
        )
    except Exception:
        step_msg = await bot.send_message(
            msg.chat.id, text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◁ Отмена", callback_data="admin_panel")]
            ]),
        )
        await state.update_data(step_msg_id=step_msg.message_id, step_chat_id=step_msg.chat.id)


@dp.message(BroadcastForm.waiting_for_btn_url)
async def bc_receive_btn_url(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    data = await state.get_data()
    try:
        await msg.delete()
    except Exception:
        pass
    # Удаляем step сообщение перед показом превью
    try:
        await bot.delete_message(
            chat_id=data.get("step_chat_id", msg.chat.id),
            message_id=data.get("step_msg_id"),
        )
    except Exception:
        pass
    await state.update_data(bc_btn_url=msg.text or "")
    await _bc_show_preview(msg.chat.id, state)


@dp.callback_query(F.data == "bc_skip_button", BroadcastForm.waiting_for_btn_text)
async def bc_skip_button(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    data = await state.get_data()
    # Удаляем step сообщение перед показом превью
    try:
        await bot.delete_message(
            chat_id=data.get("step_chat_id", cb.message.chat.id),
            message_id=data.get("step_msg_id"),
        )
    except Exception:
        pass
    await state.update_data(bc_btn_text=None, bc_btn_url=None)
    await _bc_show_preview(cb.message.chat.id, state)
    await cb.answer()


async def _bc_show_preview(chat_id: int, state: FSMContext):
    data         = await state.get_data()
    bc_text      = data.get("bc_text")
    bc_entities  = data.get("bc_entities")
    bc_photo     = data.get("bc_photo")
    bc_video     = data.get("bc_video")
    bc_animation = data.get("bc_animation")
    btn_text     = data.get("bc_btn_text")
    btn_url      = data.get("bc_btn_url")
    btn_emoji_id = data.get("bc_btn_emoji_id")
    reply_markup = _bc_build_markup(btn_text, btn_url, btn_emoji_id)

    label_msg = await bot.send_message(
        chat_id,
        '<blockquote>'
        '<tg-emoji emoji-id="6037397706505195857">👁</tg-emoji> '
        '<b>Предпросмотр рассылки:</b>'
        '</blockquote>',
    )

    if bc_photo:
        preview = await bot.send_photo(chat_id, bc_photo, caption=bc_text,
                                       caption_entities=bc_entities, reply_markup=reply_markup, parse_mode=None)
    elif bc_video:
        preview = await bot.send_video(chat_id, bc_video, caption=bc_text,
                                       caption_entities=bc_entities, reply_markup=reply_markup, parse_mode=None)
    elif bc_animation:
        preview = await bot.send_animation(chat_id, bc_animation, caption=bc_text,
                                           caption_entities=bc_entities, reply_markup=reply_markup, parse_mode=None)
    else:
        preview = await bot.send_message(chat_id, bc_text,
                                         entities=bc_entities, reply_markup=reply_markup, parse_mode=None)

    confirm_msg = await bot.send_message(
        chat_id,
        '<blockquote>'
        '<tg-emoji emoji-id="6039422865189638057">📣</tg-emoji> '
        '<b>Отправить рассылку всем пользователям?</b>'
        '</blockquote>',
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="Отправить",
                callback_data="bc_confirm",
                icon_custom_emoji_id="5963103826075456248",
            ),
            InlineKeyboardButton(
                text="Отмена",
                callback_data="bc_cancel_preview",
                icon_custom_emoji_id="5870657884844462243",
            ),
        ]]),
    )
    await state.update_data(
        label_msg_id=label_msg.message_id,
        preview_msg_id=preview.message_id,
        confirm_msg_id=confirm_msg.message_id,
    )


@dp.callback_query(F.data == "bc_confirm")
async def bc_confirm(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    data = await state.get_data()

    for mid in [data.get("confirm_msg_id"), data.get("preview_msg_id"), data.get("label_msg_id")]:
        if mid:
            try:
                await bot.delete_message(cb.message.chat.id, mid)
            except Exception:
                pass

    bc_text      = data.get("bc_text")
    bc_entities  = data.get("bc_entities")
    bc_photo     = data.get("bc_photo")
    bc_video     = data.get("bc_video")
    bc_animation = data.get("bc_animation")
    btn_text     = data.get("bc_btn_text")
    btn_url      = data.get("bc_btn_url")
    btn_emoji_id = data.get("bc_btn_emoji_id")
    reply_markup = _bc_build_markup(btn_text, btn_url, btn_emoji_id)
    await state.clear()

    loop    = asyncio.get_running_loop()
    uids    = await loop.run_in_executor(None, db_all_tg_ids)
    success = failed = 0

    status_msg = await bot.send_message(
        cb.message.chat.id,
        '<blockquote>'
        '<tg-emoji emoji-id="6039422865189638057">📣</tg-emoji> '
        '<b>Рассылка началась…</b>'
        '</blockquote>',
    )

    for uid in uids:
        try:
            if bc_photo:
                await bot.send_photo(uid, bc_photo, caption=bc_text,
                                     caption_entities=bc_entities, reply_markup=reply_markup, parse_mode=None)
            elif bc_video:
                await bot.send_video(uid, bc_video, caption=bc_text,
                                     caption_entities=bc_entities, reply_markup=reply_markup, parse_mode=None)
            elif bc_animation:
                await bot.send_animation(uid, bc_animation, caption=bc_text,
                                         caption_entities=bc_entities, reply_markup=reply_markup, parse_mode=None)
            else:
                await bot.send_message(uid, bc_text,
                                       entities=bc_entities, reply_markup=reply_markup, parse_mode=None)
            success += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)

    await status_msg.edit_text(
        f'<tg-emoji emoji-id="6041731551845159060">🎉</tg-emoji> '
        f'<b>Рассылка завершена</b>\n\n'
        f'<blockquote>'
        f'<tg-emoji emoji-id="5870633910337015697">✅</tg-emoji> <b>Успешно:</b> <code>{success}</code>\n'
        f'<tg-emoji emoji-id="5870657884844462243">❌</tg-emoji> <b>Ошибок:</b> <code>{failed}</code>'
        f'</blockquote>',
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="◁ Назад", callback_data="admin_panel")]
        ]),
    )
    await cb.answer()


@dp.callback_query(F.data == "bc_cancel_preview")
async def bc_cancel_preview(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    data = await state.get_data()
    for mid in [data.get("confirm_msg_id"), data.get("preview_msg_id"), data.get("label_msg_id")]:
        if mid:
            try:
                await bot.delete_message(cb.message.chat.id, mid)
            except Exception:
                pass
    await state.clear()

    loop  = asyncio.get_running_loop()
    stats = await loop.run_in_executor(None, db_get_stats)
    ref_percent = db_get_setting("ref_percent", "10")
    text = (
        '<tg-emoji emoji-id="5870930636742595124">📊</tg-emoji> '
        '<b>Статистика</b>\n\n'
        '<blockquote>'
        f'<tg-emoji emoji-id="5870772616305839506">👥</tg-emoji> '
        f'<b>Пользователей:</b> {stats["users"]}\n'
        f'<tg-emoji emoji-id="5904462880941545555">🪙</tg-emoji> '
        f'<b>Выплат:</b> {stats["payouts"]}\n'
        f'<tg-emoji emoji-id="5879814368572478751">🏧</tg-emoji> '
        f'<b>Сумма выплат:</b> {stats["payouts_sum"]:.0f}₽\n'
        f'<tg-emoji emoji-id="5902206159095339799">💸</tg-emoji> '
        f'<b>Реф процент:</b> {ref_percent}%'
        '</blockquote>'
    )
    await bot.send_message(cb.from_user.id, text, reply_markup=kb_admin_panel())
    await cb.answer()

async def set_commands() -> None:
    from aiogram.types import BotCommandScopeDefault, BotCommandScopeChat
    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="help",  description="Помощь"),
    ], scope=BotCommandScopeDefault())
    for admin_id in ADMIN_IDS:
        try:
            await bot.set_my_commands([
                BotCommand(command="start", description="Главное меню"),
                BotCommand(command="help",  description="Помощь"),
                BotCommand(command="admin", description="Админка"),
            ], scope=BotCommandScopeChat(chat_id=admin_id))
        except Exception:
            pass


async def main() -> None:
    banner = """
\033[35m
 ████████╗ █████╗ ███████╗██╗  ██╗ █████╗ 
 ╚══██╔══╝██╔══██╗██╔════╝██║ ██╔╝██╔══██╗
    ██║   ███████║███████╗█████╔╝ ███████║
    ██║   ██╔══██║╚════██║██╔═██╗ ██╔══██║
    ██║   ██║  ██║███████║██║  ██╗██║  ██║
    ╚═╝   ╚═╝  ╚═╝╚══════╝╚═╝  ╚═╝╚═╝  ╚═╝
\033[0m
    \033[36mСоздатель:\033[0m t.me/wivvi
    \033[36mТелеграм: \033[0m t.me/StriverDev

    \033[32mСтатус: Газ\033[0m
    """
    print(banner)

    init_db()
    migrate_db()
    db_init_ref_payouts()
    await set_commands()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())