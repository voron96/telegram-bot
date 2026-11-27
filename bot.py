from telegram import (
    Update,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo
)
from telegram.ext import (
    ApplicationBuilder,
    ContextTypes,
    MessageHandler,
    CommandHandler,
    CallbackQueryHandler,
    filters,
)
import aiohttp
import inspect
import os
import html
import regex as re
import asyncio
import sqlite3
import json
import secrets
import hmac
import hashlib
from urllib.parse import parse_qsl
from aiohttp import web
from datetime import datetime, timedelta


# ================= НАЛАШТУВАННЯ =================

TOKEN = os.getenv("BOT_TOKEN")

if not TOKEN:
    raise RuntimeError("BOT_TOKEN не знайдено в Railway Variables")

CHAT_ID = -1002190311306  # ID твоєї групи

CHANNEL_ID = -1002375622983  # ID офіційного каналу
CHANNEL_LINK = "https://t.me/robota_kiev_workk"

MIN_TEXT_LEN = 50
MAX_EMOJI = 8
MUTE_HOURS = 6
KIEV_OFFSET = timedelta(hours=3)

warn_short_text = set()
daily_message_id = None


# ================= СПІЛЬНА КАРТА =================

MAP_DB = "/data/markers.db"
MAP_PORT = int(os.getenv("PORT", "8080"))
MAP_WEBAPP_URL = "https://voron96.github.io/telegram-bot/"
MAP_START_PHOTO_URL = "https://voron96.github.io/telegram-bot/map-start.png"


def init_map_db():
    os.makedirs("/data", exist_ok=True)

    with sqlite3.connect(MAP_DB) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS vacancy_markers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                label TEXT,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                button_message_id INTEGER,
                is_closed INTEGER NOT NULL DEFAULT 0
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS pending_map_requests (
                request_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                button_message_id INTEGER
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS chat_permissions (
                chat_id INTEGER PRIMARY KEY,
                permissions_json TEXT NOT NULL
            )
        """)

        marker_columns = [
            row[1]
            for row in db.execute(
                "PRAGMA table_info(vacancy_markers)"
            ).fetchall()
        ]

        if "button_message_id" not in marker_columns:
            db.execute("""
                ALTER TABLE vacancy_markers
                ADD COLUMN button_message_id INTEGER
            """)

        if "is_closed" not in marker_columns:
            db.execute("""
                ALTER TABLE vacancy_markers
                ADD COLUMN is_closed INTEGER NOT NULL DEFAULT 0
            """)

        pending_columns = [
            row[1]
            for row in db.execute(
                "PRAGMA table_info(pending_map_requests)"
            ).fetchall()
        ]

        if "button_message_id" not in pending_columns:
            db.execute("""
                ALTER TABLE pending_map_requests
                ADD COLUMN button_message_id INTEGER
            """)

    print("MAP DATABASE READY ✅")
    
# ================= ВИДАЛЕННЯ ПРОСТРОЧЕНОЇ КНОПКИ =================

async def expire_map_request(context, request_id, chat_id, button_message_id):
    await asyncio.sleep(300)

    with sqlite3.connect(MAP_DB) as db:
        row = db.execute("""
            SELECT request_id
            FROM pending_map_requests
            WHERE request_id = ?
        """, (request_id,)).fetchone()

        if row:
            db.execute("""
                DELETE FROM pending_map_requests
                WHERE request_id = ?
            """, (request_id,))

    if row:
        try:
            await context.bot.delete_message(
                chat_id=chat_id,
                message_id=button_message_id
            )
        except Exception as error:
            print("EXPIRED MAP BUTTON DELETE ERROR:", error)

async def cleanup_expired_map_requests(app):
    while True:
        try:
            now = datetime.utcnow().isoformat()

            with sqlite3.connect(MAP_DB) as db:
                rows = db.execute("""
                    SELECT request_id, chat_id, button_message_id
                    FROM pending_map_requests
                    WHERE expires_at <= ?
                """, (now,)).fetchall()

            for request_id, chat_id, button_message_id in rows:
                if button_message_id:
                    try:
                        await app.bot.delete_message(
                            chat_id=chat_id,
                            message_id=button_message_id
                        )
                    except Exception as error:
                        print("EXPIRED MAP BUTTON CLEANUP ERROR:", error)

                with sqlite3.connect(MAP_DB) as db:
                    db.execute("""
                        DELETE FROM pending_map_requests
                        WHERE request_id = ?
                    """, (request_id,))

        except Exception as error:
            print("PENDING MAP REQUEST CLEANUP ERROR:", error)

        await asyncio.sleep(30)

# ================= АВТОМАТИЧНИЙ ПОШУК ВАКАНСІЇ =================

async def auto_detect_vacancy_location(
    request_id,
    chat_id,
    message_id
):
    try:
        # Даємо автору 45 секунд на редагування оголошення
        await asyncio.sleep(45)

        now = datetime.utcnow().isoformat()

        # Перевіряємо, чи запит ще існує,
        # і чи не поставили мітку вручну
        with sqlite3.connect(MAP_DB) as db:
            db.row_factory = sqlite3.Row

            pending = db.execute("""
                SELECT *
                FROM pending_map_requests
                WHERE request_id = ?
                  AND chat_id = ?
                  AND message_id = ?
                  AND expires_at > ?
            """, (
                request_id,
                chat_id,
                message_id,
                now
            )).fetchone()

            if not pending:
                print(
                    "AUTO LOCATION: запит уже використаний або минув"
                )
                return

            existing = db.execute("""
                SELECT id
                FROM vacancy_markers
                WHERE chat_id = ?
                  AND message_id = ?
                  AND expires_at > ?
                LIMIT 1
            """, (
                chat_id,
                message_id,
                now
            )).fetchone()

            if existing:
                print(
                    "AUTO LOCATION: мітка вже існує",
                    existing["id"]
                )
                return

            announcement_text = pending["text"]
            user_id = pending["user_id"]
            button_message_id = pending["button_message_id"]

        # Не додаємо автоматично вакансію,
        # якщо в тексті вже є ознаки закриття
        if CLOSED_VACANCY_RE.search(announcement_text or ""):
            print("AUTO LOCATION: вакансія закрита")
            return

        # Шукаємо координати
        location = await find_location_in_announcement(
            announcement_text
        )

        if not location:
            print("AUTO LOCATION: точне місце не знайдено")
            return

        # Повторно перевіряємо запит перед записом
        now = datetime.utcnow()
        created = now
        expires = now + timedelta(hours=12)

        with sqlite3.connect(MAP_DB) as db:
            db.row_factory = sqlite3.Row

            pending = db.execute("""
                SELECT *
                FROM pending_map_requests
                WHERE request_id = ?
                  AND chat_id = ?
                  AND message_id = ?
                  AND expires_at > ?
            """, (
                request_id,
                chat_id,
                message_id,
                now.isoformat()
            )).fetchone()

            if not pending:
                print(
                    "AUTO LOCATION: ручний запит уже використано"
                )
                return

            existing = db.execute("""
                SELECT id
                FROM vacancy_markers
                WHERE chat_id = ?
                  AND message_id = ?
                  AND expires_at > ?
                LIMIT 1
            """, (
                chat_id,
                message_id,
                now.isoformat()
            )).fetchone()

            if existing:
                print(
                    "AUTO LOCATION: мітка вже створена",
                    existing["id"]
                )
                return

            # Записуємо автоматичну мітку
            cursor = db.execute("""
                INSERT INTO vacancy_markers
                (
                    user_id, chat_id, message_id, text,
                    latitude, longitude, label,
                    created_at, expires_at,
                    button_message_id, is_closed
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """, (
                user_id,
                chat_id,
                message_id,
                pending["text"],
                location["latitude"],
                location["longitude"],
                location["name"],
                created.isoformat(),
                expires.isoformat(),
                button_message_id
            ))

            marker_id = cursor.lastrowid

            db.execute("""
                DELETE FROM pending_map_requests
                WHERE request_id = ?
            """, (request_id,))

        # Замінюємо кнопку ручного додавання
        # на кнопку перегляду вакансії на карті
        if map_bot and button_message_id:
            keyboard = InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    "🗺 Переглянути оголошення на карті",
                    url=(
                        "https://t.me/PartTimeJobHub_bot_bot"
                        f"?startapp=marker_{marker_id}"
                    )
                )
            ]])

            try:
                await map_bot.edit_message_reply_markup(
                    chat_id=chat_id,
                    message_id=button_message_id,
                    reply_markup=keyboard
                )
            except Exception as error:
                print("AUTO MAP BUTTON ERROR:", error)

        print(
            f"AUTO LOCATION SAVED: {marker_id} | "
            f"{location['name']} | "
            f"{location['latitude']}, {location['longitude']}"
        )

    except asyncio.CancelledError:
        raise

    except Exception as error:
        print(
            "AUTO LOCATION ERROR:",
            repr(error)
        )

# ================= КНОПКА ДОДАВАННЯ МІТКИ =================

async def add_pin_button(update, context):
    msg = update.effective_message
    user = update.effective_user

    if not msg or not user or user.is_bot:
        return

    if msg.chat_id != CHAT_ID:
        return

    if msg.sender_chat:
        return

    if msg.text and msg.text.startswith("/"):
        return

    request_id = secrets.token_urlsafe(8)

    expires = (
        datetime.utcnow() + timedelta(minutes=5)
    ).isoformat()

    message_text = (
        msg.text or msg.caption or "[Повідомлення без тексту]"
    )

    try:
        app_url = (
            f"https://t.me/PartTimeJobHub_bot_bot"
            f"?startapp={request_id}"
        )

        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "📍 Розмістити оголошення на карті",
                url=app_url
            )
        ]])

        sent = await msg.reply_text(
            f"Автор оголошення: {user_link(user)}",
            reply_markup=keyboard,
            parse_mode="HTML",
            disable_notification=True
        )

        with sqlite3.connect(MAP_DB) as db:
            db.execute("""
                INSERT INTO pending_map_requests
                (request_id, user_id, chat_id, message_id, text,
                 expires_at, button_message_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                request_id,
                user.id,
                msg.chat_id,
                msg.message_id,
                message_text,
                expires,
                sent.message_id
            ))

        # Автоматичний пошук місця через 45 секунд
        create_background_task(
            auto_detect_vacancy_location(
                request_id,
                msg.chat_id,
                msg.message_id
            )
        )

        # Видалення запиту після завершення 5 хвилин
        asyncio.create_task(
            expire_map_request(
                context,
                request_id,
                msg.chat_id,
                sent.message_id
            )
        )

    except Exception as error:
        print("MAP BUTTON ERROR:", error)

# ================= НАТИСКАННЯ КНОПКИ =================

async def map_button_callback(update, context):
    query = update.callback_query
    request_id = query.data.replace("map:", "", 1)

    with sqlite3.connect(MAP_DB) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("""
            SELECT * FROM pending_map_requests
            WHERE request_id = ?
        """, (request_id,)).fetchone()

    if not row:
        await query.answer(
            "Цей запит уже недоступний.",
            show_alert=True
        )
        return

    if row["user_id"] != query.from_user.id:
        await query.answer(
            "Ця кнопка доступна лише автору оголошення.",
            show_alert=True
        )
        return

    if datetime.fromisoformat(row["expires_at"]) < datetime.utcnow():
        await query.answer(
            "Час дії кнопки минув.",
            show_alert=True
        )
        return

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "Відкрити карту та поставити мітку",
            web_app=WebAppInfo(
                url=MAP_WEBAPP_URL + "?mode=vacancy&request_id=" + request_id
            )
        )
    ]])

    try:
        await context.bot.send_message(
            chat_id=query.from_user.id,
            text="📍 Відкрий карту, щоб поставити позначку вакансії.",
            reply_markup=keyboard,
            disable_notification=True
        )

        await query.answer("Перевір приватні повідомлення бота.")

    except Exception as error:
        print("MAP PRIVATE MESSAGE ERROR:", error)
        await query.answer(
            "Спочатку відкрий приватний чат із ботом і натисни /start.",
            show_alert=True
        )

# ================= ЗБЕРЕЖЕННЯ ВИБРАНОЇ ТОЧКИ =================

# ================= ПЕРЕВІРКА TELEGRAM WEBAPP =================

def verify_webapp_data(init_data):
    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))

        received_hash = parsed.pop("hash", None)

        if not received_hash:
            return None

        auth_date = int(parsed.get("auth_date", "0"))

        if datetime.utcnow().timestamp() - auth_date > 86400:
            return None

        data_check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(parsed.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            return None

        user_data = json.loads(parsed.get("user", "{}"))

        return user_data

    except Exception as error:
        print("WEBAPP VERIFY ERROR:", error)
        return None

# ================= ЗАХИСТ РЕЖИМУ БОГА =================

map_admin_sessions = {}


# Вхід у режим бога
async def admin_unlock(request):
    try:
        data = await request.json()

        user = verify_webapp_data(data.get("initData", ""))

        if not user:
            return web.json_response(
                {"error": "Не вдалося перевірити Telegram"},
                status=403
            )

        admin_id = os.getenv("MAP_ADMIN_USER_ID", "")

        if str(user.get("id")) != admin_id:
            return web.json_response(
                {"error": "Доступ заборонено"},
                status=403
            )

        saved_password = os.getenv("MAP_ADMIN_PASSWORD", "")
        entered_password = str(data.get("password", ""))

        if not saved_password:
            return web.json_response(
                {"error": "Пароль не налаштований"},
                status=500
            )

        if not hmac.compare_digest(entered_password, saved_password):
            return web.json_response(
                {"error": "Неправильний пароль"},
                status=403
            )

        session_token = secrets.token_urlsafe(32)

        map_admin_sessions[session_token] = (
            int(user["id"]),
            datetime.utcnow() + timedelta(minutes=30)
        )

        return web.json_response({
            "success": True,
            "session": session_token
        })

    except Exception as error:
        print("ADMIN UNLOCK ERROR:", error)
        return web.json_response(
            {"error": "Помилка авторизації"},
            status=500
        )


# Видалення спільної мітки
async def admin_delete_marker(request):
    try:
        data = await request.json()

        user = verify_webapp_data(data.get("initData", ""))

        if not user:
            return web.json_response(
                {"error": "Не вдалося перевірити Telegram"},
                status=403
            )

        admin_id = os.getenv("MAP_ADMIN_USER_ID", "")

        if str(user.get("id")) != admin_id:
            return web.json_response(
                {"error": "Доступ заборонено"},
                status=403
            )

        session_token = str(data.get("session", ""))
        session = map_admin_sessions.get(session_token)

        if not session or session[0] != int(user["id"]):
            return web.json_response(
                {"error": "Потрібно знову ввести пароль"},
                status=403
            )

        if datetime.utcnow() > session[1]:
            map_admin_sessions.pop(session_token, None)

            return web.json_response(
                {"error": "Час авторизації минув"},
                status=403
            )

        marker_id = int(data.get("marker_id", 0))

        if marker_id <= 0:
            return web.json_response(
                {"error": "Некоректний номер мітки"},
                status=400
            )

        with sqlite3.connect(MAP_DB) as db:
            db.row_factory = sqlite3.Row

            row = db.execute("""
                SELECT chat_id, button_message_id
                FROM vacancy_markers
                WHERE id = ?
            """, (marker_id,)).fetchone()

            if not row:
                return web.json_response(
                    {"error": "Мітку не знайдено"},
                    status=404
                )

            chat_id = row["chat_id"]
            button_message_id = row["button_message_id"]

            db.execute("""
                DELETE FROM vacancy_markers
                WHERE id = ?
            """, (marker_id,))

        if map_bot and chat_id and button_message_id:
            try:
                await map_bot.delete_message(
                    chat_id=chat_id,
                    message_id=button_message_id
                )
            except Exception as error:
                print("ADMIN DELETE BUTTON ERROR:", error)

        return web.json_response({
            "success": True
        })

    except Exception as error:
        print("ADMIN DELETE ERROR:", error)
        return web.json_response(
            {"error": "Помилка видалення мітки"},
            status=500
        )

# ================= ПЕРЕВІРКА ПРАВ НА ДОДАВАННЯ МІТКИ =================

async def check_map_request_access(request):
    try:
        data = await request.json()

        user = verify_webapp_data(data.get("initData", ""))

        if not user:
            return web.json_response(
                {"error": "Не вдалося перевірити користувача"},
                status=403
            )

        request_id = str(data.get("request_id", ""))

        with sqlite3.connect(MAP_DB) as db:
            db.row_factory = sqlite3.Row

            row = db.execute("""
                SELECT *
                FROM pending_map_requests
                WHERE request_id = ?
            """, (request_id,)).fetchone()

        if not row:
            return web.json_response(
                {"error": "Запит не знайдено або вже використано"},
                status=404
            )

        if datetime.fromisoformat(row["expires_at"]) < datetime.utcnow():
            return web.json_response(
                {"error": "Час дії запиту минув"},
                status=410
            )

        user_id = int(user["id"])

        # Автор оголошення має право додавати мітку
        if row["user_id"] == user_id:
            return web.json_response({
                "success": True,
                "can_edit": True
            })

        # Перевіряємо, чи користувач адміністратор цього чату
        if not map_bot:
            return web.json_response(
                {"error": "Бот ще не запущений"},
                status=503
            )

        member = await map_bot.get_chat_member(
            chat_id=row["chat_id"],
            user_id=user_id
        )

        can_edit = member.status in ("administrator", "creator")

        return web.json_response({
            "success": True,
            "can_edit": can_edit
        })

    except Exception as error:
        print("MAP ACCESS CHECK ERROR:", error)

        return web.json_response(
            {"error": "Не вдалося перевірити права доступу"},
            status=500
        )

# ================= ЗАПУСК API-СЕРВЕРА =================

# Збереження вибраної позначки
async def save_map_marker(request):
    try:
        data = await request.json()

        init_data = data.get("initData", "")
        user = verify_webapp_data(init_data)

        if not user:
            return web.json_response(
                {"error": "Не вдалося перевірити користувача"},
                status=403
            )

        request_id = str(data.get("request_id", ""))
        latitude = float(data["lat"])
        longitude = float(data["lon"])
        label = str(data.get("label", ""))[:200]

        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            return web.json_response(
                {"error": "Некоректні координати"},
                status=400
            )

        marker_id = None
        button_message_id = None
        chat_id = None

        with sqlite3.connect(MAP_DB) as db:
            db.row_factory = sqlite3.Row

            row = db.execute("""
                SELECT * FROM pending_map_requests
                WHERE request_id = ?
            """, (request_id,)).fetchone()

            if not row:
                return web.json_response(
                    {"error": "Запит не знайдено"},
                    status=404
                )

            if row["user_id"] != int(user["id"]):
                try:
                    if not map_bot:
                        raise RuntimeError("Бот ще не запущений")

                    member = await map_bot.get_chat_member(
                        chat_id=row["chat_id"],
                        user_id=int(user["id"])
                    )

                    if member.status not in ("administrator", "creator"):
                        return web.json_response(
                            {"error": "Це оголошення належить іншому користувачу"},
                            status=403
                        )

                except Exception as error:
                    print("MAP ADMIN CHECK ERROR:", error)

                    return web.json_response(
                        {"error": "Не вдалося перевірити права адміністратора"},
                        status=403
                    )
                    
            if datetime.fromisoformat(row["expires_at"]) < datetime.utcnow():
                return web.json_response(
                    {"error": "Час дії запиту минув"},
                    status=410
                )

            created = datetime.utcnow()
            expires = created + timedelta(hours=12)

            button_message_id = row["button_message_id"]
            chat_id = row["chat_id"]

            cursor = db.execute("""
                INSERT INTO vacancy_markers
                (
                    user_id, chat_id, message_id, text,
                    latitude, longitude, label,
                    created_at, expires_at,
                    button_message_id, is_closed
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """, (
                user["id"],
                row["chat_id"],
                row["message_id"],
                row["text"],
                latitude,
                longitude,
                label,
                created.isoformat(),
                expires.isoformat(),
                button_message_id
            ))

            marker_id = cursor.lastrowid

            db.execute("""
                DELETE FROM pending_map_requests
                WHERE request_id = ?
            """, (request_id,))

        # ----- ЗАМІНА СТАРОЇ КНОПКИ -----
        if map_bot and button_message_id and marker_id:
            try:
                keyboard = InlineKeyboardMarkup([[
                    InlineKeyboardButton(
                        "🗺 Переглянути оголошення на карті",
                        url=f"https://t.me/PartTimeJobHub_bot_bot?startapp=marker_{marker_id}"
                    )
                ]])

                await map_bot.edit_message_reply_markup(
                    chat_id=chat_id,
                    message_id=button_message_id,
                    reply_markup=keyboard
                )

            except Exception as error:
                print("MAP BUTTON UPDATE ERROR:", error)

        return web.json_response(
            {
                "success": True,
                "marker_id": marker_id
            },
            headers={"Access-Control-Allow-Origin": "*"}
        )

    except Exception as error:
        print("MAP SAVE ERROR:", error)

        return web.json_response(
            {"error": "Помилка збереження позначки"},
            status=500
        )


# Дозвіл на запити з GitHub Pages
async def map_options(request):
    return web.Response(
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type"
        }
    )

@web.middleware
async def map_cors_middleware(request, handler):
    response = await handler(request)
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response


# ================= API СПІЛЬНОЇ КАРТИ =================

async def get_map_markers(request):
    now = datetime.utcnow().isoformat()

    with sqlite3.connect(MAP_DB) as db:
        db.row_factory = sqlite3.Row

        rows = db.execute("""
            SELECT id, text, latitude, longitude, label,
                   message_id, created_at, expires_at, is_closed
            FROM vacancy_markers
            WHERE expires_at > ?
            ORDER BY created_at DESC
        """, (now,)).fetchall()

    markers = [dict(row) for row in rows]

    return web.json_response(
        {"markers": markers},
        headers={"Access-Control-Allow-Origin": "*"}
    )


async def start_map_server():
    init_map_db()

    app = web.Application(
        middlewares=[map_cors_middleware]
    )

    # Завантаження спільних позначок
    app.router.add_get(
        "/api/markers",
        get_map_markers
    )

    # Збереження нової позначки
    app.router.add_post(
        "/api/markers",
        save_map_marker
    )

    # Дозвіл на запити з GitHub Pages
    app.router.add_options(
        "/api/markers",
        map_options
    )

    # Перевірка прав користувача на додавання мітки
    app.router.add_post(
        "/api/map-request-access",
        check_map_request_access
    )

    app.router.add_options(
        "/api/map-request-access",
        map_options
    )

    # Вхід у режим бога
    app.router.add_post(
        "/api/admin/unlock",
        admin_unlock
    )

    app.router.add_options(
        "/api/admin/unlock",
        map_options
    )

    # Видалення спільної мітки
    app.router.add_post(
        "/api/admin/delete-marker",
        admin_delete_marker
    )

    app.router.add_options(
        "/api/admin/delete-marker",
        map_options
    )

    runner = web.AppRunner(app)
    await runner.setup()

    site = web.TCPSite(
        runner,
        "0.0.0.0",
        MAP_PORT
    )

    await site.start()

    print(f"MAP SERVER STARTED ON PORT {MAP_PORT} ✅")

    return runner

# ================= ПІДРАХУНОК ЕМОДЗІ =================

# ================= ПІДРАХУНОК ЕМОДЗІ =================

def count_emoji(text: str) -> int:
    if not text:
        return 0
    pattern = re.compile(r"[\p{Extended_Pictographic}]", flags=re.UNICODE)
    return len(pattern.findall(text))

# ================= СЛУЖБОВІ ФУНКЦІЇ =================
def user_link(user):
    return f'<a href="tg://user?id={user.id}">{user.full_name}</a>'

async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    member = await context.bot.get_chat_member(CHAT_ID, update.effective_user.id)
    return member.status in ("administrator", "creator")

async def delete_later(msg, sec):
    await asyncio.sleep(sec)
    try:
        await msg.delete()
    except:
        pass

async def mute_user(context, user_id, hours):
    until = datetime.utcnow() + timedelta(hours=hours)
    try:
        await context.bot.restrict_chat_member(
            CHAT_ID,
            user_id,
            ChatPermissions(can_send_messages=False),
            until_date=until,
        )
    except:
        pass
        
# ================= ЗАХИСТ ВІД СТОРОННІХ БОТІВ =================
async def ban_non_admin_bots(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message

    if not msg or not msg.new_chat_members:
        return

    for new_user in msg.new_chat_members:
        if not new_user.is_bot:
            continue

        try:
            member = await context.bot.get_chat_member(
                CHAT_ID,
                new_user.id
            )

            # Ботів-адміністраторів не чіпаємо
            if member.status in ("administrator", "creator"):
                continue

            # Видаляємо бота без прав адміністратора
            await context.bot.ban_chat_member(
                chat_id=CHAT_ID,
                user_id=new_user.id
            )

            print(f"BOT REMOVED: {new_user.username or new_user.id}")

        except Exception as e:
            print("BOT PROTECTION ERROR:", e)
            
# ================= МОДЕРАЦІЯ =================
LINK_RE = re.compile(
    r"(https?://|www\.|t\.me/|telegram\.me/|telegram\.dog/)",
    re.IGNORECASE
)

GOOGLE_MAPS_RE = re.compile(
    r"(https?://)?(www\.)?"
    r"(maps\.google\.com|google\.[a-z.]+/maps|"
    r"goo\.gl/maps|maps\.app\.goo\.gl)",
    re.IGNORECASE
)

async def main_moderation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_message or update.effective_chat.id != CHAT_ID:
        return

    if update.edited_message or update.edited_channel_post:
        return

    user = update.effective_user
    msg = update.effective_message
    text = msg.text or msg.caption or ""

    # ----- ПОВІДОМЛЕННЯ З ОФІЦІЙНОГО КАНАЛУ -----
    if msg.sender_chat and msg.sender_chat.id == CHANNEL_ID:
        try:
            await context.bot.unpin_chat_message(
                chat_id=CHAT_ID,
                message_id=msg.message_id
            )
        except Exception as error:
            print("UNPIN CHANNEL ERROR:", error)

        try:
            await context.bot.send_message(
                chat_id=CHAT_ID,
                text='⬆️ <a href="https://t.me/robota_kiev_workk"><b>Повідомлення з КАНАЛУ ↗️</b></a>',
                parse_mode="HTML",
                disable_notification=True,
                disable_web_page_preview=True
            )
        except Exception as error:
            print("CHANNEL NOTICE ERROR:", error)

        return

    # ----- JOIN / LEFT -----
    if msg.new_chat_members or msg.left_chat_member:
        try:
            await msg.delete()
        except Exception:
            pass
        return

    if not user or user.is_bot or msg.sender_chat:
        return

    # ----- ПЕРЕВІРКА АДМІНІВ -----
    try:
        member = await context.bot.get_chat_member(CHAT_ID, user.id)

        if member.status in ("administrator", "creator"):
            await add_pin_button(update, context)
            return

    except Exception as error:
        print("ADMIN CHECK ERROR:", error)

    # ----- USERNAME REQUIRED -----
    if not user.username:
        await msg.delete()
        m = await context.bot.send_message(
            CHAT_ID,
            f"⚠️ {user_link(user)} ваш акаунт не підлягає правилам публікації, зверніться до адміністрації",
            parse_mode="HTML",
            disable_notification=True
        )
        asyncio.create_task(delete_later(m, 10))
        return

    # ----- LINKS -----
    if LINK_RE.search(text) and not GOOGLE_MAPS_RE.search(text):
        await msg.delete()
        await mute_user(context, user.id, MUTE_HOURS)
        m = await context.bot.send_message(
            CHAT_ID,
            f"🚫 {user_link(user)} публікація можлива лише на правах реклами, зверніться до адміністрації",
            parse_mode="HTML",
            disable_notification=True
        )
        asyncio.create_task(delete_later(m, 15))
        return

    # ----- EMOJI LIMIT -----
    emoji_count = count_emoji(text)

    if emoji_count > MAX_EMOJI:
        await msg.delete()
        await mute_user(context, user.id, MUTE_HOURS)
        m = await context.bot.send_message(
            CHAT_ID,
            f"🚫 {user_link(user)} публікація можлива лише на правах реклами, зверніться до адміністрації 😠",
            parse_mode="HTML",
            disable_notification=True
        )
        asyncio.create_task(delete_later(m, 15))
        return

    # ----- SHORT TEXT -----
    if text and len(text) < MIN_TEXT_LEN:
        await msg.delete()

        if user.id in warn_short_text:
            await mute_user(context, user.id, MUTE_HOURS)
            m = await context.bot.send_message(
                CHAT_ID,
                f"🚫 {user_link(user)} публікація можлива лише на правах реклами, зверніться до адміністрації 📛",
                parse_mode="HTML",
                disable_notification=True
            )
            asyncio.create_task(delete_later(m, 15))
        else:
            warn_short_text.add(user.id)
            m = await context.bot.send_message(
                CHAT_ID,
                f"⚠️ {user_link(user)} наступне подібне порушення призведе до обмеження в публікації, дотримуйтесь правил",
                parse_mode="HTML",
                disable_notification=True
            )
            asyncio.create_task(delete_later(m, 10))

        return

    # ----- КНОПКА ДОДАВАННЯ НА КАРТУ -----
    await add_pin_button(update, context)

# ================= ОНОВЛЕННЯ СТАТУСУ ВАКАНСІЇ НА КАРТІ =================

CLOSED_VACANCY_RE = re.compile(
    r"(?<!\w)(?:"
    r"закрит\w*|закри\w*|закры\w*|"
    r"не[\s,!.—-]*актуальн\w*|неактуальн\w*|"
    r"набір\s+завершен\w*|набор\s+завершен\w*|"
    r"працівник\w*\s+(?:знайден\w*|знайшл\w*)|"
    r"сотрудник\w*\s+(?:найден\w*|нашл\w*)|"
    r"людин\w*\s+знайшл\w*|человек\w*\s+нашл\w*"
    r")(?!\w)|"
    r"❌|❎|✖️?|✕|×|🚫|⛔️?|🔒",
    re.IGNORECASE
)

# ================= ОНОВЛЕННЯ ВАКАНСІЇ ПІСЛЯ РЕДАГУВАННЯ =================

async def handle_edited_vacancy(update, context):
    msg = update.edited_message

    if not msg or msg.chat_id != CHAT_ID:
        return

    if msg.sender_chat:
        return

    text = msg.text or msg.caption or ""
    new_text = text or "[Повідомлення без тексту]"

    now = datetime.utcnow().isoformat()

    with sqlite3.connect(MAP_DB) as db:
        db.row_factory = sqlite3.Row

        # ----- ОНОВЛЮЄМО ТЕКСТ ОЧІКУЮЧОГО ЗАПИТУ -----

        db.execute("""
            UPDATE pending_map_requests
            SET text = ?
            WHERE chat_id = ?
              AND message_id = ?
              AND expires_at > ?
        """, (
            new_text,
            msg.chat_id,
            msg.message_id,
            now
        ))

        # ----- ШУКАЄМО ВЖЕ СТВОРЕНУ МІТКУ -----

        marker = db.execute("""
            SELECT id, button_message_id, text, is_closed
            FROM vacancy_markers
            WHERE chat_id = ?
              AND message_id = ?
              AND expires_at > ?
            LIMIT 1
        """, (
            msg.chat_id,
            msg.message_id,
            now
        )).fetchone()

        # Якщо мітки ще немає, залишаємо оновлений текст
        # для майбутньої автоматичної перевірки.
        if not marker:
            print(
                f"MAP PENDING TEXT UPDATED: {msg.message_id}"
            )
            return

        # ----- ПЕРЕВІРКА ЗАКРИТТЯ ВАКАНСІЇ -----

        old_signals = [
            item.casefold()
            for item in CLOSED_VACANCY_RE.findall(
                marker["text"] or ""
            )
        ]

        new_signals = [
            item.casefold()
            for item in CLOSED_VACANCY_RE.findall(new_text)
        ]

        signal_added = any(
            new_signals.count(item) > old_signals.count(item)
            for item in set(new_signals)
        )

        signal_removed = any(
            old_signals.count(item) > new_signals.count(item)
            for item in set(old_signals)
        )

        if signal_added:
            is_closed = 1
        elif signal_removed:
            is_closed = 0
        else:
            is_closed = int(marker["is_closed"])

        db.execute("""
            UPDATE vacancy_markers
            SET text = ?, is_closed = ?
            WHERE id = ?
        """, (
            new_text,
            is_closed,
            marker["id"]
        ))

        button_message_id = marker["button_message_id"]

    # ----- КНОПКА ДЛЯ АКТИВНОЇ ВАКАНСІЇ -----

    if not map_bot:
        return

    try:
        if is_closed:

            # Видаляємо повідомлення бота повністю
            if button_message_id:
                try:
                    await map_bot.delete_message(
                        chat_id=msg.chat_id,
                        message_id=button_message_id
                    )
                except Exception as error:
                    print("MAP BUTTON DELETE ERROR:", error)

                with sqlite3.connect(MAP_DB) as db:
                    db.execute("""
                        UPDATE vacancy_markers
                        SET button_message_id = NULL
                        WHERE id = ?
                    """, (marker["id"],))

        else:

            keyboard = InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    "🗺 Переглянути оголошення на карті",
                    url=(
                        "https://t.me/PartTimeJobHub_bot_bot"
                        f"?startapp=marker_{marker['id']}"
                    )
                )
            ]])

            if button_message_id:

                await map_bot.edit_message_reply_markup(
                    chat_id=msg.chat_id,
                    message_id=button_message_id,
                    reply_markup=keyboard
                )

            else:

                sent = await msg.reply_text(
                    "🟢 PartTimeJobHub",
                    reply_markup=keyboard,
                    disable_notification=True
                )

                with sqlite3.connect(MAP_DB) as db:
                    db.execute("""
                        UPDATE vacancy_markers
                        SET button_message_id = ?
                        WHERE id = ?
                    """, (
                        sent.message_id,
                        marker["id"]
                    ))

    except Exception as error:
        print("MAP BUTTON UPDATE ERROR:", error)

    print(
        f"MAP VACANCY UPDATED: {marker['id']} | CLOSED: {is_closed}"
    )
    
# ================= ЩОДЕННЕ ПОВІДОМЛЕННЯ =================
async def send_daily_message(bot):
    global daily_message_id

    if daily_message_id:
        try:
            await bot.delete_message(CHAT_ID, daily_message_id)
        except:
            pass

    text = (
    "👋 <b>Вітаємо у PartTimeJobHub!</b>\n\n"

    '📋 Перед публікацією оголошення ознайомтеся з '
    '<a href="https://telegram.me/kiev_part_time_job/68858"><b>правилами ↗️</b></a> '
    'та дотримуйтесь їх 🫡\n\n'

    "⚠️ За порушення правил бот або адміністрація можуть обмежити можливість "
    "публікації оголошень без додаткового попередження.\n\n"

    "✅ <b>Статус «Верифікований»</b> — це надійний замовник, який дотримується всіх зазначених умов.\n\n"

    "💬 <b>«Чат Київ»</b> — спілкування учасників та чорний список.\n"
    "📢 <b>«Канал»</b> — вакансії від перевірених замовників."
)

    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "💬 Чат Києва",
                url="https://t.me/kiev_shat"
            ),
            InlineKeyboardButton(
                "📢 Канал ↗️",
                url="https://t.me/robota_kiev_workk"
            )
        ]
    ])

    msg = await bot.send_message(
        CHAT_ID,
        text,
        parse_mode="HTML",
        disable_notification=True,
        disable_web_page_preview=True,
        reply_markup=kb
    )

    daily_message_id = msg.message_id

    asyncio.create_task(delete_later(msg, 60 * 60 * 12))

async def daily_scheduler(app):
    """Фоновий цикл для щоденного повідомлення"""
    while True:
        now_kiev = datetime.utcnow() + KIEV_OFFSET
        next_time = now_kiev.replace(hour=7, minute=0, second=0, microsecond=0)
        if now_kiev >= next_time:
            next_time += timedelta(days=1)
        await asyncio.sleep((next_time - now_kiev).total_seconds())
        await send_daily_message(app.bot)

# ================= ПОШУК МІСЦЯ В ОГОЛОШЕННІ =================

async def find_location_in_announcement(text):
    """
    Шукає першу вулицю або торговий центр
    Києва і Київської області.
    Якщо перше місце не знайдено — інші не перевіряє.
    """

    if not text:
        return None

    clean_text = re.sub(r"<[^>]+>", " ", text)
    clean_text = re.sub(r"https?://\S+", " ", clean_text)
    clean_text = re.sub(r"\s+", " ", clean_text).strip()

    candidates = []

    settlements = [
        "Київ",
        "Ірпінь",
        "Буча",
        "Бровари",
        "Бориспіль",
        "Вишневе",
        "Гостомель",
        "Вишгород",
        "Обухів",
        "Боярка",
        "Васильків"
    ]

    street_candidates = []

    excluded_words = (
        "грн", "зарплата", "оплата", "ставка",
        "годин", "год", "років", "роки", "вік",
        "телефон", "досвід", "людей", "працівників"
    )

    # 1. Шукаємо назви вулиць із номером будинку
    street_matches = re.finditer(
        r"\b([А-ЯІЇЄҐа-яіїєґA-Za-z'’\-]+"
        r"(?:\s+[А-ЯІЇЄҐа-яіїєґA-Za-z'’\-]+){0,2})"
        r"\s+(\d{1,3}(?:/\d{1,3})?(?:-\w+)?)\b",
        clean_text
    )

    for match in street_matches:
        street = match.group(1).strip()
        number = match.group(2).strip()
        candidate = f"{street} {number}"

        if any(
            word in candidate.casefold()
            for word in excluded_words
        ):
            continue

        street_candidates.append(
            (match.start(), candidate)
        )

    # 2. Шукаємо вулиці зі словами-підказками
    street_pattern = (
        r"(?:вул(?:иця)?\.?|вулиці|просп(?:ект)?\.?|"
        r"бульвар|провулок|пл(?:оща)?\.?)\s*"
        r"[А-ЯІЇЄҐа-яіїєґA-Za-z0-9'’\-/ ]+?"
        r"(?=,|;|\.|$)"
    )

    for match in re.finditer(
        street_pattern,
        clean_text,
        flags=re.IGNORECASE
    ):
        candidate = match.group(0).strip(" ,.;:-")

        if candidate:
            street_candidates.append(
                (match.start(), candidate)
            )

    # 3. Сортуємо всі знайдені вулиці за порядком у тексті
    street_candidates.sort(key=lambda item: item[0])

    # 4. Беремо тільки першу вулицю
    if street_candidates:
        candidates = [street_candidates[0][1]]

    else:
        # Якщо вулиць немає — перевіряємо River Mall
        if re.search(
            r"\b(?:р[іи]вер\s*мол|river\s*mall)\b",
            clean_text,
            re.IGNORECASE
        ):
            candidates = ["River Mall, Київ"]

        else:
            # Якщо немає вулиці чи ТЦ — перевіряємо населений пункт
            for settlement in settlements:
                if re.search(
                    rf"\b{re.escape(settlement)}\b",
                    clean_text,
                    re.IGNORECASE
                ):
                    candidates = [settlement]
                    break

    print("AUTO LOCATION TEXT:", clean_text)
    print("AUTO LOCATION CANDIDATES:", candidates)

    if not candidates:
        print("AUTO LOCATION: місце в оголошенні не знайдено")
        return None

            # 5. Визначення першого місця та пошук координат
    import math

    async with aiohttp.ClientSession() as session:

        # Станції метро Києва
        metro_stations = [
            "Академмістечко", "Житомирська", "Святошин",
            "Нивки", "Берестейська", "Шулявська",
            "Політехнічний інститут", "Вокзальна",
            "Університет", "Театральна", "Хрещатик",
            "Арсенальна", "Дніпро", "Гідропарк",
            "Лівобережна", "Дарниця", "Чернігівська",
            "Лісова", "Героїв Дніпра", "Мінська",
            "Оболонь", "Почайна", "Тараса Шевченка",
            "Контрактова площа", "Поштова площа",
            "Майдан Незалежності", "Площа Українських Героїв",
            "Олімпійська", "Палац Україна", "Либідська",
            "Звіринецька", "Видубичі", "Славутич",
            "Осокорки", "Позняки", "Харківська",
            "Вирлиця", "Бориспільська", "Червоний хутір",
            "Палац спорту", "Кловська", "Печерська",
            "Золоті ворота", "Лук'янівська", "Дорогожичі",
            "Сирець", "Васильківська", "Голосіївська",
            "Деміївська", "Теремки", "Іподром"
        ]

        # Нормалізація назв
        def normalize_street(value):
            value = str(value).casefold().strip()

            value = re.sub(
                r"^(вулиця|улица|street|вул\.?|"
                r"проспект|просп\.?|бульвар|бул\.?|"
                r"провулок|пров\.?|узвіз|спуск)\s*",
                "",
                value
            )

            value = re.sub(
                r"\s+(вулиця|улица|street|проспект|"
                r"бульвар|провулок|узвіз|спуск)$",
                "",
                value
            )

            value = value.replace("ё", "е")
            value = value.replace("і", "и")
            value = value.replace("ї", "и")
            value = value.replace("ґ", "г")

            value = re.sub(
                r"[^a-zа-яіїєґ0-9\s]",
                " ",
                value
            )

            return " ".join(value.split())

        # Перевірка схожості назв вулиць
        def similar_street(first, second):
            first = normalize_street(first)
            second = normalize_street(second)

            if not first or not second:
                return False

            if first == second:
                return True

            # Наприклад:
            # Сковороди = вулиця Григорія Сковороди
            first_words = first.split()
            second_words = second.split()

            if first_words[-1] == second_words[-1]:
                if len(first_words[-1]) >= 6:
                    return True

            if first in second or second in first:
                shorter = min(len(first), len(second))
                longer = max(len(first), len(second))

                if shorter >= 7 and shorter / longer >= 0.65:
                    return True

            # Перевірка невеликих помилок у написанні
            if abs(len(first) - len(second)) > 2:
                return False

            previous = list(range(len(second) + 1))

            for i, char_first in enumerate(first, 1):
                current = [i]

                for j, char_second in enumerate(second, 1):
                    cost = 0 if char_first == char_second else 1

                    current.append(
                        min(
                            current[j - 1] + 1,
                            previous[j] + 1,
                            previous[j - 1] + cost
                        )
                    )

                previous = current

            return previous[-1] <= (
                1 if len(first) < 9 else 2
            )

        # Визначаємо населений пункт з тексту
        mentioned_settlement = None

        for settlement in settlements:
            if re.search(
                rf"(?<![А-ЯІЇЄҐа-яіїєґA-Za-z])"
                rf"{re.escape(settlement)}"
                rf"(?![А-ЯІЇЄҐа-яіїєґA-Za-z])",
                clean_text,
                re.IGNORECASE
            ):
                mentioned_settlement = settlement
                break

        # Збираємо можливі місця
        location_options = []

        for candidate_item in candidates:
            candidate_text = str(candidate_item).strip()

            position = clean_text.casefold().find(
                candidate_text.casefold()
            )

            if position < 0:
                continue

            is_mall = bool(
                re.search(
                    r"river\s*mall|рівер\s*мол",
                    candidate_text,
                    re.IGNORECASE
                )
            )

            is_settlement = any(
                candidate_text.casefold() == item.casefold()
                for item in settlements
            )

            location_options.append({
                "position": position,
                "name": candidate_text,
                "type": (
                    "mall" if is_mall
                    else "settlement" if is_settlement
                    else "street"
                )
            })

        # Додаємо станції метро
        for station in metro_stations:
            pattern = (
                r"(?<![А-ЯІЇЄҐа-яіїєґA-Za-z])"
                r"(?:метро\s+|м\.\s*)?"
                + re.escape(station)
                + r"(?![А-ЯІЇЄҐа-яіїєґA-Za-z])"
            )

            match = re.search(
                pattern,
                clean_text,
                re.IGNORECASE
            )

            if match:
                location_options.append({
                    "position": match.start(),
                    "name": station,
                    "type": "metro"
                })

        if not location_options:
            print("AUTO LOCATION: місце не знайдено")
            return None

        # Беремо тільки перше місце в оголошенні
        location_options.sort(
            key=lambda item: item["position"]
        )

        first_location = location_options[0]

        candidate = first_location["name"]
        location_type = first_location["type"]

        print(
            "AUTO LOCATION FIRST PLACE:",
            candidate,
            location_type
        )

        # Пошук через Nominatim
        async def nominatim_search(query, limit=15):
            try:
                async with session.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={
                        "q": query,
                        "format": "jsonv2",
                        "addressdetails": 1,
                        "namedetails": 1,
                        "extratags": 1,
                        "limit": limit,
                        "countrycodes": "ua",
                        "viewbox": "29.15,51.85,32.25,49.15",
                        "bounded": 1
                    },
                    headers={
                        "User-Agent": "PartTimeJobHubBot/1.0"
                    },
                    timeout=aiohttp.ClientTimeout(total=15)
                ) as response:

                    if response.status != 200:
                        print(
                            "AUTO LOCATION: помилка Nominatim",
                            response.status
                        )
                        return []

                    result = await response.json()

                    if isinstance(result, list):
                        return result

            except Exception as error:
                print(
                    "AUTO LOCATION SEARCH ERROR:",
                    repr(error)
                )

            return []

        # Перевірка координат у межах карти
        def valid_coordinates(item):
            try:
                lat = float(item["lat"])
                lon = float(item["lon"])

                if not (49.15 <= lat <= 51.85):
                    return None

                if not (29.15 <= lon <= 32.25):
                    return None

                address = item.get("address") or {}

                if address.get("country_code") != "ua":
                    return None

                return lat, lon

            except (KeyError, TypeError, ValueError):
                return None

        # Відстань до центру Києва
        def distance_to_kyiv(lat, lon):
            kyiv_lat = 50.4501
            kyiv_lon = 30.5234

            return (
                (lat - kyiv_lat) ** 2
                + (lon - kyiv_lon) ** 2
            )

        # --------------------------------------------------
        # ЯКЩО ЗНАЙДЕНО ЛИШЕ НАЗВУ МІСТА
        # --------------------------------------------------
        # Не ставимо мітку в центрі населеного пункту.
        # Переносимо її в напрямку Києва приблизно на 2,5 км.
        if location_type == "settlement":

            settlement_query = (
                f"{candidate}, Київська область, Україна"
            )

            results = await nominatim_search(
                settlement_query,
                limit=10
            )

            settlement_result = None

            for item in results:
                coords = valid_coordinates(item)

                if not coords:
                    continue

                address = item.get("address") or {}

                found_name = (
                    item.get("name")
                    or (item.get("namedetails") or {}).get("name")
                    or ""
                )

                display_name = item.get("display_name") or ""

                name_matches = (
                    similar_street(candidate, found_name)
                    or similar_street(
                        candidate,
                        display_name.split(",")[0]
                    )
                )

                if not name_matches:
                    continue

                locality = (
                    address.get("city")
                    or address.get("town")
                    or address.get("village")
                    or address.get("hamlet")
                    or address.get("municipality")
                    or ""
                )

                if not similar_street(candidate, locality):
                    continue

                settlement_result = coords
                break

            if not settlement_result:
                print(
                    "AUTO LOCATION: населений пункт не знайдено",
                    candidate
                )
                return None

            lat, lon = settlement_result

            # Напрямок від населеного пункту до Києва
            kyiv_lat = 50.4501
            kyiv_lon = 30.5234

            lat_difference = kyiv_lat - lat
            lon_difference = kyiv_lon - lon

            # Відстань у кілометрах приблизно
            distance_km = math.sqrt(
                (lat_difference * 111) ** 2
                + (
                    lon_difference
                    * 111
                    * math.cos(math.radians(lat))
                ) ** 2
            )

            # Не переносимо точку далеко:
            # максимум 2,5 км або 25% відстані до Києва
            move_km = min(2.5, distance_km * 0.25)

            if distance_km > 0:
                ratio = move_km / distance_km

                new_lat = lat + lat_difference * ratio
                new_lon = lon + lon_difference * ratio
            else:
                new_lat = lat
                new_lon = lon

            print(
                "AUTO LOCATION SETTLEMENT:",
                candidate,
                "точка зміщена в напрямку Києва",
                new_lat,
                new_lon
            )

            return {
                "name": candidate,
                "latitude": new_lat,
                "longitude": new_lon
            }

        # --------------------------------------------------
        # ВИТЯГУЄМО НОМЕР БУДИНКУ
        # --------------------------------------------------
        house_match = re.search(
            r"(\d{1,3}(?:/\d{1,3})?(?:-\w+)?)$",
            candidate.strip()
        )

        expected_house = (
            house_match.group(1).casefold()
            if house_match else None
        )

        expected_street = (
            candidate[:house_match.start()].strip()
            if house_match else candidate
        )

        # --------------------------------------------------
        # ФОРМУЄМО ПОШУКОВІ ЗАПИТИ
        # --------------------------------------------------
        if location_type == "metro":

            queries = [
                f"станція метро {candidate}, Київ, Україна",
                f"метро {candidate}, Київ, Україна"
            ]

        elif location_type == "mall":

            queries = [
                f"{candidate}, Київ, Україна"
            ]

        else:

            street_variants = [expected_street]

            # Варіант написання російською
            russian_variant = expected_street

            replacements = [
                ("ій", "ый"),
                ("ська", "ская"),
                ("цька", "цкая"),
                ("зька", "зкая"),
                ("ька", "ькая")
            ]

            for old, new in replacements:
                if russian_variant.casefold().endswith(old):
                    russian_variant = (
                        russian_variant[:-len(old)] + new
                    )
                    break

            if (
                russian_variant.casefold()
                != expected_street.casefold()
            ):
                street_variants.append(russian_variant)

            queries = []

            # Перший етап — шукаємо тільки в Києві
            for variant in street_variants:
                if expected_house:
                    queries.append(
                        f"{variant} {expected_house}, Київ, Україна"
                    )
                else:
                    queries.append(
                        f"{variant}, Київ, Україна"
                    )

        # --------------------------------------------------
        # ПОШУК АДРЕСИ
        # --------------------------------------------------
        for query_index, query in enumerate(queries):

            print("AUTO LOCATION SEARCH:", query)

            results = await nominatim_search(query)

            valid_results = []

            for item in results:

                coords = valid_coordinates(item)

                if not coords:
                    continue

                lat, lon = coords

                address = item.get("address") or {}
                names = item.get("namedetails") or {}
                extra = item.get("extratags") or {}

                display_name = item.get("display_name") or ""
                found_name = names.get("name") or ""

                # Перевірка метро
                if location_type == "metro":

                    railway = (
                        extra.get("railway") or ""
                    ).casefold()

                    station_type = (
                        extra.get("station") or ""
                    ).casefold()

                    subway = (
                        extra.get("subway") or ""
                    ).casefold()

                    result_type = (
                        item.get("type") or ""
                    ).casefold()

                    result_class = (
                        item.get("class") or ""
                    ).casefold()

                    is_station = (
                        railway == "station"
                        or station_type == "subway"
                        or subway == "yes"
                        or (
                            result_class == "railway"
                            and result_type in ["station", "halt"]
                        )
                    )

                    name_matches = (
                        similar_street(candidate, found_name)
                        or similar_street(
                            candidate,
                            display_name.split(",")[0]
                        )
                    )

                    locality_text = display_name.casefold()

                    if (
                        not is_station
                        or not name_matches
                        or (
                            "київ" not in locality_text
                            and "kyiv" not in locality_text
                            and "kiev" not in locality_text
                        )
                    ):
                        continue

                # Перевірка торгового центру
                elif location_type == "mall":

                    if not (
                        similar_street(candidate, found_name)
                        or similar_street(candidate, display_name)
                    ):
                        continue

                # Перевірка вулиці
                else:

                    found_street = (
                        address.get("road")
                        or address.get("pedestrian")
                        or address.get("residential")
                        or address.get("footway")
                        or ""
                    )

                    alternative_names = [
                        found_name,
                        names.get("name:uk", ""),
                        names.get("name:ru", ""),
                        names.get("alt_name", ""),
                        names.get("old_name", ""),
                        extra.get("old_name", ""),
                        extra.get("alt_name", "")
                    ]

                    all_names = [found_street] + alternative_names

                    matched = any(
                        similar_street(expected_street, name)
                        for name in all_names
                        if name
                    )

                    if not matched:
                        print(
                            "AUTO LOCATION: вулиця не збігається",
                            expected_street,
                            found_street
                        )
                        continue

                    # Якщо номер будинку вказаний,
                    # вимагаємо точний збіг
                    if expected_house:
                        found_house = (
                            address.get("house_number") or ""
                        ).strip().casefold()

                        if found_house != expected_house:
                            print(
                                "AUTO LOCATION: номер не збігається",
                                expected_house,
                                found_house
                            )
                            continue

                    # Перший етап — тільки Київ
                    if query_index < len(queries):

                        locality = (
                            address.get("city")
                            or address.get("town")
                            or address.get("village")
                            or address.get("municipality")
                            or ""
                        ).strip().casefold()

                        is_kyiv = (
                            locality in ["київ", "kyiv", "kiev"]
                            or "київ" in display_name.casefold().split(",")
                            or "kyiv" in display_name.casefold()
                        )

                        # Поки шукаємо Київ — інші міста відкидаємо
                        if "Київ, Україна" in query and not is_kyiv:
                            continue

                valid_results.append({
                    "lat": lat,
                    "lon": lon,
                    "display_name": display_name
                })

            # Якщо знайшли точну адресу в Києві,
            # одразу використовуємо її
            if valid_results:

                # Якщо це вулиця, серед результатів області
                # вибираємо найближчий до Києва
                if location_type == "street":
                    valid_results.sort(
                        key=lambda result: distance_to_kyiv(
                            result["lat"],
                            result["lon"]
                        )
                    )

                selected = valid_results[0]

                print(
                    "AUTO LOCATION FOUND:",
                    candidate,
                    selected["display_name"],
                    selected["lat"],
                    selected["lon"]
                )

                return {
                    "name": candidate,
                    "latitude": selected["lat"],
                    "longitude": selected["lon"]
                }

            # Якщо Київ не дав результату,
            # для вулиці запускаємо пошук по області
            if (
                location_type == "street"
                and query_index == len(queries) - 1
            ):

                print(
                    "AUTO LOCATION: у Києві не знайдено, "
                    "шукаємо по Київській області"
                )

                for variant in street_variants:

                    if expected_house:
                        region_query = (
                            f"{variant} {expected_house}, "
                            f"Київська область, Україна"
                        )
                    else:
                        region_query = (
                            f"{variant}, Київська область, Україна"
                        )

                    region_results = await nominatim_search(
                        region_query,
                        limit=30
                    )

                    region_valid = []

                    for item in region_results:

                        coords = valid_coordinates(item)

                        if not coords:
                            continue

                        lat, lon = coords
                        address = item.get("address") or {}
                        names = item.get("namedetails") or {}
                        extra = item.get("extratags") or {}

                        found_street = (
                            address.get("road")
                            or address.get("pedestrian")
                            or address.get("residential")
                            or address.get("footway")
                            or ""
                        )

                        all_names = [
                            found_street,
                            names.get("name", ""),
                            names.get("name:uk", ""),
                            names.get("name:ru", ""),
                            names.get("alt_name", ""),
                            names.get("old_name", ""),
                            extra.get("old_name", ""),
                            extra.get("alt_name", "")
                        ]

                        if not any(
                            similar_street(expected_street, name)
                            for name in all_names
                            if name
                        ):
                            continue

                        if expected_house:
                            found_house = (
                                address.get("house_number") or ""
                            ).strip().casefold()

                            if found_house != expected_house:
                                continue

                        locality = (
                            address.get("city")
                            or address.get("town")
                            or address.get("village")
                            or address.get("hamlet")
                            or address.get("municipality")
                            or ""
                        ).strip()

                        if not locality:
                            continue

                        # Не беремо результати за межами Київської області
                        display_name = (
                            item.get("display_name") or ""
                        ).casefold()

                        if (
                            "київська область" not in display_name
                            and "kyiv oblast" not in display_name
                            and "kyivska oblast" not in display_name
                        ):
                            continue

                        region_valid.append({
                            "lat": lat,
                            "lon": lon,
                            "display_name": item.get("display_name") or ""
                        })

                    if region_valid:

                        # Якщо однакові вулиці є в кількох містах,
                        # беремо найближчий до Києва підтверджений результат
                        region_valid.sort(
                            key=lambda result: distance_to_kyiv(
                                result["lat"],
                                result["lon"]
                            )
                        )

                        selected = region_valid[0]

                        print(
                            "AUTO LOCATION FOUND IN OBLAST:",
                            candidate,
                            selected["display_name"],
                            selected["lat"],
                            selected["lon"]
                        )

                        return {
                            "name": candidate,
                            "latitude": selected["lat"],
                            "longitude": selected["lon"]
                        }

                    await asyncio.sleep(1)

            await asyncio.sleep(1)

    print(
        "AUTO LOCATION: перше місце не знайдено, "
        "інші місця не перевіряємо"
    )

    return None
    
# ================= ЗМІННІ КАРТИ =================

map_runner = None
map_bot = None

background_tasks = set()


def create_background_task(coro):
    task = asyncio.create_task(coro)
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)
    return task

# ================= ЗАПУСК БОТА =================

async def post_init(app):
    global map_runner, map_bot

    await app.bot.delete_webhook(drop_pending_updates=True)

    map_bot = app.bot

    map_runner = await start_map_server()

    create_background_task(daily_scheduler(app))
    create_background_task(expire_vacancy_buttons(app))
    create_background_task(cleanup_expired_map_requests(app))


# ================= ЗУПИНКА БОТА =================

async def post_shutdown(app):
    global map_runner, map_bot

    for task in list(background_tasks):
        task.cancel()

    if background_tasks:
        await asyncio.gather(
            *background_tasks,
            return_exceptions=True
        )

    background_tasks.clear()

    if map_runner:
        await map_runner.cleanup()
        map_runner = None

    map_bot = None

    print("MAP SERVER STOPPED ✅")

# ================= АВТОМАТИЧНЕ ПРИБИРАННЯ ПОВІДОМЛЕНЬ БОТА ЧЕРЕЗ 3 ГОДИНИ =================

async def expire_vacancy_buttons(app):
    while True:
        try:
            cutoff = (datetime.utcnow() - timedelta(hours=3)).isoformat()

            with sqlite3.connect(MAP_DB) as db:
                rows = db.execute("""
                    SELECT id, chat_id, button_message_id
                    FROM vacancy_markers
                    WHERE created_at <= ?
                    AND button_message_id IS NOT NULL
                """, (cutoff,)).fetchall()

            for marker_id, chat_id, button_message_id in rows:
                try:
                    await app.bot.delete_message(
                        chat_id=chat_id,
                        message_id=button_message_id
                    )
                except Exception as error:
                    if "message to delete not found" not in str(error).lower():
                        print("EXPIRED VACANCY MESSAGE DELETE ERROR:", error)

                with sqlite3.connect(MAP_DB) as db:
                    db.execute("""
                        UPDATE vacancy_markers
                        SET button_message_id = NULL
                        WHERE id = ?
                    """, (marker_id,))

        except Exception as error:
            print("VACANCY MESSAGE CLEANUP ERROR:", error)

        await asyncio.sleep(60)
        
async def post_init(app):
    global map_runner, map_bot

    await app.bot.delete_webhook(drop_pending_updates=True)

    map_bot = app.bot

    map_runner = await start_map_server()

    create_background_task(daily_scheduler(app))
    create_background_task(expire_vacancy_buttons(app))
    create_background_task(cleanup_expired_map_requests(app))

# ================= ОГОЛОШЕННЯ КАРТИ =================

def map_announcement_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "🗺 ВІДКРИТИ КАРТУ",
                url="https://t.me/PartTimeJobHub_bot_bot?startapp"
            )
        ]
    ])


def map_announcement_caption():
    return None


def map_announcement_photo_path():
    return os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "docs",
        "map-start.png"
    )


async def send_map_announcement(bot, chat_id):
    with open(map_announcement_photo_path(), "rb") as photo:
        return await bot.send_photo(
            chat_id=chat_id,
            photo=photo,
            caption=map_announcement_caption(),
            reply_markup=map_announcement_keyboard(),
            disable_notification=True
        )

# ================= ЗАПУСК КАРТИ =================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await send_map_announcement(
        context.bot,
        update.effective_chat.id
    )
    
# ================= КЕРУВАННЯ ПУБЛІКАЦІЯМИ =================

OWNER_ID = int(os.getenv("MAP_ADMIN_USER_ID", "0"))


# ================= АВТОРИЗАЦІЯ ЧЕРЕЗ TELEGRAM =================

async def admin_login(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return

    user = update.effective_user
    if not user:
        return

    admin_sessions.discard(user.id)
    admin_password_wait.add(user.id)

    await update.effective_message.reply_text(
        "🔐 Введіть пароль адміністратора:"
    )


async def check_admin_password(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    message = update.effective_message

    if not user or update.effective_chat.type != "private":
        return

    if user.id not in admin_password_wait:
        return

    entered_password = message.text.strip()
    admin_password_wait.discard(user.id)

    context.user_data["skip_publication_message_id"] = message.message_id

    try:
        await message.delete()
    except Exception:
        pass

    saved_password = os.getenv("MAP_ADMIN_PASSWORD", "")

    if not saved_password:
        await context.bot.send_message(
            chat_id=user.id,
            text="❌ Пароль адміністратора не налаштований у Railway."
        )
        return

    if not hmac.compare_digest(entered_password, saved_password):
        await context.bot.send_message(
            chat_id=user.id,
            text="❌ Неправильний пароль. Напишіть /admin для повторної спроби."
        )
        return

    admin_sessions.add(user.id)

    await context.bot.send_message(
        chat_id=user.id,
        text=(
            "✅ Авторизація успішна!\n\n"
            "Доступні команди:\n\n"
            "/post — створити публікацію\n"
            "/cancel — скасувати створення публікації\n"
            "/publish — опублікувати оголошення в каналі\n"
            "/chat_off — закрити групу для публікацій\n"
            "/chat_on — відкрити групу для публікацій"
        )
    )
    
# ================= АВТОРИЗАЦІЯ АДМІНІСТРАТОРА =================

admin_sessions = set()
admin_password_wait = set()


async def rozmistyty(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if (
        update.effective_chat.type != "private"
        or not update.effective_user
        or update.effective_user.id != OWNER_ID
    ):
        return

    if update.effective_user.id not in admin_sessions:
        return

    context.user_data["waiting_for_publication"] = True

    await update.effective_message.reply_text(
        "📝 Надішли текст публікації.\n\n"
        "Для кнопки карти напиши окремим рядком:\n"
        "/кнопка/\n\n"
        "Для клікабельного посилання напиши:\n"
        "Назва посилання /посилання https://адреса/\n\n"
        "Скасувати можна командою /cancel."
    )

async def cancel_publication(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if (
        update.effective_chat.type != "private"
        or not update.effective_user
        or update.effective_user.id != OWNER_ID
    ):
        return

    if update.effective_user.id not in admin_sessions:
        return

    context.user_data["waiting_for_publication"] = False
    admin_sessions.discard(update.effective_user.id)

    await update.effective_message.reply_text(
        "Створення публікації скасовано."
    )

async def receive_publication(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if (
        update.effective_message
        and context.user_data.get("skip_publication_message_id")
        == update.effective_message.message_id
    ):
        context.user_data.pop("skip_publication_message_id", None)
        return

    if (
        update.effective_chat.type != "private"
        or not update.effective_user
        or update.effective_user.id != OWNER_ID
        or update.effective_user.id not in admin_sessions
        or not context.user_data.get("waiting_for_publication")
    ):
        return

    raw_text = update.effective_message.text.strip()

    if not raw_text:
        return

    if len(raw_text) > 4096:
        await update.effective_message.reply_text(
            "❌ Текст задовгий. Максимум — 4096 символів."
        )
        return

    lines = raw_text.splitlines()
    result_lines = []
    buttons = []

    for line in lines:
        if line.strip() == "/кнопка/":
            buttons.append(
                InlineKeyboardButton(
                    "🗺 КАРТА",
                    url="https://t.me/PartTimeJobHub_bot_bot?startapp"
                )
            )
            continue

        match = re.match(
            r"^(.*?)\s*/посилання\s+(https?://\S+?)/\s*$",
            line.strip(),
            re.IGNORECASE
        )

        if match:
            link_text = match.group(1).strip()
            link_url = match.group(2).strip()

            if link_text and link_url:
                result_lines.append(
                    f'<a href="{html.escape(link_url, quote=True)}">'
                    f'{html.escape(link_text)}</a>'
                )
                continue

        result_lines.append(html.escape(line))

    final_text = "\n".join(result_lines).strip()

    if not final_text:
        await update.effective_message.reply_text(
            "❌ Додай текст публікації."
        )
        return

    keyboard = InlineKeyboardMarkup([buttons]) if buttons else None

    try:
        await context.bot.send_message(
            chat_id=CHAT_ID,
            text=final_text,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_notification=True,
            disable_web_page_preview=True
        )

        context.user_data["waiting_for_publication"] = False
        admin_sessions.discard(update.effective_user.id)

        await update.effective_message.reply_text(
            "✅ Публікацію розміщено в групі."
        )

    except Exception as error:
        print("PUBLICATION ERROR:", repr(error))

        await update.effective_message.reply_text(
            "❌ Не вдалося опублікувати. Перевір текст і посилання."
        )

    # ================= ЗАКРИТТЯ ТА ВІДКРИТТЯ ГРУПИ =================

async def chat_off(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    if (
        update.effective_chat.type != "private"
        or not user
        or user.id not in admin_sessions
    ):
        return

    try:
        chat = await context.bot.get_chat(CHAT_ID)
        permissions = chat.permissions

        if permissions is None:
            await update.effective_message.reply_text(
                "❌ Не вдалося отримати поточні дозволи групи."
            )
            return

        saved_permissions = permissions.to_dict()

        with sqlite3.connect(MAP_DB) as db:
            existing = db.execute(
                "SELECT permissions_json FROM chat_permissions WHERE chat_id = ?",
                (CHAT_ID,)
            ).fetchone()

            if existing is None:
                db.execute(
                    """
                    INSERT INTO chat_permissions (chat_id, permissions_json)
                    VALUES (?, ?)
                    """,
                    (CHAT_ID, json.dumps(saved_permissions))
                )

        await context.bot.set_chat_permissions(
            chat_id=CHAT_ID,
            permissions=ChatPermissions(
                can_send_messages=False,
                can_send_audios=False,
                can_send_documents=False,
                can_send_photos=False,
                can_send_videos=False,
                can_send_video_notes=False,
                can_send_voice_notes=False,
                can_send_polls=False,
                can_send_other_messages=False,
                can_add_web_page_previews=False,
            )
        )

        admin_sessions.discard(user.id)

        await update.effective_message.reply_text(
            "🔒 Групу закрито для публікацій учасників.\n"
            "Адміністратори можуть продовжувати писати."
        )

    except Exception as error:
        print("CHAT OFF ERROR:", repr(error))
        await update.effective_message.reply_text(
            "❌ Не вдалося закрити групу. Перевір права бота адміністратора."
        )
        
async def chat_on(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    if (
        update.effective_chat.type != "private"
        or not user
        or user.id not in admin_sessions
    ):
        return

    try:
        with sqlite3.connect(MAP_DB) as db:
            saved = db.execute(
                "SELECT permissions_json FROM chat_permissions WHERE chat_id = ?",
                (CHAT_ID,)
            ).fetchone()

        if saved is None:
            await update.effective_message.reply_text(
                "ℹ️ Немає збережених налаштувань. Спочатку потрібно закрити групу командою /chat_off."
            )
            return

        saved_permissions = json.loads(saved[0])

        supported_permissions = set(
            inspect.signature(ChatPermissions).parameters.keys()
        )

        saved_permissions = {
            key: value
            for key, value in saved_permissions.items()
            if key in supported_permissions
        }

        await context.bot.set_chat_permissions(
            chat_id=CHAT_ID,
            permissions=ChatPermissions(**saved_permissions)
        )

        with sqlite3.connect(MAP_DB) as db:
            db.execute(
                "DELETE FROM chat_permissions WHERE chat_id = ?",
                (CHAT_ID,)
            )

        admin_sessions.discard(user.id)

        await update.effective_message.reply_text(
            "🔓 Групу відкрито. Попередні дозволи учасників відновлено."
        )

    except Exception as error:
        print("CHAT ON ERROR:", repr(error))
        await update.effective_message.reply_text(
            "❌ Не вдалося відкрити групу. Перевір права бота адміністратора."
        )

# ================= КІНЕЦЬ КЕРУВАННЯ ГРУПОЮ =================

# ================= ПУБЛІКАЦІЯ ОГОЛОШЕННЯ =================

async def publish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return

    if (
        not update.effective_user
        or update.effective_user.id != OWNER_ID
    ):
        return

    if update.effective_user.id not in admin_sessions:
        return

    try:
        await send_map_announcement(context.bot, CHANNEL_ID)

        admin_sessions.discard(update.effective_user.id)

        await update.effective_message.reply_text(
            "✅ Оголошення опубліковано в каналі.",
            disable_notification=True
        )

    except Exception as e:
        print(f"ПОМИЛКА ПУБЛІКАЦІЇ В КАНАЛ: {repr(e)}")

        await update.effective_message.reply_text(
            f"❌ Помилка публікації в канал: {e}"
        )

# ================= КІНЕЦЬ ПУБЛІКАЦІЇ =================

# ================= ЗАПУСК =================

def main():
    app = (
        ApplicationBuilder()
        .token(TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            ban_non_admin_bots
        ),
        group=-1
    )

    app.add_handler(
        CommandHandler("start", start)
    )

    # Команда входу в адміністративну панель
    app.add_handler(
        CommandHandler("admin", admin_login)
    )

    # Перевірка пароля адміністратора
    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
            check_admin_password
        ),
        group=-3
    )

    app.add_handler(
        CommandHandler("post", rozmistyty)
    )

    app.add_handler(
        CommandHandler("cancel", cancel_publication)
    )

    # Отримання тексту для публікації
    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
            receive_publication
        ),
        group=-2
    )

    app.add_handler(
        CommandHandler("publish", publish)
    )

    # Закриття та відкриття групи
    app.add_handler(
        CommandHandler("chat_off", chat_off)
    )

    app.add_handler(
        CommandHandler("chat_on", chat_on)
    )
    
    app.add_handler(
        CallbackQueryHandler(
            map_button_callback,
            pattern=r"^map:"
        )
    )

    app.add_handler(
        MessageHandler(
            filters.ALL,
            main_moderation
        ),
        group=0
    )

    # Обробка редагування оголошень на карті
    app.add_handler(
        MessageHandler(
            filters.UpdateType.EDITED_MESSAGE & filters.Chat(CHAT_ID),
            handle_edited_vacancy
        ),
        group=1
    )

    print("BOT STARTED ✅")

    app.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
