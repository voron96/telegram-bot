from telegram import (
    Update,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
    BotCommand,
    BotCommandScopeChat,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeAllGroupChats
)
from telegram.error import BadRequest, NetworkError
from telegram.ext import (
    ApplicationBuilder,
    ExtBot,
    ContextTypes,
    MessageHandler,
    CommandHandler,
    CallbackQueryHandler,
    filters,
)
import urllib.request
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
import math
import calendar
from urllib.parse import parse_qsl, urlparse
from aiohttp import web
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from map_search_service import resolve_pending_vacancy, create_background_task as create_map_background_task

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
KYIV_TZ = ZoneInfo("Europe/Kyiv")

warn_short_text = set()
daily_message_id = None


# ================= СПІЛЬНА КАРТА =================

MAP_DB = "/data/markers.db"
MAP_PORT = int(os.getenv("PORT", "8080"))
MAP_GPKG = "/data/kyiv_addresses.gpkg"
MAP_WEBAPP_URL = "https://voron96.github.io/telegram-bot/"
MAP_START_PHOTO_URL = "https://voron96.github.io/telegram-bot/map-start.png"

def download_map_geopackage():
    if os.path.exists(MAP_GPKG) and os.path.getsize(MAP_GPKG) > 10_000_000:
        return

    url = "https://github.com/voron96/telegram-bot/releases/download/v1.0.0/planet_30.181.50.313_30.867.50.586.gpkg"
    temp_file = MAP_GPKG + ".part"


    try:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "PartTimeJobHub"}
        )

        with urllib.request.urlopen(request, timeout=60) as response:
            with open(temp_file, "wb") as file:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    file.write(chunk)

        if os.path.getsize(temp_file) < 10_000_000:
            raise Exception("Downloaded file is too small")

        os.replace(temp_file, MAP_GPKG)


    except Exception as error:
        if os.path.exists(temp_file):
            os.remove(temp_file)

        print(f"MAP GEOPACKAGE DOWNLOAD ERROR: {error}")

def inspect_map_geopackage():
    if not os.path.exists(MAP_GPKG):
        print("MAP GEOPACKAGE NOT FOUND ❌")
        return

    try:
        with sqlite3.connect(MAP_GPKG) as db:

            # Кількість адресних об'єктів
            for table in ["points", "multipolygons"]:
                count = db.execute(f"""
                    SELECT COUNT(*)
                    FROM "{table}"
                    WHERE other_tags LIKE '%addr:housenumber%'
                       OR other_tags LIKE '%addr:street%'
                       OR other_tags LIKE '%addr:full%'
                """).fetchone()[0]

                print("MAP ADDRESS COUNT:", table, count)

            # Приклади адрес у точках
            points = db.execute("""
                SELECT name, other_tags
                FROM points
                WHERE other_tags LIKE '%addr:housenumber%'
                   OR other_tags LIKE '%addr:street%'
                   OR other_tags LIKE '%addr:full%'
                LIMIT 15
            """).fetchall()

            print("MAP ADDRESS POINTS:", points)

            # Приклади адрес будівель
            buildings = db.execute("""
                SELECT name, building, other_tags
                FROM multipolygons
                WHERE other_tags LIKE '%addr:housenumber%'
                   OR other_tags LIKE '%addr:street%'
                   OR other_tags LIKE '%addr:full%'
                LIMIT 15
            """).fetchall()

            print("MAP ADDRESS BUILDINGS:", buildings)

    except Exception as error:
        print("MAP GEOPACKAGE INSPECT ERROR:", repr(error))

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
                is_closed INTEGER NOT NULL DEFAULT 0,
                is_manual INTEGER NOT NULL DEFAULT 0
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
                button_message_id INTEGER,
                message_timestamp REAL
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS scheduled_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_chat_id INTEGER NOT NULL,
                scheduled_at TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                geo_address TEXT,
                geo_latitude REAL,
                geo_longitude REAL,
                geo_label TEXT,
                geo_user_id INTEGER,
                series_id TEXT
            )
        """)
        scheduled_columns = [row[1] for row in db.execute("PRAGMA table_info(scheduled_posts)").fetchall()]
        for column, sql_type in (("geo_address", "TEXT"), ("geo_latitude", "REAL"),
                                 ("geo_longitude", "REAL"), ("geo_label", "TEXT"),
                                 ("geo_user_id", "INTEGER"), ("series_id", "TEXT")):
            if column not in scheduled_columns:
                db.execute(f"ALTER TABLE scheduled_posts ADD COLUMN {column} {sql_type}")

        db.execute("UPDATE scheduled_posts SET series_id = created_at WHERE series_id IS NULL OR series_id = ''")
        db.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_scheduled_posts_series_id
            AFTER INSERT ON scheduled_posts
            WHEN NEW.series_id IS NULL OR NEW.series_id = ''
            BEGIN
                UPDATE scheduled_posts SET series_id = NEW.created_at WHERE id = NEW.id;
            END
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS chat_permissions (
                chat_id INTEGER PRIMARY KEY,
                permissions_json TEXT NOT NULL
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS map_visits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                visited_at REAL NOT NULL
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_map_visits_visited_at
            ON map_visits(visited_at)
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

        if "is_manual" not in marker_columns:
            db.execute("""
                ALTER TABLE vacancy_markers
                ADD COLUMN is_manual INTEGER NOT NULL DEFAULT 0
            """)

        if "target_url" not in marker_columns:
            db.execute("""
                ALTER TABLE vacancy_markers
                ADD COLUMN target_url TEXT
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

        if "message_timestamp" not in pending_columns:
            db.execute("""
                ALTER TABLE pending_map_requests
                ADD COLUMN message_timestamp REAL
            """)
        pending_columns = [row[1] for row in db.execute("PRAGMA table_info(pending_map_requests)").fetchall()]
        for column, sql_type in (("search_address","TEXT"),("latitude","REAL"),("longitude","REAL"),("label","TEXT"),("auto_save_at","REAL")):
            if column not in pending_columns:
                db.execute(f"ALTER TABLE pending_map_requests ADD COLUMN {column} {sql_type}")

    print("БАЗА ДАНИХ КАРТИ ГОТОВА ✅")
    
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


# ================= ВІДМОВА ВІД ПОШУКУ РОБОТИ =================

def is_job_seeker_message(text):
    """True для повідомлень, де автор шукає роботу/підробіток, а не працівників."""
    import unicodedata

    value = unicodedata.normalize("NFKC", str(text or "")).casefold()
    value = value.replace("ё", "е")
    value = re.sub(r"[’'`]", "", value)
    value = re.sub(r"[^a-zа-яіїєґ0-9\s-]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()

    time_words = (
        r"(?:на\s+)?(?:сьогодні|сегодня|завтра|вечір|вечером|"
        r"вечора|день|дня|ранок|утро|вихідні|выходные)"
    )
    work_nouns = (
        r"(?:робот(?:у|а|и|і)|підробіт(?:ок|ку|ки)|"
        r"работ(?:у|а|ы|е)|подработ(?:ку|ка|ки)|"
        r"заробіт(?:ок|ку|ки)|заработ(?:ок|ка|ки))"
    )
    seeking_work = re.compile(
        r"\b(?:" + time_words + r"\s+){0,3}"
        r"(?:(?:я|ми|мы)\s+)?"
        r"(?:(?:та\s+мій\s+друг|і\s+мій\s+друг|и\s+мой\s+друг|с\s+другом|с\s+товарищем)\s+)?"
        r"(?:шукаю|шукаємо|шукаем|ищу|ищем)\s+"
        r"(?:(?:собі|себе)\s+)?"
        r"(?:(?:будь-яку|будь\s+яку|любую|постійну|постоянную|"
        r"тимчасову|временную|додаткову|дополнительную)\s+)?"
        r"(?:" + time_words + r"\s+){0,3}"
        + work_nouns + r"\b"
        r"(?:\s+" + time_words + r"){0,3}",
        re.IGNORECASE
    )
    needs_work = re.compile(
        r"\b(?:потрібна|потрібен|потрібно|нужна|нужен|нужно)\s+"
        r"(?:(?:мені|мне)\s+)?"
        r"(?:робот\w*|підроб\w*|подработ\w*)\b",
        re.IGNORECASE
    )
    return bool(seeking_work.search(value) or needs_work.search(value))


# ================= АВТОМАТИЧНИЙ ПОШУК ВАКАНСІЇ =================

async def auto_detect_vacancy_location(request_id, chat_id=None, message_id=None):
    """Бот розпізнає місце в оголошенні та передає запит пошуковому механізму карти."""
    try:
        with sqlite3.connect(MAP_DB) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT text FROM pending_map_requests WHERE request_id = ?", (request_id,)).fetchone()
        if not row:
            return
        if is_job_seeker_message(row["text"]):
            print("LOCATION EXTRACTION SKIPPED: автор шукає роботу", request_id, flush=True)
            return
        queries = await find_location_in_announcement(row["text"])
        search_address = queries[0] if queries else ""
        print("LOCATION EXTRACTION:", {
            "request_id": request_id,
            "message_id": message_id,
            "original_text": str(row["text"] or ""),
            "extracted_candidates": queries,
            "selected_query": search_address or None
        }, flush=True)
        if not search_address:
            print("LOCATION EXTRACTION FAILED:", request_id, flush=True)
            return
        with sqlite3.connect(MAP_DB) as db:
            db.execute("UPDATE pending_map_requests SET search_address = ? WHERE request_id = ?", (search_address, request_id))
        print("MAP SEARCH REQUEST:", {"request_id": request_id, "query": search_address}, flush=True)
        # Бот лише передає текст. Координати шукає сервер карти через окремий API.
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.post(
                f"http://127.0.0.1:{MAP_PORT}/api/background-map-search",
                json={"request_id": request_id, "query": search_address,
                      "chat_id": chat_id, "message_id": message_id}
            ) as response:
                result = await response.json()
                if response.status != 200 or not result.get("success"):
                    print("BACKGROUND MAP SEARCH REQUEST FAILED:", {
                        "request_id": request_id, "status": response.status,
                        "error": result.get("error")
                    }, flush=True)
    except Exception as error:
        print("LOCATION EXTRACTION ERROR:", request_id, repr(error), flush=True)

async def background_map_search(request):
    """Сервер карти приймає запит і виконує фоновий пошук для автозбереження."""
    try:
        payload = await request.json()
        request_id = str(payload.get("request_id") or "").strip()
        query = str(payload.get("query") or "").strip()
        if not request_id or not query:
            return web.json_response(
                {"success": False, "error": "request_id і query обов'язкові"},
                status=400
            )
        create_map_background_task(resolve_pending_vacancy(
            request_id, query, payload.get("chat_id"), payload.get("message_id")
        ))
        return web.json_response({"success": True, "accepted": True})
    except Exception as error:
        print("BACKGROUND MAP SEARCH API ERROR:", repr(error), flush=True)
        return web.json_response({"success": False, "error": "Помилка запуску пошуку"}, status=500)


# ================= КНОПКА ТА АВТОМАТИЧНЕ ДОДАВАННЯ МІТКИ =================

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
        datetime.utcnow() + timedelta(minutes=50)
    ).isoformat()

    message_text = (
        msg.text or msg.caption or "[Повідомлення без тексту]"
    )

    if is_job_seeker_message(message_text):
        print("MAP BUTTON SKIPPED: автор шукає роботу", {
            "message_id": msg.message_id,
            "text": repr(message_text)
        }, flush=True)
        return

    print("ADD PIN SOURCE:", {
        "message_id": msg.message_id,
        "text": repr(message_text)
    })

    try:
        app_url = (
            "https://t.me/PartTimeJobHub_bot_bot"
            f"?startapp={request_id}"
        )

        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "📍 Додати мітку",
                url=app_url
            )
        ]])

        # Публікуємо кнопку під оголошенням.
        sent = await msg.reply_text(
            f"Автор оголошення: {user_link(user)}",
            reply_markup=keyboard,
            parse_mode="HTML",
            disable_notification=True
        )

        auto_save_at = msg.date.timestamp() + 60
        with sqlite3.connect(MAP_DB) as db:
            db.execute("""
                INSERT INTO pending_map_requests
                (request_id, user_id, chat_id, message_id, text, expires_at,
                 button_message_id, message_timestamp, auto_save_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (request_id, user.id, msg.chat_id, msg.message_id,
                  message_text, expires, sent.message_id, msg.date.timestamp(),
                  auto_save_at))
        create_background_task(auto_detect_vacancy_location(request_id, msg.chat_id, msg.message_id))

        # Кнопка та запит мають діяти всі 50 хвилин.
        # Достроковий таймер на 5 хвилин тут не запускаємо.
        # Прострочені запити видаляє cleanup_expired_map_requests().

    except Exception as error:
        print("ADD PIN BUTTON ERROR:", repr(error))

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

# ================= ОБЛІК ВІДВІДУВАНЬ КАРТИ =================

async def record_map_visit(request):
    try:
        data = await request.json()
        user = verify_webapp_data(data.get("initData", ""))
        if not user or not user.get("id"):
            return web.json_response(
                {"success": False, "error": "Не вдалося перевірити Telegram"},
                status=403
            )

        visited_at = datetime.now(KYIV_TZ).timestamp()
        with sqlite3.connect(MAP_DB) as db:
            db.execute(
                "INSERT INTO map_visits (user_id, visited_at) VALUES (?, ?)",
                (int(user["id"]), visited_at)
            )

        return web.json_response({"success": True})
    except Exception as error:
        print("MAP VISIT RECORD ERROR:", repr(error), flush=True)
        return web.json_response(
            {"success": False, "error": "Не вдалося записати відвідування"},
            status=500
        )


def build_map_stats_text(multiplier=1):
    now = datetime.now(KYIV_TZ)
    day_start_dt = datetime(
        now.year, now.month, now.day, 0, 0, 0, tzinfo=KYIV_TZ
    )
    day_start = day_start_dt.timestamp()
    day_end = (day_start_dt + timedelta(days=1)).timestamp()

    with sqlite3.connect(MAP_DB) as db:
        unique_visitors, total_visits = db.execute("""
            SELECT COUNT(DISTINCT user_id), COUNT(*)
            FROM map_visits
            WHERE visited_at >= ? AND visited_at < ?
        """, (day_start, day_end)).fetchone()

        hourly_rows = []
        for hour in range(24):
            hour_start_dt = day_start_dt + timedelta(hours=hour)
            hour_end_dt = day_start_dt + timedelta(hours=hour + 1)
            hour_start = hour_start_dt.timestamp()
            hour_end = hour_end_dt.timestamp()
            visitors = db.execute("""
                SELECT COUNT(DISTINCT user_id)
                FROM map_visits
                WHERE visited_at >= ? AND visited_at < ?
            """, (hour_start, hour_end)).fetchone()[0]
            hourly_rows.append(
                f"{hour:02d}:00–{(hour + 1) % 24:02d}:00  |  {visitors * multiplier}"
            )

    hourly_table = "\n".join(hourly_rows)
    return (
        "📊 СТАТИСТИКА ВІДВІДУВАНЬ КАРТИ\n"
        f"📅 {now.strftime('%d.%m.%Y')} (час Києва)\n\n"
        "ГОДИНА             УНІКАЛЬНІ\n"
        "------------------------------\n"
        f"{hourly_table}\n"
        "------------------------------\n"
        f"👤 Унікальні за день: {unique_visitors * multiplier}\n"
        f"👁 Усього відкриттів: {total_visits * multiplier}"
    )


async def show_map_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    message = update.effective_message
    if (
        not user or not message or update.effective_chat.type != "private"
        or user.id not in admin_sessions
    ):
        return

    await admin_status_reply(
        message, context, build_map_stats_text(),
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Оновити", callback_data="map_stats:refresh")],
            [InlineKeyboardButton("↩️ Меню адміністратора", callback_data="scheduled_posts:home")]
        ])
    )


async def map_stats_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = query.from_user
    if not query.message or query.message.chat.type != "private" or not user:
        await query.answer()
        return

    is_admin = user.id in admin_sessions
    if is_admin:
        stats_text = build_map_stats_text()
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Оновити", callback_data="map_stats:refresh")],
            [InlineKeyboardButton("↩️ Меню адміністратора", callback_data="scheduled_posts:home")]
        ])
        await safe_admin_query_edit(query, stats_text, reply_markup=markup)
    else:
        stats_text = build_map_stats_text(multiplier=123)
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Оновити", callback_data="map_stats:refresh")],
            [InlineKeyboardButton("↩️ Головне меню", callback_data="main_menu:home")]
        ])
        await query.edit_message_text(
            text=stats_text,
            reply_markup=markup,
            disable_web_page_preview=True
        )

    await query.answer("Статистику оновлено")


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

        if not map_bot:
            return web.json_response(
                {"error": "Бот ще не готовий перевірити права групи"},
                status=503
            )
        try:
            member = await map_bot.get_chat_member(CHAT_ID, int(user["id"]))
        except Exception as error:
            print("ADMIN GROUP MEMBER CHECK ERROR:", repr(error), flush=True)
            return web.json_response(
                {"error": "Не вдалося перевірити статус у групі"},
                status=503
            )
        if member.status not in ("creator", "administrator"):
            return web.json_response(
                {"error": "Доступ лише для адміністраторів групи"},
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

        user, error, status = await verify_map_admin_session(data)
        if error:
            return web.json_response({"error": error}, status=status)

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


# Переміщення спільної мітки в режимі бога
async def admin_move_marker(request):
    try:
        data = await request.json()
        user, error, status = await verify_map_admin_session(data)
        if error:
            return web.json_response({"error": error}, status=status)

        marker_id = int(data.get("marker_id", 0))
        latitude = float(data.get("lat"))
        longitude = float(data.get("lon"))

        if marker_id <= 0 or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            return web.json_response(
                {"error": "Некоректні дані мітки"},
                status=400
            )

        if not (49.15 <= latitude <= 51.85 and 29.15 <= longitude <= 32.25):
            return web.json_response(
                {"error": "Нове місце має бути в межах Києва та області"},
                status=400
            )

        with sqlite3.connect(MAP_DB) as db:
            cursor = db.execute("""
                UPDATE vacancy_markers
                SET latitude = ?, longitude = ?
                WHERE id = ?
            """, (latitude, longitude, marker_id))

            if cursor.rowcount == 0:
                return web.json_response(
                    {"error": "Мітку не знайдено"},
                    status=404
                )

        return web.json_response({"success": True})

    except (TypeError, ValueError):
        return web.json_response(
            {"error": "Некоректні координати"},
            status=400
        )
    except Exception as error:
        print("ADMIN MOVE ERROR:", error)
        return web.json_response(
            {"error": "Помилка переміщення мітки"},
            status=500
        )


# ================= РУЧНІ МІТКИ АДМІНІСТРАТОРА =================

async def verify_map_admin_session(data):
    user = verify_webapp_data(data.get("initData", ""))
    if not user:
        return None, "Не вдалося перевірити Telegram", 403
    if not map_bot:
        return None, "Бот ще не готовий перевірити права групи", 503
    try:
        member = await map_bot.get_chat_member(CHAT_ID, int(user["id"]))
    except Exception as error:
        print("ADMIN GROUP MEMBER CHECK ERROR:", repr(error), flush=True)
        return None, "Не вдалося перевірити статус у групі", 503
    if member.status not in ("creator", "administrator"):
        return None, "Доступ лише для адміністраторів групи", 403

    session_token = str(data.get("session", ""))
    session = map_admin_sessions.get(session_token)
    if not session or session[0] != int(user["id"]):
        return None, "Потрібно знову ввести пароль", 403
    if datetime.utcnow() > session[1]:
        map_admin_sessions.pop(session_token, None)
        return None, "Час авторизації минув", 403
    return user, None, 200


async def admin_create_manual_marker(request):
    try:
        data = await request.json()
        user, error, status = await verify_map_admin_session(data)
        if error:
            return web.json_response({"error": error}, status=status)

        latitude = float(data.get("lat"))
        longitude = float(data.get("lon"))
        label = str(data.get("label", "Ручна мітка"))[:200].strip()
        marker_text = str(data.get("text", label))[:3000].strip()

        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            return web.json_response({"error": "Некоректні координати"}, status=400)
        if not (49.15 <= latitude <= 51.85 and 29.15 <= longitude <= 32.25):
            return web.json_response({"error": "Місце має бути в межах Києва та області"}, status=400)
        if not marker_text:
            return web.json_response({"error": "Введіть текст для мітки"}, status=400)

        created = datetime.utcnow()
        expires = created + timedelta(days=3650)

        with sqlite3.connect(MAP_DB) as db:
            cursor = db.execute("""
                INSERT INTO vacancy_markers
                (user_id, chat_id, message_id, text, latitude, longitude,
                 label, created_at, expires_at, button_message_id, is_closed, is_manual)
                VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, NULL, 0, 1)
            """, (
                int(user["id"]), CHAT_ID, marker_text, latitude, longitude,
                label or "Ручна мітка", created.isoformat(), expires.isoformat()
            ))
            marker_id = cursor.lastrowid

        return web.json_response({"success": True, "marker_id": marker_id})
    except (TypeError, ValueError):
        return web.json_response({"error": "Некоректні координати"}, status=400)
    except Exception as error:
        print("ADMIN CREATE MANUAL MARKER ERROR:", repr(error))
        return web.json_response({"error": "Не вдалося створити мітку"}, status=500)


async def admin_update_manual_marker(request):
    try:
        data = await request.json()
        user, error, status = await verify_map_admin_session(data)
        if error:
            return web.json_response({"error": error}, status=status)

        marker_id = int(data.get("marker_id", 0))
        marker_text = str(data.get("text", ""))[:3000].strip()
        if marker_id <= 0 or not marker_text:
            return web.json_response({"error": "Вкажіть мітку та текст"}, status=400)

        with sqlite3.connect(MAP_DB) as db:
            cursor = db.execute("""
                UPDATE vacancy_markers
                SET text = ?
                WHERE id = ?
            """, (marker_text, marker_id))
            if cursor.rowcount == 0:
                return web.json_response({"error": "Мітку не знайдено"}, status=404)

        return web.json_response({"success": True})
    except (TypeError, ValueError):
        return web.json_response({"error": "Некоректні дані"}, status=400)
    except Exception as error:
        print("ADMIN UPDATE MANUAL MARKER ERROR:", repr(error))
        return web.json_response({"error": "Не вдалося змінити текст мітки"}, status=500)


async def admin_attach_manual_marker(request):
    try:
        data = await request.json()
        user, error, status = await verify_map_admin_session(data)
        if error:
            return web.json_response({"error": error}, status=status)

        marker_id = int(data.get("marker_id", 0))
        message_link = str(data.get("message_link", "")).strip()
        parsed = urlparse(message_link)
        if (marker_id <= 0 or parsed.scheme not in ("http", "https")
                or (parsed.hostname or "").lower() not in ("t.me", "www.t.me")
                or parsed.username or parsed.password):
            return web.json_response({"error": "Вставте пряме посилання Telegram на конкретний допис"}, status=400)

        parts = [part for part in parsed.path.split("/") if part]
        if parts and parts[0].lower() == "s":
            parts = parts[1:]
        target_chat_id = None
        if len(parts) == 3 and parts[0].lower() == "c":
            internal_chat_id = int(parts[1])
            message_id = int(parts[2])
            if internal_chat_id <= 0:
                return web.json_response({"error": "Некоректне посилання на приватний чат"}, status=400)
            target_chat_id = int("-100" + str(internal_chat_id))
            canonical_path = "/c/{}/{}".format(internal_chat_id, message_id)
        elif len(parts) == 2:
            username = parts[0].lstrip("@")
            if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
                return web.json_response({"error": "Некоректне посилання на Telegram-чат"}, status=400)
            message_id = int(parts[1])
            canonical_path = "/{}/{}".format(username, message_id)
        else:
            return web.json_response({"error": "Потрібне посилання на конкретний допис, а не запрошення до чату"}, status=400)
        if message_id <= 0:
            return web.json_response({"error": "Некоректний номер повідомлення"}, status=400)

        target_url = "https://t.me" + canonical_path
        if parsed.query:
            target_url += "?" + parsed.query

        # Визначаємо, чи це наша група. Для інших чатів зберігаємо URL без спроби писати туди.
        if target_chat_id is None and map_bot:
            try:
                own_chat = await map_bot.get_chat(CHAT_ID)
                if (own_chat.username or "").casefold() == parts[0].lstrip("@").casefold():
                    target_chat_id = CHAT_ID
            except Exception as lookup_error:
                print("ADMIN ATTACH OWN CHAT LOOKUP:", repr(lookup_error))

        with sqlite3.connect(MAP_DB) as db:
            marker = db.execute("SELECT id FROM vacancy_markers WHERE id = ?", (marker_id,)).fetchone()
        if not marker:
            return web.json_response({"error": "Мітку не знайдено"}, status=404)

        reply_posted = False
        button_message_id = None
        if target_chat_id == CHAT_ID and map_bot:
            keyboard = InlineKeyboardMarkup([[
                InlineKeyboardButton("🗺 Переглянути оголошення на карті",
                    url="https://t.me/PartTimeJobHub_bot_bot?startapp=marker_{}".format(marker_id))
            ]])
            try:
                linked_message = await map_bot.send_message(chat_id=CHAT_ID, text="🟢 PartTimeJobHub",
                    reply_to_message_id=message_id, reply_markup=keyboard, disable_notification=True)
                button_message_id = linked_message.message_id
                reply_posted = True
            except Exception as send_error:
                print("ADMIN ATTACH REPLY ERROR (URL WILL BE SAVED):", repr(send_error))

        with sqlite3.connect(MAP_DB) as db:
            db.execute("""
                UPDATE vacancy_markers
                SET message_id = ?, chat_id = ?, button_message_id = ?, target_url = ?, is_manual = 1
                WHERE id = ?
            """, (message_id, target_chat_id if target_chat_id is not None else 0,
                  button_message_id, target_url, marker_id))
        return web.json_response({"success": True, "message_id": message_id,
            "button_message_id": button_message_id, "message_url": target_url,
            "reply_posted": reply_posted})
    except (TypeError, ValueError):
        return web.json_response({"error": "Некоректні дані прив'язки"}, status=400)
    except Exception as error:
        print("ADMIN ATTACH MANUAL MARKER ERROR:", repr(error))
        return web.json_response({"error": "Не вдалося прив'язати мітку"}, status=500)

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

        if is_job_seeker_message(row["text"]):
            return web.json_response(
                {"error": "Це повідомлення не є оголошенням про вакансію"},
                status=410
            )

        if datetime.fromisoformat(row["expires_at"]) < datetime.utcnow():
            return web.json_response(
                {"error": "Час дії запиту минув"},
                status=410
            )

        user_id = int(user["id"])

        # Автор оголошення має право додавати мітку
        if row["user_id"] == user_id:
            can_edit = True

        else:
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

        if not can_edit:
            return web.json_response({
                "success": True,
                "can_edit": False
            })

        # Координати вже готуються фоновим завданням після публікації.
        search_address = row["search_address"] or ""
        message_timestamp = row["message_timestamp"]
        if message_timestamp is None:
            # Сумісність із запитами, створеними до оновлення БД.
            message_timestamp = datetime.utcnow().timestamp()

        auto_save_at = float(row["auto_save_at"] or (float(message_timestamp) + 60))

        print("MAP AUTO SAVE DEADLINE:", {
            "request_id": request_id,
            "message_timestamp": float(message_timestamp),
            "auto_save_at": auto_save_at
        })

        return web.json_response({
            "success": True,
            "can_edit": True,
            "search_address": search_address,
            "latitude": row["latitude"],
            "longitude": row["longitude"],
            "label": row["label"] or "",
            "coordinates_ready": row["latitude"] is not None and row["longitude"] is not None,
            "auto_save_at": auto_save_at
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

            if is_job_seeker_message(row["text"]):
                return web.json_response(
                    {"error": "Для повідомлення про пошук роботи мітка не створюється"},
                    status=410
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


# Проксі Geoapify: ключ зберігається лише у змінних Railway.
async def map_geoapify_search(request):
    try:
        payload = await request.json()
        query = str(payload.get("query", "")).strip()[:250]

        if not query:
            return web.json_response(
                {"error": "Порожній пошуковий запит"},
                status=400
            )

        api_key = os.getenv("GEOAPIFY_API_KEY", "").strip()
        if not api_key:
            return web.json_response(
                {"error": "У Railway не задано GEOAPIFY_API_KEY"},
                status=503
            )

        # Підтримуємо як звичайний текстовий, так і структурований пошук.
        # Для метро name=... значно точніше за фразу "станція метро ...".
        params = {
            "format": "json",
            "lang": "uk",
            "filter": "countrycode:ua",
            "bias": "proximity:30.5234,50.4501",
            "limit": "20",
            "apiKey": api_key
        }

        structured_name = str(payload.get("name", "")).strip()[:150]
        if structured_name:
            params["name"] = structured_name
            for field in ("city", "country", "type"):
                value = str(payload.get(field, "")).strip()
                if value:
                    params[field] = value
        else:
            # Geoapify підтримує type=city разом із text для пошуку
            # міст, селищ і сіл. Не відкидаємо type для вільного запиту.
            params["text"] = query
            value = str(payload.get("type", "")).strip()
            if value:
                params["type"] = value
            for field in ("city", "country"):
                value = str(payload.get(field, "")).strip()
                if value:
                    params[field] = value

        timeout = aiohttp.ClientTimeout(total=12)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                "https://api.geoapify.com/v1/geocode/search",
                params=params
            ) as response:
                if response.status != 200:
                    print(
                        "GEOAPIFY HTTP ERROR:",
                        response.status,
                        flush=True
                    )
                    return web.json_response(
                        {"error": "Geoapify повернув HTTP " + str(response.status)},
                        status=502
                    )

                data = await response.json()

        return web.json_response(data)

    except asyncio.TimeoutError:
        print("GEOAPIFY TIMEOUT", flush=True)
        return web.json_response(
            {"error": "Geoapify не відповів за 12 секунд"},
            status=504
        )
    except Exception as error:
        print("GEOAPIFY SEARCH ERROR:", repr(error), flush=True)
        return web.json_response(
            {"error": "Помилка пошуку Geoapify"},
            status=502
        )




# ================= РЕЗЕРВНИЙ ДОВІДНИК АДРЕС КИЄВА =================

MAP_DICTIONARY_DB = "/data/kyiv_dictionary.sqlite"


def normalize_dictionary_text(value):
    value = str(value or "").lower().replace("ё", "е")
    value = re.sub(r"[’'\u0060ʼ]", "", value)
    value = re.sub(r"[-‐‑‒–—]", " ", value)
    value = re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def dictionary_name_variants(value):
    value = normalize_dictionary_text(value)
    variants = {value}
    prefixes = (
        "вулиця ", "вул ", "улица ", "ул ", "проспект ", "просп ",
        "пр т ", "бульвар ", "б р ", "провулок ", "пров ",
        "площа ", "пл "
    )
    suffixes = (
        " вулиця", " улица", " проспект", " просп", " провулок",
        " пров", " бульвар", " б-р", " площа", " узвіз", " шосе",
        " набережна"
    )
    for prefix in prefixes:
        if value.startswith(prefix):
            variants.add(value[len(prefix):].strip())
    for suffix in suffixes:
        if value.endswith(suffix):
            variants.add(value[:-len(suffix)].strip())

    return {item for item in variants if item}


# Кеш спільний для пошуку карти та розпізнавання адрес у боті.
# Після os.replace() під час завантаження нової БД сигнатура файлу зміниться,
# тому наступний запит автоматично перебудує кеш.
_KYIV_DICTIONARY_CACHE = None
_KYIV_DICTIONARY_CACHE_SIGNATURE = None


def get_kyiv_dictionary_cache(db=None):
    global _KYIV_DICTIONARY_CACHE, _KYIV_DICTIONARY_CACHE_SIGNATURE

    stat = os.stat(MAP_DICTIONARY_DB)
    signature = (stat.st_mtime_ns, stat.st_size)
    if (
        _KYIV_DICTIONARY_CACHE is not None
        and _KYIV_DICTIONARY_CACHE_SIGNATURE == signature
    ):
        return _KYIV_DICTIONARY_CACHE

    def read_rows(connection):
        return connection.execute("""
            SELECT street_id, alias FROM street_aliases
            UNION ALL
            SELECT id AS street_id, name AS alias FROM streets
        """).fetchall()

    if db is not None:
        rows = read_rows(db)
    else:
        with sqlite3.connect(MAP_DICTIONARY_DB) as connection:
            rows = read_rows(connection)

    aliases = []
    exact = {}
    street_names = set()

    for row in rows:
        street_id = int(row[0])
        alias = str(row[1] or "")
        variants = dictionary_name_variants(alias)
        if not variants:
            continue

        aliases.append((street_id, alias, variants))
        for variant in variants:
            exact.setdefault(variant, {}).setdefault(street_id, alias)
            street_names.add(normalize_dictionary_text(variant))

    cache = {
        "aliases": aliases,
        "exact": exact,
        "street_names": street_names
    }
    _KYIV_DICTIONARY_CACHE = cache
    _KYIV_DICTIONARY_CACHE_SIGNATURE = signature
    print("KYIV DICTIONARY CACHE READY:", {
        "aliases": len(aliases),
        "exact_names": len(exact),
        "street_names": len(street_names)
    }, flush=True)
    return cache


def dictionary_geometry_lines(geometry_json):
    try:
        geometries = json.loads(geometry_json or "[]")
    except Exception:
        return []
    lines = []
    for geometry in geometries:
        if not isinstance(geometry, dict):
            continue
        kind = geometry.get("type")
        coordinates = geometry.get("coordinates") or []
        if kind == "LineString" and len(coordinates) >= 2:
            lines.append(coordinates)
        elif kind == "MultiLineString":
            for line in coordinates:
                if isinstance(line, list) and len(line) >= 2:
                    lines.append(line)
    return lines


def dictionary_project_to_street(latitude, longitude, lines):
    best = None
    reference_lat = float(latitude)
    scale_x = math.cos(math.radians(reference_lat))
    target_x = float(longitude) * scale_x
    target_y = reference_lat
    for line in lines:
        for index in range(len(line) - 1):
            first, second = line[index], line[index + 1]
            ax, ay = float(first[0]) * scale_x, float(first[1])
            bx, by = float(second[0]) * scale_x, float(second[1])
            dx, dy = bx - ax, by - ay
            denominator = dx * dx + dy * dy
            ratio = 0.0 if denominator == 0 else (
                (target_x - ax) * dx + (target_y - ay) * dy
            ) / denominator
            ratio = max(0.0, min(1.0, ratio))
            px, py = ax + ratio * dx, ay + ratio * dy
            distance = (target_x - px) ** 2 + (target_y - py) ** 2
            if best is None or distance < best[0]:
                best = (distance, py, px / scale_x if scale_x else float(longitude))
    return None if best is None else (best[1], best[2])


def dictionary_street_midpoint(lines):
    segments = []
    total_length = 0.0
    for line in lines:
        for index in range(len(line) - 1):
            first, second = line[index], line[index + 1]
            lat_mid = (float(first[1]) + float(second[1])) / 2
            dx = (float(second[0]) - float(first[0])) * math.cos(math.radians(lat_mid))
            dy = float(second[1]) - float(first[1])
            length = math.hypot(dx, dy)
            if length > 0:
                segments.append((first, second, length))
                total_length += length
    if not segments or total_length <= 0:
        return None
    target, traversed = total_length / 2, 0.0
    for first, second, length in segments:
        if traversed + length >= target:
            ratio = (target - traversed) / length
            return (
                float(first[1]) + (float(second[1]) - float(first[1])) * ratio,
                float(first[0]) + (float(second[0]) - float(first[0])) * ratio
            )
        traversed += length
    return None


def find_dictionary_street(db, query):
    import difflib

    query_variants = dictionary_name_variants(query)
    dictionary_cache = get_kyiv_dictionary_cache(db)

    # Спочатку швидка перевірка точних назв та псевдонімів через кеш.
    exact_matches = {}
    for variant in query_variants:
        exact_matches.update(dictionary_cache["exact"].get(variant, {}))

    if len(exact_matches) == 1:
        street_id, matched_alias = next(iter(exact_matches.items()))
        return street_id, "exact", matched_alias
    if len(exact_matches) > 1:
        return None, "ambiguous", ""

    # Нечітке порівняння виконуємо лише коли точного збігу немає.
    scored, best_alias_by_street = {}, {}
    for street_id, alias, alias_variants in dictionary_cache["aliases"]:
        score = max(
            (
                difflib.SequenceMatcher(None, q, a).ratio()
                for q in query_variants for a in alias_variants
            ),
            default=0.0
        )
        if score > scored.get(street_id, 0):
            scored[street_id] = score
            best_alias_by_street[street_id] = alias
    ranked = sorted(scored.items(), key=lambda item: item[1], reverse=True)
    if not ranked or ranked[0][1] < 0.84:
        print("KYIV DICTIONARY CLOSE STREETS:", [
            {
                "street_id": street_id,
                "alias": best_alias_by_street.get(street_id, ""),
                "score": round(score, 3)
            }
            for street_id, score in ranked[:5]
        ], flush=True)
        return None, "not_found", ""
    if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < 0.045:
        print("KYIV DICTIONARY AMBIGUOUS STREETS:", [
            {
                "street_id": street_id,
                "alias": best_alias_by_street.get(street_id, ""),
                "score": round(score, 3)
            }
            for street_id, score in ranked[:5]
        ], flush=True)
        return None, "ambiguous", ""
    return ranked[0][0], "fuzzy", best_alias_by_street.get(ranked[0][0], "")

async def map_kyiv_dictionary_search(request):
    try:
        if not os.path.exists(MAP_DICTIONARY_DB):
            return web.json_response(
                {"success": False, "found": False, "error": "Довідник ще не завантажено"},
                status=503
            )
        payload = await request.json()
        street_query = str(payload.get("street", "")).strip()[:180]
        house_query = str(payload.get("house", "")).strip()[:30]
        if not street_query:
            return web.json_response({"success": False, "found": False}, status=400)

        with sqlite3.connect(MAP_DICTIONARY_DB) as connection:
            connection.row_factory = sqlite3.Row
            street_id, match_type, matched_alias = find_dictionary_street(connection, street_query)
            if not street_id:
                print("KYIV DICTIONARY STREET NOT RESOLVED:", street_query, match_type, flush=True)
                return web.json_response({
                    "success": True, "found": False, "reason": match_type
                })

            street = connection.execute("""
                SELECT id, name, geometry_json FROM streets WHERE id = ?
            """, (street_id,)).fetchone()
            if not street:
                return web.json_response({
                    "success": True, "found": False, "reason": "street_record_missing"
                })
            lines = dictionary_geometry_lines(street["geometry_json"])
            normalized_house = normalize_dictionary_text(house_query)

            if house_query:
                address = connection.execute("""
                    SELECT latitude, longitude, house_number
                    FROM addresses
                    WHERE street_id = ? AND normalized_house_number = ?
                    ORDER BY id LIMIT 1
                """, (street_id, normalized_house)).fetchone()
                if address:
                    latitude, longitude = float(address["latitude"]), float(address["longitude"])
                    exact = True
                    label = street["name"] + ", " + str(address["house_number"])
                    message = "📚 Знайдено точну адресу в резервній базі:"
                else:
                    number_match = re.match(r"^(\d+)", normalized_house)
                    if not number_match:
                        return web.json_response({
                            "success": True, "found": False,
                            "reason": "house_number_not_numeric"
                        })
                    wanted_number = int(number_match.group(1))
                    rows = connection.execute("""
                        SELECT latitude, longitude, normalized_house_number
                        FROM addresses
                        WHERE street_id = ? AND house_number IS NOT NULL
                    """, (street_id,)).fetchall()
                    lower, upper = None, None
                    for row in rows:
                        found_number = re.match(
                            r"^(\d+)", str(row["normalized_house_number"] or "")
                        )
                        if not found_number:
                            continue
                        numeric = int(found_number.group(1))
                        candidate = (
                            numeric,
                            float(row["latitude"]),
                            float(row["longitude"]),
                            str(row["normalized_house_number"] or "")
                        )
                        if numeric < wanted_number and (lower is None or numeric > lower[0]):
                            lower = candidate
                        if numeric > wanted_number and (upper is None or numeric < upper[0]):
                            upper = candidate

                    if lower and upper:
                        ratio = (wanted_number - lower[0]) / (upper[0] - lower[0])
                        estimated_lat = lower[1] + (upper[1] - lower[1]) * ratio
                        estimated_lon = lower[2] + (upper[2] - lower[2]) * ratio
                        snapped = dictionary_project_to_street(
                            estimated_lat, estimated_lon, lines
                        ) if lines else None
                        if snapped:
                            latitude, longitude = snapped
                        else:
                            latitude, longitude = estimated_lat, estimated_lon
                        message = "📍 Точний будинок не знайдено; визначено орієнтовне місце між сусідніми адресами:"
                    elif lower or upper:
                        # Якщо з одного боку вулиці немає сусіднього номера,
                        # використовуємо координати найближчого наявного будинку.
                        nearest = lower or upper
                        latitude, longitude = nearest[1], nearest[2]
                        message = "📍 Точний будинок не знайдено; використано координати найближчого будинку:"
                    elif lines:
                        # Якщо адресних точок на цій вулиці немає, ставимо мітку на самій вулиці.
                        midpoint = dictionary_street_midpoint(lines)
                        if not midpoint:
                            return web.json_response({
                                "success": True, "found": False,
                                "reason": "street_midpoint_failed"
                            })
                        latitude, longitude = midpoint
                        message = "📍 Будинки не знайдені; використано координати вулиці:"
                    else:
                        return web.json_response({
                            "success": True, "found": False,
                            "reason": "no_house_coordinates_or_street_geometry"
                        })

                    exact = False
                    label = street["name"] + ", орієнтир №" + house_query
            else:
                if not lines:
                    return web.json_response({
                        "success": True, "found": False, "reason": "street_geometry_missing"
                    })
                midpoint = dictionary_street_midpoint(lines)
                if not midpoint:
                    return web.json_response({
                        "success": True, "found": False, "reason": "street_midpoint_failed"
                    })
                latitude, longitude = midpoint
                exact = True
                label = street["name"]
                message = "📚 Знайдено вулицю в резервній базі:"

        return web.json_response({
            "success": True,
            "found": True,
            "result": {
                "lat": latitude, "lon": longitude,
                "name": street["name"], "street": street["name"],
                "matchedAlias": matched_alias,
                "renamedFrom": (
                    matched_alias
                    if match_type == "exact"
                    and not (
                        dictionary_name_variants(matched_alias)
                        & dictionary_name_variants(street["name"])
                    )
                    else ""
                ),
                "housenumber": house_query, "label": label,
                "source": "kyiv_dictionary",
                "resultType": "dictionary_address" if house_query else "dictionary_street",
                "exact": exact, "matchType": match_type, "message": message
            }
        })
    except Exception as error:
        print("KYIV DICTIONARY SEARCH ERROR:", repr(error), flush=True)
        return web.json_response(
            {"success": False, "found": False, "error": "Помилка резервного пошуку"},
            status=500
        )


async def upload_kyiv_dictionary(request):
    temp_path = MAP_DICTIONARY_DB + ".upload"
    try:
        reader = await request.multipart()
        password_field = await reader.next()
        if not password_field or password_field.name != "password":
            return web.json_response({"error": "Не передано пароль"}, status=400)
        entered_password = (await password_field.text()).strip()
        saved_password = os.getenv("MAP_ADMIN_PASSWORD", "")
        if not saved_password or not hmac.compare_digest(entered_password, saved_password):
            return web.json_response({"error": "Неправильний пароль"}, status=403)

        file_field = await reader.next()
        if not file_field or file_field.name != "file":
            return web.json_response({"error": "Не вибрано файл бази"}, status=400)

        os.makedirs("/data", exist_ok=True)
        total_size = 0
        with open(temp_path, "wb") as output:
            while True:
                chunk = await file_field.read_chunk(1024 * 1024)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > 35 * 1024 * 1024:
                    raise ValueError("Файл перевищує дозволені 35 МБ")
                output.write(chunk)

        with sqlite3.connect(temp_path) as check_db:
            if check_db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("SQLite перевірку цілісності не пройшла")
            tables = {
                row[0] for row in check_db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not {"metadata", "streets", "street_aliases", "addresses"}.issubset(tables):
                raise ValueError("У файлі немає потрібних таблиць довідника")
            metadata = dict(check_db.execute(
                "SELECT key, value FROM metadata"
            ).fetchall())
            if "Kyiv city administrative boundary only" not in metadata.get("scope", ""):
                raise ValueError("Це не база меж міста Києва")
            address_count = check_db.execute("SELECT COUNT(*) FROM addresses").fetchone()[0]
            street_count = check_db.execute("SELECT COUNT(*) FROM streets").fetchone()[0]
            if address_count < 10000 or street_count < 500:
                raise ValueError("У базі недостатньо адрес або вулиць")

        os.replace(temp_path, MAP_DICTIONARY_DB)
        print("KYIV DICTIONARY UPLOADED:", {
            "bytes": total_size, "addresses": address_count, "streets": street_count
        }, flush=True)
        return web.json_response({
            "success": True, "bytes": total_size,
            "addresses": address_count, "streets": street_count,
            "message": "Базу перевірено та збережено на Railway Volume."
        })
    except ValueError as error:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        return web.json_response({"error": str(error)}, status=400)
    except Exception as error:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        print("KYIV DICTIONARY UPLOAD ERROR:", repr(error), flush=True)
        return web.json_response({"error": "Не вдалося завантажити базу"}, status=500)



# Журнал пошуку карти — записи відображаються в Railway Logs.
async def map_search_log(request):
    try:
        payload = await request.json()

        event = str(payload.get("event", "unknown"))[:60]
        query = str(payload.get("input", ""))[:300]
        mode = str(payload.get("mode", ""))[:40]
        details = payload.get("details", {})

        if not isinstance(details, dict):
            details = {"value": str(details)[:1000]}

        log_entry = {
            "event": event,
            "input": query,
            "mode": mode,
            "details": details
        }

        print(
            "MAP_SEARCH_LOG:",
            json.dumps(log_entry, ensure_ascii=False, default=str)[:6000],
            flush=True
        )

        return web.json_response({"success": True})

    except Exception as error:
        print("MAP_SEARCH_LOG_ERROR:", repr(error), flush=True)
        return web.json_response(
            {"success": False, "error": "Не вдалося записати журнал"},
            status=400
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
                   message_id, target_url, created_at, expires_at, is_closed, is_manual
            FROM vacancy_markers
            WHERE expires_at > ?
            ORDER BY created_at DESC
        """, (now,)).fetchall()

    markers = [dict(row) for row in rows]

    return web.json_response(
        {"markers": markers},
        headers={"Access-Control-Allow-Origin": "*"}
    )

    # ================= ПОШУК АДРЕС GEOAPIFY =================


def count_emoji(text: str) -> int:
    if not text:
        return 0

    pattern = re.compile(
        r"[\p{Extended_Pictographic}]",
        flags=re.UNICODE
    )

    return len(pattern.findall(text))

# ================= СЛУЖБОВІ ФУНКЦІЇ =================

def user_link(user):
    return f'<a href="tg://user?id={user.id}">{user.full_name}</a>'

async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    member = await context.bot.get_chat_member(CHAT_ID, update.effective_user.id)
    return member.status in ("administrator", "creator")

def init_bot_message_cleanup_db():
    with sqlite3.connect(MAP_DB) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS bot_message_deletions (
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                delete_at REAL NOT NULL,
                next_attempt_at REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (chat_id, message_id)
            )
        """)


def schedule_bot_message_deletion(chat_id, message_id, delay_seconds=12 * 60 * 60):
    # Кожне повідомлення має власний строк; короткий модераційний таймер
    # може замінити стандартні 12 годин для цього самого message_id.
    delete_at = datetime.utcnow().timestamp() + max(1, int(delay_seconds))
    with sqlite3.connect(MAP_DB) as db:
        db.execute("""
            INSERT INTO bot_message_deletions
            (chat_id, message_id, delete_at, next_attempt_at, attempts)
            VALUES (?, ?, ?, ?, 0)
            ON CONFLICT(chat_id, message_id) DO UPDATE SET
                delete_at = excluded.delete_at,
                next_attempt_at = excluded.next_attempt_at,
                attempts = 0
        """, (int(chat_id), int(message_id), delete_at, delete_at))


class CleanupExtBot(ExtBot):
    async def _track_cleanup_result(self, result):
        # Не ставимо всі повідомлення бота на автоматичне видалення.
        # 12 годин — лише для публікацій через /post; модерація має власний таймер.
        return result

    async def send_message(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_message(*args, **kwargs)
        )

    async def send_photo(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_photo(*args, **kwargs)
        )

    async def send_video(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_video(*args, **kwargs)
        )

    async def send_animation(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_animation(*args, **kwargs)
        )

    async def send_audio(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_audio(*args, **kwargs)
        )

    async def send_document(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_document(*args, **kwargs)
        )

    async def send_voice(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_voice(*args, **kwargs)
        )

    async def send_video_note(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_video_note(*args, **kwargs)
        )

    async def send_sticker(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_sticker(*args, **kwargs)
        )

    async def send_location(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_location(*args, **kwargs)
        )

    async def send_venue(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_venue(*args, **kwargs)
        )

    async def send_contact(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_contact(*args, **kwargs)
        )

    async def send_poll(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_poll(*args, **kwargs)
        )

    async def send_dice(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_dice(*args, **kwargs)
        )

    async def send_media_group(self, *args, **kwargs):
        return await self._track_cleanup_result(
            await super().send_media_group(*args, **kwargs)
        )


async def bot_message_cleanup_worker(app):
    # Час видалення зберігається в SQLite на постійному Railway volume.
    while True:
        now = datetime.utcnow().timestamp()
        try:
            with sqlite3.connect(MAP_DB) as db:
                rows = db.execute("""
                    SELECT chat_id, message_id
                    FROM bot_message_deletions
                    WHERE next_attempt_at <= ?
                    ORDER BY delete_at
                    LIMIT 100
                """, (now,)).fetchall()

            for chat_id, message_id in rows:
                try:
                    await app.bot.delete_message(
                        chat_id=chat_id, message_id=message_id
                    )
                    with sqlite3.connect(MAP_DB) as db:
                        db.execute(
                            "DELETE FROM bot_message_deletions WHERE chat_id = ? AND message_id = ?",
                            (chat_id, message_id)
                        )
                    print("BOT MESSAGE DELETED AFTER 12 HOURS:", chat_id, message_id, flush=True)
                except Exception as error:
                    error_text = str(error).lower()
                    if "message to delete not found" in error_text or "message_id_invalid" in error_text:
                        with sqlite3.connect(MAP_DB) as db:
                            db.execute(
                                "DELETE FROM bot_message_deletions WHERE chat_id = ? AND message_id = ?",
                                (chat_id, message_id)
                            )
                    else:
                        with sqlite3.connect(MAP_DB) as db:
                            db.execute("""
                                UPDATE bot_message_deletions
                                SET attempts = attempts + 1, next_attempt_at = ?
                                WHERE chat_id = ? AND message_id = ?
                            """, (now + 300, chat_id, message_id))
                        print("BOT MESSAGE DELETE RETRY:", chat_id, message_id, repr(error), flush=True)
        except Exception as error:
            print("BOT MESSAGE CLEANUP WORKER ERROR:", repr(error), flush=True)

        await asyncio.sleep(15)


async def delete_later(msg, sec):
    # Короткий таймер для службових повідомлень модерації.
    # Публікації /post реєструються окремо після надсилання.
    if getattr(msg, "chat", None) and msg.chat.id in (CHAT_ID, CHANNEL_ID):
        schedule_bot_message_deletion(msg.chat.id, msg.message_id, sec)
        return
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
        asyncio.create_task(delete_later(m, 10))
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
        asyncio.create_task(delete_later(m, 10))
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
            asyncio.create_task(delete_later(m, 10))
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
        now_kiev = datetime.now(KYIV_TZ)
        next_time = now_kiev.replace(hour=7, minute=0, second=0, microsecond=0)
        if now_kiev >= next_time:
            next_time += timedelta(days=1)
        await asyncio.sleep((next_time - now_kiev).total_seconds())
        await send_daily_message(app.bot)

# ================= ПОШУК МІСЦЯ В ОГОЛОШЕННІ =================

async def find_location_in_announcement(text):
    import re
    import html
    import unicodedata

    if not text:
        return []

    original = html.unescape(str(text))
    original = re.sub(r"<[^>]+>", " ", original)
    # Прибираємо лише символи Markdown-оформлення, не сам текст.
    original = re.sub(r"[*_~\u0060]+", "", original)
    original = re.sub(r"https?://\S+", " ", original)

    def norm(value):
        value = unicodedata.normalize("NFKC", str(value or "").lower())
        value = value.replace("ё", "е")
        value = re.sub(r"[’'`]", "", value)
        value = re.sub(r"[‐‑‒–—-]", " ", value)
        value = re.sub(r"[^a-zа-яіїєґ0-9\s]", " ", value)
        return re.sub(r"\s+", " ", value).strip()

    lines = [
        re.sub(r"\s+", " ", line).strip(" \t,.;:-•")
        for line in original.splitlines()
    ]
    lines = [line for line in lines if line]

    print("LOCATION INPUT LINES:", repr(lines))

    word = r"[А-ЯІЇЄҐа-яіїєґA-Za-z'’\-]+"
    number = (
        r"\d{1,4}(?:[А-ЯІЇЄҐа-яіїєґA-Za-z]|-[А-ЯІЇЄҐа-яіїєґA-Za-z])?"
        r"(?:/\d{1,4}[А-ЯІЇЄҐа-яіїєґA-Za-z]?)?"
    )

    street_prefix = (
        r"(?:вул(?:иця)?\.?|ул(?:ица)?\.?|"
        r"просп(?:ект)?\.?|пр-т|"
        r"бульвар|бул\.?|б-р|"
        r"пров(?:улок)?\.?|пров\.?|пер\.?|"
        r"пл(?:оща)?\.?|набережна|шосе|узвіз|алея)"
    )

    candidates = []
    address_candidates = []
    fallback_candidates = []

    def add(target, kind, name, house=None, query=None):
        name = re.sub(r"\s+", " ", str(name or "")).strip(" ,.;:-")
        if not name:
            return

        key = (kind, norm(name), norm(house or ""))

        if not key[1]:
            return

        for item in target:
            old = (
                item["kind"],
                norm(item["name"]),
                norm(item.get("house") or "")
            )
            if old == key:
                return

        target.append({
            "kind": kind,
            "name": name,
            "house": house,
            "query": query or (
                f"{name} {house}" if house else name
            )
        })
 
    # Спеціальна, вузька перевірка адресного рядка.
    # Вона спрацьовує лише коли рядок явно починається з «Адрес:»
    # та містить російське/українське позначення вулиці й номер будинку.
    # Інші рядки та загальні правила пошуку не змінюються.
    explicit_address_re = re.compile(
        r"^\s*адрес(?:а)?\s*[:：-]?\s*"
        r"(?:ул(?:ица)?\.?|вул(?:иця)?\.?)\s*"
        r"(" + word + r"(?:\s+" + word + r"){0,3}?)"
        r"\s*,?\s*(" + number + r")\s*$",
        re.IGNORECASE
    )
    for source_line in original.splitlines():
        clean_line = re.sub(r"\s+", " ", source_line).strip()
        address_match = explicit_address_re.match(clean_line)
        if address_match:
            street_name = address_match.group(1).strip()
            house_number = address_match.group(2).strip()
            add(
                address_candidates,
                "address",
                street_name,
                house_number,
                f"{street_name}, {house_number}"
            )
            print("LOCATION EXPLICIT ADDRESS MATCH:", {
                "line": clean_line,
                "query": f"{street_name}, {house_number}"
            }, flush=True)
            break

    known_localities = [
        "Вишневе", "Буча", "Ірпінь", "Бровари", "Бориспіль",
        "Васильків", "Обухів", "Гостомель", "Коцюбинське",
        "Чабани", "Крюківщина", "Софіївська Борщагівка",
        "Петропавлівська Борщагівка", "Білогородка",
        "Вишгород", "Боярка", "Гатне", "Хотів",
        "Погреби", "Щасливе", "Калинівка", "Макарів",
        "Корчувате"
    ]

    locality_aliases = {
        "вишнево": "Вишневе", "ирпень": "Ірпінь",
        "бровары": "Бровари", "борисполь": "Бориспіль",
        "васильков": "Васильків", "обухов": "Обухів",
        "коцюбинское": "Коцюбинське", "чабаны": "Чабани",
        "крюковщина": "Крюківщина",
        "софиевская борщаговка": "Софіївська Борщагівка",
        "петропавловская борщаговка": "Петропавлівська Борщагівка",
        "белогородка": "Білогородка", "вышгород": "Вишгород",
        "гатное": "Гатне", "хотов": "Хотів",
        "корчувайте": "Корчувате"
    }

    # Зберігаємо населений пункт як контекст адреси.
    # Саме місто не повинно підміняти вулицю, якщо її не знайдено.
    normalized_original = norm(original)
    locality_hits = []
    for locality in known_localities:
        match = re.search(
            r"(?<!\w)" + re.escape(norm(locality)) + r"(?!\w)",
            normalized_original
        )
        if match:
            locality_hits.append((match.start(), -len(norm(locality)), locality))
    for alias, canonical in locality_aliases.items():
        match = re.search(
            r"(?<!\w)" + re.escape(norm(alias)) + r"(?!\w)",
            normalized_original
        )
        if match:
            locality_hits.append((match.start(), -len(norm(alias)), canonical))
    # Додатково зчитуємо довільний населений пункт після "м.", "місто",
    # "село" або "смт", навіть якщо його ще немає в локальному списку.
    explicit_locality_match = re.search(
        r"(?<!\w)(?:місто|село|смт|г\.?|город)\s+"
        r"(.+?)(?=\s+(?:" + street_prefix + r")(?=\s|(?<=\.)|[.,]|$)|[,;()\n]|$)",
        original,
        re.IGNORECASE
    )
    if explicit_locality_match:
        explicit_locality = re.sub(
            r"\s+", " ", explicit_locality_match.group(1)
        ).strip(" .,-")
        if explicit_locality:
            locality_hits.append((
                explicit_locality_match.start(),
                -len(norm(explicit_locality)),
                explicit_locality
            ))

    # Скорочення "м." вважаємо містом лише коли після назви
    # явно йде вулиця; окреме "м. Видубичі" може означати метро.
    short_city_match = re.search(
        r"(?<!\w)м\.?\s+(.+?)(?=\s+(?:" + street_prefix + r")(?=\s|(?<=\.)|[.,]|$))",
        original,
        re.IGNORECASE
    )
    if short_city_match:
        short_city = re.sub(
            r"\s+", " ", short_city_match.group(1)
        ).strip(" .,-")
        if short_city:
            locality_hits.append((
                short_city_match.start(),
                -len(norm(short_city)),
                short_city
            ))

    locality_context = min(locality_hits)[2] if locality_hits else ""
    explicit_street_context = bool(re.search(
        r"(?<!\w)" + street_prefix + r"(?=\s|(?<=\.))",
        original,
        re.IGNORECASE
    ))

    # Назви вулиць беремо з того самого київського словника,
    # який використовує пошук карти. Це дозволяє розпізнавати
    # короткі/нестандартні назви перед номером будинку.
    dictionary_street_names = set()
    try:
        if os.path.exists(MAP_DICTIONARY_DB):
            dictionary_street_names = get_kyiv_dictionary_cache()["street_names"]
    except Exception as error:
        print("LOCATION DICTIONARY READ ERROR:", repr(error), flush=True)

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
        "Деміївська", "Голосіївська", "Васильківська",
        "Виставковий центр", "Іподром", "Теремки",
        "Сирець", "Дорогожичі", "Лук'янівська",
        "Золоті ворота", "Палац спорту", "Кловська",
        "Печерська", "Звіринецька", "Видубичі",
        "Славутич", "Осокорки", "Позняки",
        "Харківська", "Вирлиця", "Бориспільська",
        "Червоний хутір"
    ]

    # Відомі ТРЦ — окремий тип, щоб карта шукала саме торговий центр.
    known_malls = [
        "Respublika Park", "Ретровіль", "Блокбастер",
        "Лавіна Молл", "Гулівер", "Ocean Plaza",
        "Караван", "Даринок", "SkyMall", "Dream Town",
        "River Mall", "Cosmo Multimall", "Art Mall",
        "ЦУМ", "Глобус", "Метроград", "Променада Центр",
        "Аладдін", "New Way", "Епіцентр"
    ]

    known_places = [
        "Ашан", "Сільпо", "Новус", "METRO",
        "Мармелад", "Охматдит"
    ]

    # Не підміняємо назви об'єктів псевдонімами: початковий текст
    # оголошення має дійти до пошуку карти без перейменування.

    forbidden = {
        # Слова з оголошень про роботу
        "шукаємо", "шукаю", "потрібні", "потрібно",
        "робота", "вакансія", "працевлаштування",
        "працівники", "працівник", "робітники",
        "робітник", "робочі", "робочий",
        "різноробочі", "різноробочий",
        "різноробочого", "різноробочих",
        "різноробоча", "різноробочим",
        "підсобники", "підсобник",
        "чоловіки", "жінки", "люди",
        "робити", "працювати",

        # Оплата та умови
        "оплата", "зарплата", "виробіток",
        "графік", "зміна", "досвід",
        "обов'язки", "вимоги", "телефон",
        "контакт", "грн", "година", "години",
        "ранку", "вечора", "поверх", "поверхів",
        "осіб", "людей", "мм", "см",

        # Будівельні роботи
        "штукатурка", "малярка", "плитка",
        "будівництво",

        # Службові слова, які не є назвами вулиць
        "до", "з", "із", "від", "на", "по",
        "за", "для", "через", "після",
        "перед", "біля", "поруч",
        "вантажник", "вантажники", "вантажника", "вантажників",
        "вантажником", "вантажниця", "вантажниці",
        "грузчик", "грузчика", "грузчики", "грузчиков",
        "фрукт", "фрукти", "фруктів", "овоч", "овочі", "овочів",
        "ящик", "ящики", "ящика", "ящиків",
        "мішок", "мішки", "мішка", "мішків",
        "роботи", "робота", "робіт", "година", "години", "годин",
        "час", "часа", "часов", "кг", "кілограм", "кілограмів",
        "екіпаж", "день", "людина", "людини", "людей",
        "человек", "человека", "человекa", "буде", "будуть",
        "будет", "будут", "потрібно", "нужно", "на завтра"
    }

    # За замовчуванням немає непідтвердженої адреси з явною вулицею та номером.
    explicit_street_house = False

    for line in lines:
        prepared = re.sub(
            r"^\s*(?:адрес(?:а)?|адреса роботи|локація|"
            r"місце роботи|місце|розташування|орієнтир)"
            r"\s*[:\-]?\s*",
            "",
            line,
            flags=re.IGNORECASE
        ).strip()

        if not prepared:
            continue

        normalized_line = norm(prepared)

        # Відомі ринки та їхні поширені написання.
        # Перевіряємо кожен очищений рядок після створення prepared.
        market_alias_patterns = [
            (r"(?<!\w)(?:бесарабк|бессарабк)[А-ЯІЇЄҐа-яіїєґ]*(?!\w)", "poi"),
            (r"(?<!\w)(?:бесарабськ|бессарабськ|бессарабск)[А-ЯІЇЄҐа-яіїєґ]*\s+рин[А-ЯІЇЄҐа-яіїєґ]*(?!\w)", "poi"),
            (r"(?<!\w)дарринок(?!\w)", "mall"),
            (r"(?<!\w)даринок(?!\w)", "mall"),
        ]
        for market_pattern, market_kind in market_alias_patterns:
            market_match = re.search(market_pattern, prepared, re.IGNORECASE)
            if market_match:
                market_name = market_match.group(0).strip()
                add(
                    fallback_candidates,
                    market_kind,
                    market_name,
                    query=market_name
                )

        if normalized_line in forbidden:
            continue
        
        # 1. Адреси з номером будинку.
        # Не дозволяємо захоплювати довільні слова з оголошення.
        
        address_patterns = [
            # Адреса з явним позначенням типу вулиці.
            re.compile(
                r"(?<!\w)" + street_prefix
                + r"(?=\s|(?<=\.))\s*(?!в\b|у\b|на\b|до\b|біля\b|поруч\b|"
                + r"навпроти\b|з\b|із\b|для\b)("
                + word + r"(?:\s+" + word + r"){0,3}?)"
                r"\s*,?\s+(" + number + r")(?![\w:])",
                re.IGNORECASE
            ),

            # Адреса після коми або крапки з комою.
            re.compile(
                r"(?:^|[,;])\s*("
                + word + r"(?:\s+" + word + r"){0,3}?)"
                r"\s*,\s*(" + number + r")(?![\w:])",
                re.IGNORECASE
            ),
            re.compile(
                r"(?:^|[,;])\s*("
                + word + r"(?:\s+" + word + r"){0,2}?)"
                r"\s+(" + number + r")(?![\w:])",
                re.IGNORECASE
            ),

            # Повна назва вулиці з кількох слів перед номером будинку.
            re.compile(
                r"(?<!\w)(" + word + r"(?:\s+" + word + r"){1,3})"
                r"\s+(" + number + r")(?![\w:])",
                re.IGNORECASE
            ),
            # Окрема коротка назва вулиці перед номером.
            re.compile(
                r"(?<!\w)(" + word + r")"
                r"\s+(" + number + r")(?![\w:])",
                re.IGNORECASE
            ),
            # Тип вулиці може стояти після назви: "Столичне шосе, 103".
            re.compile(
                r"(?<!\w)(" + word + r"(?:\s+" + word + r"){0,2}\s+"
                r"(?:проспект|просп\.?|бульвар|бул\.?|б-р|"
                r"провулок|пров\.?|пер\.?|площа|пл\.?|"
                r"набережна|шосе|узвіз|алея))"
                r"\s*,?\s+(" + number + r")(?![\w:])",
                re.IGNORECASE
            )
        ]

        line_addresses = []

        for pattern in address_patterns:
            for match in pattern.finditer(prepared):
                street_name = match.group(1).strip()
                house_number = match.group(2).strip()

                street_words = norm(street_name).split()
                if not street_words or any(part in forbidden for part in street_words):
                    continue

                # Без явного типу вулиці не приймаємо випадкове
                # одиночне слово перед числом як адресу.
                # Виняток — типові назви вулиць на -ська/-цька тощо.
                before_name = prepared[max(0, match.start() - 24):match.start()]
                has_street_prefix = bool(re.search(
                    r"(?:^|\W)" + street_prefix + r"\s*$",
                    before_name,
                    re.IGNORECASE
                ))
                street_suffix = re.search(
                    r"(?:івська|ївська|инська|інська|ська|цька|зька|"
                    r"ова|єва|ева|ина|іна|ана|ола|ів|їв)$",
                    norm(street_name)
                )
                # "Освіти" — реальна назва вулиці, але її закінчення
                # не входить до загального переліку суфіксів.
                known_single_word_streets = {"освіти"}

                if (
                    not has_street_prefix
                    and not street_suffix
                    and norm(street_name) not in known_single_word_streets
                    and norm(street_name) not in dictionary_street_names
                ):
                    continue

                # Діапазони, вік, вагу, кількість і тривалість
                # не можна трактувати як номер будинку.
                tail_after_number = prepared[match.end(2):]
                if re.match(r"\s*\+", tail_after_number):
                    continue
                if re.match(r"\s*[-–—]\s*\d", tail_after_number):
                    continue
                if re.match(
                    r"\s*(?:кг|гк|грн|годин\w*|час\w*|"
                    r"людин\w*|осіб|чол\w*|человек\w*|"
                    r"ящик\w*|мішк\w*|кілограм\w*)\b",
                    tail_after_number,
                    re.IGNORECASE
                ):
                    continue

                if re.fullmatch(
                    r"\d{1,4}\s*[-–—]\s*\d{1,4}",
                    house_number
                ):
                    continue

                if re.fullmatch(r"\d{1,2}", house_number):
                    before = prepared[
                        max(0, match.start() - 12):match.start()
                    ]
                    if re.search(r"\d{1,2}\s*:\s*$", before):
                        continue

                line_addresses.append({
                    "kind": "address",
                    "name": street_name,
                    "house": house_number,
                    "query": match.group(0).strip(" ,.;:-"),
                    "_position": match.start()
                })

        # Якщо в рядку є вулиця разом із номером будинку,
        # але парсер не зміг надійно виділити адресу, не знижуємо
        # точність до середини вулиці або центру населеного пункту.
        explicit_street_house = explicit_street_house or bool(
            re.search(
                r"(?<!\w)" + street_prefix
                + r"(?=\s|(?<=\.))\s*"
                + word + r"(?:\s+" + word + r"){0,3}?"
                + r"\s*,?\s+" + number + r"(?![\w:])",
                prepared,
                re.IGNORECASE
            )
        )

        # Зберігаємо адреси в порядку появи в оголошенні.
        line_addresses.sort(key=lambda item: item["_position"])

        for item in line_addresses:
            add(
                address_candidates,
                item["kind"],
                item["name"],
                item["house"],
                item.get("query")
            )

        # 2. Вулиця без номера, якщо є явний префікс.
        street_re = re.compile(
            r"(?<!\w)" + street_prefix + r"(?=\s|(?<=\.))\s*("
            + word + r"(?:\s+" + word + r"){0,2})",
            re.IGNORECASE
        )

        for match in street_re.finditer(prepared):
            street_name = match.group(1).strip()

            if norm(street_name) not in forbidden:
                add(fallback_candidates, "street", street_name)

        # Окрема назва вулиці без слова "вулиця".
        # Березняківська, Кирилівська тощо: тільки цілий короткий рядок,
        # без цифр та службових/робочих слів.
        if re.fullmatch(word, prepared, re.IGNORECASE):
            standalone_name = prepared.strip()
            if (
                len(standalone_name) >= 5
                and norm(standalone_name) not in forbidden
                and re.search(
                    r"(?:івська|ївська|ська|цька|зька|ова|єва|ина|іна|ська)$",
                    norm(standalone_name)
                )
            ):
                add(fallback_candidates, "street", standalone_name)

        # 3. Метро з явним зазначенням.
        metro_re = re.compile(
            r"(?:метро|станц(?:ія|ії)\s+метро|ст\.?\s*м\.?)\s+"
            r"(" + word + r"(?:\s+" + word + r"){0,2})",
            re.IGNORECASE
        )

        for match in metro_re.finditer(prepared):
            add(fallback_candidates, "metro", match.group(1))

        # 4. Відомі станції метро.
        for station in metro_stations:
            station_pattern = (
                r"(?<!\w)" + re.escape(norm(station)) + r"(?!\w)"
            )
            station_match = re.search(
                r"(?<!\w)" + re.escape(station) + r"(?!\w)",
                prepared,
                re.IGNORECASE
            )
            if station_match:
                # Відмінкова форма після прийменника часто означає район/вулицю,
                # а не станцію метро: «на Хрещатику», «біля Васильківської».
                # Явне «метро ...» вище має пріоритет і не блокується.
                before_station = prepared[:station_match.start()]
                clause_prefix = re.split(r"[,;.!?()]", before_station)[-1]
                has_explicit_metro_context = bool(re.search(
                    r"(?:метро|станц(?:ія|ії)\s+метро|ст\.?\s*м\.?)\s*$",
                    clause_prefix,
                    re.IGNORECASE
                ))
                has_area_preposition = bool(re.search(
                    r"(?:^|\s)(?:на|у|в|біля|поруч|поблизу)\s*$",
                    clause_prefix,
                    re.IGNORECASE
                ))
                inflected_station_form = bool(re.search(
                    r"(?:у|і|ою|ої|ій|ому|ім)$",
                    norm(station_match.group(0))
                ))
                if not (has_area_preposition and not has_explicit_metro_context):
                    add(
                        fallback_candidates, "metro",
                        station_match.group(0), query=station_match.group(0)
                    )

        # Російський варіант написання станції «Дорогожичі».
        # Нормалізуємо лише цю відому назву, не змінюючи інші слова оголошення.
        metro_aliases = {
            "дорогожичи": "Дорогожичі",
            "левобережная": "Лівобережна",
            "лесная": "Лісова",
            "позняки": "Позняки",
            "васильковская": "Васильківська",
            "теремки": "Теремки",
            "выдубичи": "Видубичі",
            "золотые ворота": "Золоті ворота",
            "дворец спорта": "Палац спорту",
            "дружбы народов": "Звіринецька",
            "площадь льва толстого": "Площа Українських Героїв",
            "площадь украинских героев": "Площа Українських Героїв",
            "минская": "Мінська",
            "оболонь": "Оболонь",
            "почайна": "Почайна",
            "петровка": "Почайна",
            "героев днепра": "Героїв Дніпра"
        }
        for alias, station in metro_aliases.items():
            alias_pattern = (
                r"(?<!\w)" + re.escape(norm(alias)) + r"(?!\w)"
            )
            alias_match = re.search(
                r"(?<!\w)" + re.escape(alias) + r"(?!\w)",
                prepared,
                re.IGNORECASE
            )
            if alias_match:
                before_alias = prepared[:alias_match.start()]
                alias_clause_prefix = re.split(r"[,;.!?()]", before_alias)[-1]
                alias_has_explicit_metro = bool(re.search(
                    r"(?:метро|станц(?:ія|ії)\s+метро|ст\.?\s*м\.?)\s*$",
                    alias_clause_prefix,
                    re.IGNORECASE
                ))
                alias_has_area_context = bool(re.search(
                    r"(?:^|\s)(?:на|у|в|біля|поруч|поблизу)\s*$",
                    alias_clause_prefix,
                    re.IGNORECASE
                ))
                if not (alias_has_area_context and not alias_has_explicit_metro):
                    add(fallback_candidates, "metro", alias_match.group(0))
        
        # 5. Відомі орієнтири, помилкові назви та ЖК

        # Спочатку перевіряємо, чи це житловий комплекс.
        # "ЖК Республіки" та "ЖК Республіка" мають
        # вести до одного правильного запиту.

        housing_complex_found = False

        housing_patterns = [
            # Універсально розпізнаємо ЖК, а не лише ЖК «Республіка».
            r"(?<!\w)(?:жк\.?|житловий\s+комплекс)\s*[«\"']?("
            + word + r"(?:\s+" + word + r"){0,3})(?:[»\"']|(?=\s*(?:[,;()]|$)))",
            r"(?<!\w)(" + word + r"(?:\s+" + word + r"){0,3})\s+жк\.?(?!\w)",
        ]

        for pattern in housing_patterns:
            match = re.search(pattern, prepared, re.IGNORECASE)
            if match:
                add(fallback_candidates, "poi", match.group(0), query=match.group(0))
                housing_complex_found = True

        # Перевіряємо звичайні назви орієнтирів.
        for place in known_places:
            place_pattern = (
                r"(?<!\w)" + re.escape(norm(place)) + r"(?!\w)"
            )

            match = re.search(place_pattern, prepared, re.IGNORECASE)
            if match:
                add(fallback_candidates, "poi", match.group(0))

        # Окрему назву «Республіка» розпізнаємо як пошуковий фрагмент,
        # але не вирішуємо самі, який саме об'єкт має на увазі автор.
        # Не витягуємо її з назви країни «Республіка Білорусь».
        republic_match = re.search(
            r"(?<!\w)(республіка|республика)(?!\w)"
            r"(?!\s+(?:білорусь|беларусь|белоруссия)\b)",
            prepared,
            re.IGNORECASE
        )
        if republic_match:
            republic_prefix = prepared[:republic_match.start()]
            is_location_context = (
                not republic_prefix.strip()
                or bool(re.search(r"[,;:.()\-]\s*$", republic_prefix))
                or bool(re.search(
                    r"\b(?:біля|поруч|навпроти|на\s+території|"
                    r"орієнтир|район|поблизу|жк|трц|тц)\s*$",
                    republic_prefix,
                    re.IGNORECASE
                ))
            )
            if is_location_context:
                add(fallback_candidates, "poi", republic_match.group(1))

        # 6. Медичні заклади.
        medical_re = re.compile(
            r"(поліклінік\w*|лікарн\w*|"
            r"медцентр\w*|медичн\w+\s+центр|"
            r"амбулаторі\w*|клінік\w*|"
            r"діагностичн\w+\s+центр)"
            r"\s*(?:№\s*)?("
            + word + r"(?:\s+" + word + r"){0,2})?",
            re.IGNORECASE
        )

        for match in medical_re.finditer(prepared):
            name = match.group(1).strip()
            detail = (match.group(2) or "").strip()

            if detail and norm(detail) not in forbidden:
                name += " " + detail

            add(fallback_candidates, "poi", name)

        # 7. ТРЦ / ТЦ — окремий тип об'єкта.
        mall_re = re.compile(
            r"(?<!\w)(?:ТРЦ|ТЦ|торгов(?:ий|ельний)\s+центр|"
            r"торгов(?:ий|ельний)\s+комплекс)\s*[«\"']?"
            r"(" + word + r"(?:\s+" + word + r"){0,3})",
            re.IGNORECASE
        )
        mall_suffix_re = re.compile(
            r"(?<!\w)(" + word + r"(?:\s+" + word + r"){0,3})\s+(?:ТРЦ|ТЦ)(?!\w)",
            re.IGNORECASE
        )

        for match in mall_re.finditer(prepared):
            add(fallback_candidates, "mall", match.group(0).strip(" ,.;:-"), query=match.group(0).strip(" ,.;:-"))

        for match in mall_suffix_re.finditer(prepared):
            add(fallback_candidates, "mall", match.group(0).strip(" ,.;:-"), query=match.group(0).strip(" ,.;:-"))

        # Відомі ТРЦ розпізнаємо і без слів "ТРЦ" або "ТЦ".
        for mall in known_malls:
            pattern = r"(?<!\w)" + re.escape(norm(mall)) + r"(?!\w)"
            mall_match = re.search(
                r"(?<!\w)" + re.escape(mall) + r"(?!\w)",
                prepared,
                re.IGNORECASE
            )
            if mall_match:
                add(
                    fallback_candidates, "mall",
                    mall_match.group(0), query=mall_match.group(0)
                )

        # 8. Інші об'єкти, не торгові центри.
        poi_re = re.compile(
            r"\b(БЦ|бізнес[- ]центр|школа|університет|коледж|ринок|"
            r"вокзал|автовокзал|завод|склад|супермаркет|аптека)"
            r"\s*[«\"']?("
            + word + r"(?:\s+" + word + r"){0,2})",
            re.IGNORECASE
        )

        for match in poi_re.finditer(prepared):
            name = (match.group(1) + " " + match.group(2)).strip()
            add(fallback_candidates, "poi", name)

        # 8. Населений пункт із позначенням.
        locality_re = re.compile(
            r"\b(село|смт|місто|м\.|с\.)\s+"
            r"(" + word + r"(?:\s+" + word + r"){0,2})",
            re.IGNORECASE
        )

        for match in locality_re.finditer(prepared):
            add(fallback_candidates, "locality", match.group(2))

        # 9. Відомі населені пункти та поширене написання
        # «Корчувайте» замість назви місцевості «Корчувате».
        for alias, locality in locality_aliases.items():
            alias_pattern = (
                r"(?<!\w)" + re.escape(norm(alias)) + r"(?!\w)"
            )
            alias_match = re.search(
                r"(?<!\w)" + re.escape(alias) + r"(?!\w)",
                prepared,
                re.IGNORECASE
            )
            if alias_match:
                add(
                    fallback_candidates, "locality",
                    alias_match.group(0), query=alias_match.group(0)
                )

        for locality in known_localities:
            locality_pattern = (
                r"(?<!\w)" + re.escape(norm(locality)) + r"(?!\w)"
            )

            locality_match = re.search(
                r"(?<!\w)" + re.escape(locality) + r"(?!\w)",
                prepared,
                re.IGNORECASE
            )
            if locality_match:
                add(
                    fallback_candidates, "locality",
                    locality_match.group(0), query=locality_match.group(0)
                )

        # 10. Місце після слів-підказок.
        # Підтримуємо різні відмінки та формулювання, а не лише
        # одну фразу «біля/район»: «локації Хрещатику»,
        # «адреса — ...», «місце роботи: ...», «поблизу ...».
        context_stop_words = forbidden | {
            "налаштування", "автоматизації", "автоматизація",
            "звертайтеся", "звертайтесь", "уваги", "увагу",
            "потрібна", "потрібен", "потрібно", "шукаємо",
            "шукають", "робота", "вакансія", "терміново",
            "та", "і", "й", "але", "графік", "оплата",
            "зарплата", "зміна", "зміни", "працівник",
            "працівники", "людина", "людей", "година"
        }

        def add_context_candidate(raw_name):
            parts = re.sub(r"^[\s:;,.—-]+|[\s:;,.—-]+$", "", raw_name).split()
            clean_parts = []
            for part in parts:
                if norm(part) in context_stop_words:
                    break
                clean_parts.append(part)
            if not clean_parts:
                return
            candidate_name = " ".join(clean_parts[:4]).strip()
            if (
                norm(candidate_name)
                and not all(part.isdigit() for part in candidate_name.split())
            ):
                add(fallback_candidates, "poi", candidate_name, query=candidate_name)

        location_label_re = re.compile(
            r"(?<!\w)(?:локац(?:ія|ії|ію|ією|іях|ій)|"
            r"адрес(?:а|и|у|ою)?|"
            r"місц(?:е|я|і|ем)\s+робот(?:и|а)|"
            r"місце|розташуванн(?:я|і)|"
            r"орієнтир|район|у\s+районі|в\s+районі|"
            r"місцевість|на\s+території|"
            r"знаходиться|розташован(?:ий|а|е|і)|"
            r"знаходимося|працюємо)\s*[:=—-]?\s*"
            r"(?:(?:на|у|в|біля|поруч(?:\s+(?:із|з|зі))?)\s+)?"
            r"([А-ЯІЇЄҐа-яіїєґA-Za-z0-9'’\-]+"
            r"(?:\s+[А-ЯІЇЄҐа-яіїєґA-Za-z0-9'’\-]+){0,3})",
            re.IGNORECASE
        )

        for match in location_label_re.finditer(prepared):
            add_context_candidate(match.group(1))

        # Прийменники близькості: назва після них є орієнтиром.
        proximity_context_re = re.compile(
            r"(?<!\w)(?:біля|поруч(?:\s+(?:із|з|зі))?|"
            r"навпроти|поблизу|неподалік\s+від|"
            r"возле|рядом\s+с|около|напротив)\s+"
            r"((?:(?:метро|трц|тц|жк|бц)\s+)?"
            r"[А-ЯІЇЄҐа-яіїєґA-Za-z0-9'’\-]+"
            r"(?:\s+[А-ЯІЇЄҐа-яіїєґA-Za-z0-9'’\-]+){0,3})",
            re.IGNORECASE
        )

        for match in proximity_context_re.finditer(prepared):
            add_context_candidate(match.group(1))

        # «на Хрещатику», «у Позняках», «в районі Лівобережної»:
        # беремо фразу як орієнтир, але не оголошуємо її метро.
        known_area_forms = {
            "хрещатику", "хрещатика", "лівобережній", "лівобережну",
            "васильківській", "васильківську", "теремках",
            "позняках", "осокорках", "оболоні", "дарниці",
            "видубичах", "дорогожичах", "сирці", "нивках",
            "шулявці", "печерську", "печерському"
        }
        area_context_re = re.compile(
            r"(?<!\w)(?:на|у|в|районі)\s+"
            r"(" + word + r"(?:\s+" + word + r"){0,2})",
            re.IGNORECASE
        )
        for match in area_context_re.finditer(prepared):
            area_name = match.group(1).strip()
            first_word = norm(area_name).split()[0] if norm(area_name) else ""
            if first_word in known_area_forms:
                add_context_candidate(area_name)

        
    # Якщо номер будинку після явної назви вулиці є,
    # але точну адресу не розібрано — не створюємо мітку.
    if explicit_street_house and not address_candidates:
        print("AUTO LOCATION: вулиця з номером є, але адресу не вдалося точно розібрати")
        return []

    # Якщо знайдено адресу з номером будинку,
    # шукаємо тільки її. Метро та орієнтири не підміняють адресу.
    if address_candidates:
        candidates = address_candidates
    else:
        # Пріоритет типів: ТРЦ/об'єкт з явним типом, вулиця, метро,
        # інші орієнтири, населений пункт. Беремо один запит:
        # check_map_request_access передає карті лише detected[0].
        priority = {
            "mall": 0,
            # Якщо назва без уточнення одночасно є вулицею і станцією,
            # віддаємо перевагу станції метро. Явне "вул." нижче
            # залишає тільки вуличні кандидати.
            "metro": 1,
            "street": 2,
            "poi": 3,
            "locality": 4
        }
        available_fallback = (
            [item for item in fallback_candidates if item["kind"] == "street"]
            if explicit_street_context
            else fallback_candidates
        )
        candidates = sorted(
            available_fallback,
            key=lambda item: priority.get(item["kind"], 9)
        )[:1]

    if not candidates:
        print("AUTO LOCATION: чітке місце не розпізнано")
        return []

    queries = []
    for candidate in candidates:
        query = str(candidate.get("query") or candidate.get("name") or "").strip()
        if query and query not in queries:
            queries.append(query)

    queries = queries[:1]

    print("AUTO LOCATION CANDIDATES:", candidates)
    print("AUTO LOCATION SEARCH QUERIES:", queries)

    return queries
    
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
            cutoff = (
                datetime.utcnow() - timedelta(hours=3)
            ).isoformat()

            with sqlite3.connect(MAP_DB) as db:
                rows = db.execute("""
                    SELECT id, chat_id, button_message_id
                    FROM vacancy_markers
                    WHERE created_at <= ?
                    AND button_message_id IS NOT NULL
                    AND is_manual = 0
                """, (cutoff,)).fetchall()

            for marker_id, chat_id, button_message_id in rows:
                try:
                    await app.bot.delete_message(
                        chat_id=chat_id,
                        message_id=button_message_id
                    )
                except Exception as error:
                    if "message to delete not found" not in str(error).lower():
                        print(
                            "EXPIRED VACANCY MESSAGE DELETE ERROR:",
                            error
                        )

                with sqlite3.connect(MAP_DB) as db:
                    db.execute("""
                        UPDATE vacancy_markers
                        SET button_message_id = NULL
                        WHERE id = ?
                    """, (marker_id,))

        except Exception as error:
            print("VACANCY MESSAGE CLEANUP ERROR:", error)

        await asyncio.sleep(60)


async def auto_save_pending_vacancy_markers(app):
    """Автоматично створює мітки через 60 секунд, навіть без натискання кнопки."""
    while True:
        try:
            now = datetime.utcnow()
            with sqlite3.connect(MAP_DB) as db:
                db.row_factory = sqlite3.Row
                rows = db.execute("""
                    SELECT * FROM pending_map_requests
                    WHERE auto_save_at IS NOT NULL AND auto_save_at <= ?
                      AND latitude IS NOT NULL AND longitude IS NOT NULL
                      AND expires_at > ?
                    ORDER BY auto_save_at LIMIT 50
                """, (now.timestamp(), now.isoformat())).fetchall()
            for row in rows:
                marker_id = None
                try:
                    if is_job_seeker_message(row["text"]):
                        with sqlite3.connect(MAP_DB) as db:
                            db.execute(
                                "DELETE FROM pending_map_requests WHERE request_id = ?",
                                (row["request_id"],)
                            )
                        if row["button_message_id"]:
                            try:
                                await app.bot.delete_message(
                                    chat_id=row["chat_id"],
                                    message_id=row["button_message_id"]
                                )
                            except Exception:
                                pass
                        print("AUTO MAP SAVE SKIPPED: автор шукає роботу", row["request_id"], flush=True)
                        continue

                    with sqlite3.connect(MAP_DB, timeout=10) as db:
                        db.execute("BEGIN IMMEDIATE")
                        exists = db.execute("SELECT 1 FROM pending_map_requests WHERE request_id = ?", (row["request_id"],)).fetchone()
                        if not exists:
                            db.rollback()
                            continue
                        created = datetime.utcnow()
                        cursor = db.execute("""
                            INSERT INTO vacancy_markers
                            (user_id, chat_id, message_id, text, latitude, longitude,
                             label, created_at, expires_at, button_message_id, is_closed)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                        """, (row["user_id"], row["chat_id"], row["message_id"], row["text"],
                              row["latitude"], row["longitude"], row["label"] or row["search_address"] or "Місце вакансії",
                              created.isoformat(), (created + timedelta(hours=12)).isoformat(),
                              row["button_message_id"]))
                        marker_id = cursor.lastrowid
                        db.execute("DELETE FROM pending_map_requests WHERE request_id = ?", (row["request_id"],))
                        db.commit()
                    if marker_id and row["button_message_id"]:
                        keyboard = InlineKeyboardMarkup([[
                            InlineKeyboardButton("🗺 Переглянути оголошення на карті",
                                url=f"https://t.me/PartTimeJobHub_bot_bot?startapp=marker_{marker_id}")
                        ]])
                        try:
                            await app.bot.edit_message_reply_markup(chat_id=row["chat_id"],
                                message_id=row["button_message_id"], reply_markup=keyboard)
                        except Exception as error:
                            print("AUTO MAP BUTTON UPDATE ERROR:", repr(error), flush=True)
                    print("AUTO VACANCY MARKER SAVED:", {"request_id": row["request_id"], "marker_id": marker_id}, flush=True)
                except Exception as error:
                    print("AUTO VACANCY MARKER SAVE ERROR:", row["request_id"], repr(error), flush=True)
            # Незбережені заявки не видаляємо через 90 секунд:
            # пошук може завершитися пізніше. Їх прибирає штатний
            # cleanup_expired_map_requests() після expires_at (50 хвилин).

        except Exception as error:
            print("AUTO VACANCY MARKER WORKER ERROR:", repr(error), flush=True)
        await asyncio.sleep(1)


async def post_init(app):
    global map_runner, map_bot

    await app.bot.delete_webhook(drop_pending_updates=True)
    # Для всіх звичайних приватних чатів і груп доступна лише /start.
    # Адмінські команди встановлюються окремо тільки в особистому чаті після пароля.
    public_commands = [BotCommand("start", "Відкрити карту")]
    await app.bot.set_my_commands(public_commands)
    await app.bot.set_my_commands(
        public_commands,
        scope=BotCommandScopeAllPrivateChats()
    )
    await app.bot.set_my_commands(
        public_commands,
        scope=BotCommandScopeAllGroupChats()
    )

    map_bot = app.bot

    init_bot_message_cleanup_db()

    map_runner = await start_map_server()

    create_background_task(bot_message_cleanup_worker(app))
    create_background_task(daily_scheduler(app))
    create_background_task(scheduled_posts_worker(app))
    create_background_task(expire_vacancy_buttons(app))
    create_background_task(cleanup_expired_map_requests(app))
    create_background_task(auto_save_pending_vacancy_markers(app))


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
        
# ================= ВІДНОВЛЕННЯ СЕРВЕРА КАРТИ =================

map_runner = None
map_bot = None
background_tasks = set()


def create_background_task(coro):
    task = asyncio.create_task(coro)
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)
    return task


async def start_map_server():
    init_map_db()
    download_map_geopackage()

    app = web.Application(
        middlewares=[map_cors_middleware],
        client_max_size=40 * 1024 * 1024
    )

    # Фоновий пошук запускає сервер карти; Telegram-обробник лише передає текст.
    app.router.add_post(
        "/api/background-map-search",
        background_map_search
    )
    app.router.add_route(
        "OPTIONS",
        "/api/background-map-search",
        map_options
    )

    # Облік кожного відкриття карти з підтвердженими даними Telegram.
    app.router.add_post("/api/map-visit", record_map_visit)
    app.router.add_route("OPTIONS", "/api/map-visit", map_options)

    # Пошук Geoapify через сервер: API-ключ не передається у браузер.
    app.router.add_post(
        "/api/geoapify-search",
        map_geoapify_search
    )
    app.router.add_route(
        "OPTIONS",
        "/api/geoapify-search",
        map_options
    )

    # Резервний адресний довідник Києва
    app.router.add_post(
        "/api/kyiv-dictionary-search",
        map_kyiv_dictionary_search
    )
    app.router.add_route(
        "OPTIONS",
        "/api/kyiv-dictionary-search",
        map_options
    )
    app.router.add_post(
        "/api/kyiv-dictionary-upload",
        upload_kyiv_dictionary
    )
    app.router.add_route(
        "OPTIONS",
        "/api/kyiv-dictionary-upload",
        map_options
    )

    # Журнал пошуку карти
    app.router.add_post(
        "/api/map-search-log",
        map_search_log
    )
    app.router.add_route(
        "OPTIONS",
        "/api/map-search-log",
        map_options
    )

    # Маркери вакансій
    app.router.add_get(
        "/api/markers",
        get_map_markers
    )
    app.router.add_post(
        "/api/markers",
        save_map_marker
    )
    app.router.add_route(
        "OPTIONS",
        "/api/markers",
        map_options
    )

    # Перевірка дозволу на додавання мітки
    app.router.add_post(
        "/api/map-request-access",
        check_map_request_access
    )
    app.router.add_route(
        "OPTIONS",
        "/api/map-request-access",
        map_options
    )

    # Адміністрування карти
    app.router.add_post(
        "/api/admin/unlock",
        admin_unlock
    )
    app.router.add_route(
        "OPTIONS",
        "/api/admin/unlock",
        map_options
    )

    app.router.add_post(
        "/api/admin/delete-marker",
        admin_delete_marker
    )
    app.router.add_route(
        "OPTIONS",
        "/api/admin/delete-marker",
        map_options
    )

    app.router.add_post(
        "/api/admin/move-marker",
        admin_move_marker
    )
    app.router.add_route(
        "OPTIONS",
        "/api/admin/move-marker",
        map_options
    )

    app.router.add_post(
        "/api/admin/create-marker",
        admin_create_manual_marker
    )
    app.router.add_route(
        "OPTIONS",
        "/api/admin/create-marker",
        map_options
    )

    app.router.add_post(
        "/api/admin/update-marker",
        admin_update_manual_marker
    )
    app.router.add_route(
        "OPTIONS",
        "/api/admin/update-marker",
        map_options
    )

    app.router.add_post(
        "/api/admin/attach-marker",
        admin_attach_manual_marker
    )
    app.router.add_route(
        "OPTIONS",
        "/api/admin/attach-marker",
        map_options
    )

    runner = web.AppRunner(app)
    await runner.setup()

    port = int(os.getenv("PORT", "8080"))

    site = web.TCPSite(
        runner,
        "0.0.0.0",
        port
    )

    await site.start()

    print(f"КАРТОПЛЯНИЙ СЕРВЕР ЗАПУСТИВСЯ НА ПОРТУ {port} ✅")

    return runner

# ================= ЗАПУСК КАРТИ =================

def main_menu_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💼 PartTimeJobHub — Київ 🟢", url="https://t.me/kiev_part_time_job")],
        [InlineKeyboardButton("📢 PartTimeJobHub — канал", url="https://t.me/robota_kiev_workk")],
        [InlineKeyboardButton("🏗 Будівельний простір — Київ 🟢", url="https://t.me/budivnytstvo_riznorobochi_kyiv")],
        [InlineKeyboardButton("🚫 Київ | Чат обговорення ЧС", url="https://t.me/kiev_shat")],
        [InlineKeyboardButton("🌐 Сайт у Google — rab.kiev.ua", url="https://rab.kiev.ua")],
        [InlineKeyboardButton("📊 Статистика відвідуваності карти", callback_data="map_stats:refresh")]
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not chat:
        return

    sent = await context.bot.send_message(
        chat_id=chat.id,
        text=(
            "👋 Вітаємо у <b>PartTimeJobHub</b>!\n\n"
            "Корисні ресурси для роботи, спілкування та новин Києва.\n"
            "Оберіть потрібний розділ нижче 👇"
        ),
        reply_markup=main_menu_keyboard(),
        parse_mode="HTML",
        disable_web_page_preview=True
    )
    if chat.type == "private":
        context.user_data["home_announcement_message_id"] = sent.message_id


async def main_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.data == "main_menu:home":
        await query.edit_message_text(
            text=(
                "👋 Вітаємо у <b>PartTimeJobHub</b>!\n\n"
                "Корисні ресурси для роботи, спілкування та новин Києва.\n"
                "Оберіть потрібний розділ нижче 👇"
            ),
            reply_markup=main_menu_keyboard(),
            parse_mode="HTML",
            disable_web_page_preview=True
        )
        await query.answer()



async def home_screen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Вихід з адмінрежиму та повернення на головний екран карти."""
    await finish_admin_mode(update, context)
    
# ================= КЕРУВАННЯ ПУБЛІКАЦІЯМИ =================

OWNER_ID = int(os.getenv("MAP_ADMIN_USER_ID", "0"))


# ================= АВТОРИЗАЦІЯ ЧЕРЕЗ TELEGRAM =================

async def delete_admin_input(message):
    """Видаляє повідомлення адміністратора після обробки, не зачіпаючи публікації."""
    try:
        await message.delete()
    except Exception:
        pass


def admin_home_text():
    return (
        "✅ Авторизація успішна!\n\n"
        "Доступні команди:\n\n"
        "/post — створити публікацію\n"
        "/publish — опублікувати оголошення в каналі\n"
        "/chat_off — закрити групу для публікацій\n"
        "/chat_on — відкрити групу для публікацій\n"
        "/home — головний екран (вихід з адмінки)"
    )


def admin_home_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🗓 Заплановані публікації", callback_data="scheduled_posts:list")],
        [InlineKeyboardButton("♻️ Збережені публікації", callback_data="post_templates:list")],
        [InlineKeyboardButton("📊 Статистика", callback_data="map_stats:refresh")]
    ])


async def admin_home_reply(message, context):
    await admin_status_reply(
        message, context, admin_home_text(),
        reply_markup=admin_home_markup()
    )


async def admin_home_query(query, context):
    if query.message:
        context.user_data["admin_status_message_id"] = query.message.message_id
    await safe_admin_query_edit(
        query, admin_home_text(), reply_markup=admin_home_markup()
    )


async def delete_admin_preview_messages(bot, chat_id, context):
    """Видаляє лише окремі повідомлення попереднього перегляду в приватному чаті."""
    message_ids = context.user_data.pop("admin_service_message_ids", [])
    for message_id in dict.fromkeys(message_ids):
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception as error:
            print("ADMIN PREVIEW CLEANUP ERROR:", message_id, repr(error), flush=True)


async def finish_admin_mode(update, context):
    """Завершує адмінрежим, очищає його службові повідомлення та запускає /start."""
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat or chat.type != "private":
        return

    await delete_admin_preview_messages(context.bot, chat.id, context)

    status_message_id = context.user_data.pop("admin_status_message_id", None)
    if status_message_id:
        try:
            await context.bot.delete_message(chat_id=chat.id, message_id=status_message_id)
        except Exception as error:
            print("ADMIN STATUS CLEANUP ERROR:", repr(error), flush=True)

    # Видаляємо саме команду користувача, але не чіпаємо callback-повідомлення.
    if update.message:
        await delete_admin_input(update.message)

    admin_sessions.discard(user.id)
    admin_password_wait.discard(user.id)

    # Після виходу з адмінки прибираємо адмінські команди з меню / цього чату.
    try:
        await context.bot.set_my_commands(
            [BotCommand("start", "Відкрити карту")],
            scope=BotCommandScopeChat(chat_id=user.id)
        )
    except Exception as error:
        print("ADMIN COMMAND MENU RESET ERROR:", repr(error), flush=True)

    for key in (
        "waiting_for_publication", "waiting_for_schedule_time",
        "waiting_for_multi_times", "waiting_for_week_times",
        "scheduled_geo_waiting", "scheduled_geo_post_id",
        "post_draft", "post_target_chat_id", "post_selected_dates",
        "post_multi_count", "post_schedule_date", "post_week_start",
        "post_week_count"
    ):
        context.user_data.pop(key, None)

    # /start зараз відкриває карту. Залишаємо цю поведінку без змін.
    await start(update, context)


def track_admin_service_message(context, message):
    if message:
        context.user_data.setdefault("admin_service_message_ids", []).append(message.message_id)


async def admin_status_reply(message, context, text, **kwargs):
    """Оновлює одне службове повідомлення адміна замість засмічення приватного чату."""
    chat_id = message.chat_id
    previous_id = context.user_data.get("admin_status_message_id")

    if previous_id:
        try:
            kwargs.setdefault("reply_markup", None)
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=previous_id,
                text=text,
                **kwargs
            )
            return
        except BadRequest as error:
            if "Message is not modified" in str(error):
                return
            print("ADMIN STATUS EDIT ERROR:", repr(error), flush=True)
            try:
                await context.bot.delete_message(chat_id=chat_id, message_id=previous_id)
            except Exception:
                pass
        except NetworkError as error:
            print("ADMIN STATUS NETWORK ERROR:", repr(error), flush=True)
            return
        except Exception as error:
            print("ADMIN STATUS EDIT ERROR:", repr(error), flush=True)
            return

    try:
        sent = await context.bot.send_message(
            chat_id=chat_id,
            text=text,
            **kwargs
        )
        context.user_data["admin_status_message_id"] = sent.message_id
    except NetworkError as error:
        print("ADMIN STATUS SEND NETWORK ERROR:", repr(error), flush=True)
    except Exception as error:
        print("ADMIN STATUS SEND ERROR:", repr(error), flush=True)


async def safe_admin_query_edit(query, text, **kwargs):
    """Ігнорує повторне встановлення того самого тексту та тимчасові збої Telegram."""
    try:
        await query.edit_message_text(text, **kwargs)
    except BadRequest as error:
        if "Message is not modified" not in str(error):
            print("ADMIN CALLBACK EDIT ERROR:", repr(error), flush=True)
    except NetworkError as error:
        print("ADMIN CALLBACK NETWORK ERROR:", repr(error), flush=True)




async def admin_login(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /admin доступна кожному в приватному чаті.
    # Команда лише вмикає очікування пароля — жодного запиту текстом не надсилаємо.
    if not update.effective_chat or update.effective_chat.type != "private":
        return

    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return

    admin_sessions.discard(user.id)
    admin_password_wait.add(user.id)
    await delete_admin_input(message)
    print(f"ADMIN PASSWORD WAITING: user_id={user.id}", flush=True)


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
        await admin_status_reply(message, context,
            "❌ Пароль адміністратора не налаштований у Railway."
        )
        return

    if not hmac.compare_digest(entered_password, saved_password):
        await admin_status_reply(message, context,
            "❌ Неправильний пароль. Напишіть /admin для повторної спроби."
        )
        return

    # Перед показом адмінпанелі прибираємо попередній екран карти,
    # старі службові повідомлення та попереднє меню, якщо воно було.
    await delete_admin_preview_messages(context.bot, message.chat_id, context)

    previous_status_id = context.user_data.pop("admin_status_message_id", None)
    if previous_status_id:
        try:
            await context.bot.delete_message(
                chat_id=message.chat_id,
                message_id=previous_status_id
            )
        except Exception:
            pass

    previous_home_id = context.user_data.pop("home_announcement_message_id", None)
    if previous_home_id:
        try:
            await context.bot.delete_message(
                chat_id=message.chat_id,
                message_id=previous_home_id
            )
        except Exception:
            pass

    admin_sessions.add(user.id)

    # Команда /home відображається лише в меню команд цього адміністратора.
    try:
        await context.bot.set_my_commands(
            [
                BotCommand("home", "Головний екран — вихід з адмінки"),
                BotCommand("post", "Створити публікацію"),
                BotCommand("publish", "Опублікувати оголошення в каналі"),
                BotCommand("chat_off", "Закрити групу для публікацій"),
                BotCommand("chat_on", "Відкрити групу для публікацій"),
            ],
            scope=BotCommandScopeChat(chat_id=user.id)
        )
    except Exception as error:
        print("ADMIN COMMAND MENU ERROR:", repr(error), flush=True)

    await admin_home_reply(message, context)
    
# ================= АВТОРИЗАЦІЯ АДМІНІСТРАТОРА =================

admin_sessions = set()
admin_password_wait = set()


async def rozmistyty(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if (
        update.effective_chat.type != "private"
        or not user
        or user.id not in admin_sessions
    ):
        return

    context.user_data["waiting_for_publication"] = True
    context.user_data.pop("post_draft", None)
    await delete_admin_input(update.effective_message)

    await admin_status_reply(update.effective_message, context,
        "📝 КОНСТРУКТОР ПОСТІВ\n\n"
        "Надішли текст або фото з підписом. Команди додавай прямо в текст.\n\n"
        "КОМАНДИ (натисни на команду, щоб скопіювати):\n"
        "<pre>\\button map</pre> — кнопка відкриття карти.\n"
        "<pre>\\button user 5273581390</pre> — кнопка профілю користувача.\n"
        "<pre>\\link Дотримуйтеся правил та бережіть себе. Дякуємо за ваш внесок у розвиток PartTimeJobHub (https://t.me/kiev_part_time_job)</pre> — приховане посилання.\n"
        "У публікації URL не буде видно — клікабельним стане все речення.\n\n"
        "ПРИКЛАД ГОТОВОГО ПОСТА:\n"
        "<pre>"
        + "Вітаємо у PartTimeJobHub!\n\n"
        + "Тут ви знайдете актуальні вакансії та підробітки у Києві.\n\n"
        + r"\button map" + "\n"
        + r"\button user 5273581390" + "\n"
        + r"\link Дотримуйтеся правил та бережіть себе. Дякуємо за ваш внесок у розвиток PartTimeJobHub (https://t.me/kiev_part_time_job)"
        + "</pre>\n"
        "Надішли текст або фото — далі обереш чат чи канал і час публікації.\n"
        "Скасувати: /cancel",
        parse_mode="HTML"
    )


async def cancel_publication(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if (
        update.effective_chat.type != "private"
        or not update.effective_user
        or update.effective_user.id not in admin_sessions
    ):
        return

    context.user_data["waiting_for_publication"] = False
    context.user_data.pop("post_draft", None)
    await delete_admin_input(update.effective_message)
    await finish_admin_mode(update, context)


def preserve_custom_emoji_as_html(text, entities):
    """Перетворює Telegram custom_emoji entities на HTML-теги, сумісні з Bot API."""
    if not text or not entities:
        return text, {}

    def utf16_index(value, offset):
        units = 0
        for index, char in enumerate(value):
            next_units = units + len(char.encode("utf-16-le")) // 2
            if next_units > offset:
                return index
            if next_units == offset:
                return index + 1
            units = next_units
        return len(value)

    replacements = {}
    spans = []
    for entity in entities:
        if getattr(entity, "type", None) != "custom_emoji":
            continue
        emoji_id = getattr(entity, "custom_emoji_id", None)
        if not emoji_id:
            continue
        start = utf16_index(text, entity.offset)
        end = utf16_index(text, entity.offset + entity.length)
        if start >= end:
            continue
        spans.append((start, end, str(emoji_id)))

    result = text
    for index, (start, end, emoji_id) in enumerate(sorted(spans, reverse=True)):
        token = "TG_CUSTOM_EMOJI_TOKEN_{}X".format(index)
        emoji_text = text[start:end]
        replacements[token] = (
            '<tg-emoji emoji-id="{}">{}</tg-emoji>'.format(
                html.escape(emoji_id, quote=True),
                html.escape(emoji_text)
            )
        )
        result = result[:start] + token + result[end:]

    return result, replacements


async def receive_publication(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    user = update.effective_user

    if (
        not message
        or update.effective_chat.type != "private"
        or not user
        or user.id not in admin_sessions
    ):
        return
    if context.user_data.get("scheduled_geo_waiting"):
        address = (message.text or "").strip()
        if not address:
            await admin_status_reply(message, context, "Надішли адресу звичайним текстом.")
            return
        series_created_at = context.user_data.get("scheduled_geo_waiting")
        post_id = context.user_data.get("scheduled_geo_post_id")
        await delete_admin_input(message)
        request_id = "schedgeo_" + secrets.token_urlsafe(10)
        now = datetime.utcnow()
        try:
            with sqlite3.connect(MAP_DB) as db:
                db.execute("""
                    INSERT INTO pending_map_requests
                    (request_id, user_id, chat_id, message_id, text, expires_at,
                     button_message_id, message_timestamp, search_address)
                    VALUES (?, ?, ?, 0, ?, ?, NULL, ?, ?)
                """, (request_id, user.id, CHAT_ID, address,
                      (now + timedelta(minutes=10)).isoformat(), now.timestamp(), address))
            await admin_status_reply(message, context, "🔎 Шукаю адресу на карті…")
            await resolve_pending_vacancy(request_id, address, CHAT_ID, 0)
            with sqlite3.connect(MAP_DB) as db:
                found = db.execute(
                    "SELECT latitude, longitude, label FROM pending_map_requests WHERE request_id = ?",
                    (request_id,)
                ).fetchone()
                if found and found[0] is not None and found[1] is not None:
                    db.execute("""
                        UPDATE scheduled_posts
                        SET geo_address = ?, geo_latitude = ?, geo_longitude = ?,
                            geo_label = ?, geo_user_id = ?
                        WHERE series_id = ?
                    """, (address, found[0], found[1], found[2] or address, user.id, series_created_at))
                    changed = db.execute("SELECT changes()").fetchone()[0]
                else:
                    changed = 0
                db.execute("DELETE FROM pending_map_requests WHERE request_id = ?", (request_id,))
            context.user_data.pop("scheduled_geo_waiting", None)
            context.user_data.pop("scheduled_geo_post_id", None)
            if changed:
                await admin_status_reply(message, context,
                    f"✅ Адресу знайдено: {found[2] or address}\nЗастосовано до {changed} запланованих публікацій цієї папки.",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("✏️ Змінити вулицю", callback_data=f"scheduled_posts:geo_set:{post_id}")],
                        [InlineKeyboardButton("🗑 Прибрати геолокацію", callback_data=f"scheduled_posts:geo_remove:{post_id}")],
                        [InlineKeyboardButton("⬅️ До запланованих публікацій", callback_data="scheduled_posts:list")]
                    ]))
            else:
                await admin_status_reply(message, context,
                    "❌ Не вдалося знайти точні координати цієї адреси. Геолокацію не встановлено, кнопка карти не додаватиметься.",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("📍 Ввести адресу ще раз", callback_data=f"scheduled_posts:geo_set:{post_id}")],
                        [InlineKeyboardButton("⬅️ До запланованих публікацій", callback_data="scheduled_posts:list")]
                    ]))
        except Exception as error:
            print("SCHEDULED GEO SEARCH ERROR:", repr(error), flush=True)
            context.user_data.pop("scheduled_geo_waiting", None)
            context.user_data.pop("scheduled_geo_post_id", None)
            await admin_status_reply(message, context, "❌ Помилка пошуку адреси. Геолокацію не змінено.")
        return

    await delete_admin_input(message)

    if context.user_data.get("waiting_for_multi_times"):
        value = (message.text or "").strip()
        count = int(context.user_data.get("post_multi_count") or 0)
        times = re.findall(r"(?:[01]?\d|2[0-3]):[0-5]\d", value)
        remainder = re.sub(r"(?:[01]?\d|2[0-3]):[0-5]\d", "", value)
        if re.sub(r"[,;\s-]", "", remainder):
            await admin_status_reply(message, context, "Розділяй години комою, дефісом або пробілом. Наприклад: 09:00 - 14:00.")
            return
        if count not in (1, 2, 3) or len(times) != count:
            await admin_status_reply(message, context, 
                f"Введи рівно {count} час(и). Наприклад: "
                + ("09:00 - 14:00" if count == 2 else "09:00")
            )
            return
        if len(set(times)) != len(times):
            await admin_status_reply(message, context, "Часи мають бути різними.")
            return

        target_chat_id = context.user_data.get("post_target_chat_id")
        draft = context.user_data.get("post_draft")
        selected_dates = sorted(set(context.user_data.get("post_selected_dates", [])))
        if not target_chat_id or not draft or not selected_dates:
            context.user_data["waiting_for_multi_times"] = False
            await admin_status_reply(message, context, "Не знайдено чернетку або вибрані дати. Почни з /post.")
            return

        now_kyiv = datetime.now(KYIV_TZ)
        schedule_rows = []
        try:
            for day_key in selected_dates:
                selected_date = datetime.strptime(day_key, "%Y-%m-%d").date()
                for clock in times:
                    scheduled_at = datetime.strptime(
                        day_key + " " + clock, "%Y-%m-%d %H:%M"
                    ).replace(tzinfo=KYIV_TZ)
                    if scheduled_at <= now_kyiv:
                        await admin_status_reply(message, context, 
                            f"❌ {selected_date.strftime('%d.%m.%Y')} о {clock} — цей час уже минув. "
                            "Зміни години або прибери цю дату з календаря."
                        )
                        return
                    schedule_rows.append((
                        target_chat_id,
                        scheduled_at.isoformat(),
                        json.dumps(draft, ensure_ascii=False),
                        now_kyiv.isoformat()
                    ))

            with sqlite3.connect(MAP_DB) as db:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS scheduled_posts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        target_chat_id INTEGER NOT NULL,
                        scheduled_at TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                """)
                conflicts = []
                for target_id, scheduled_iso, _, _ in schedule_rows:
                    if db.execute(
                        "SELECT 1 FROM scheduled_posts WHERE target_chat_id = ? AND scheduled_at = ? LIMIT 1",
                        (target_id, scheduled_iso)
                    ).fetchone():
                        conflicts.append(scheduled_iso)
                if conflicts:
                    first = datetime.fromisoformat(conflicts[0]).astimezone(KYIV_TZ)
                    await admin_status_reply(message, context, 
                        f"❌ На {first.strftime('%d.%m.%Y о %H:%M')} у цьому місці вже є публікація. "
                        "Нічого не додано. Зміни години або скасуй конфліктну публікацію."
                    )
                    return
                db.executemany(
                    "INSERT INTO scheduled_posts (target_chat_id, scheduled_at, payload_json, created_at) VALUES (?, ?, ?, ?)",
                    schedule_rows
                )

            destination = "чат" if target_chat_id == CHAT_ID else "канал"
            dates_label = ", ".join(
                datetime.strptime(item, "%Y-%m-%d").strftime("%d.%m")
                for item in selected_dates
            )
            for key in (
                "waiting_for_multi_times", "post_draft", "post_target_chat_id",
                "post_selected_dates", "post_multi_count", "post_schedule_date",
                "waiting_for_schedule_time", "waiting_for_week_times",
                "post_week_start", "post_week_count"
            ):
                context.user_data.pop(key, None)

            await admin_status_reply(message, context, 
                f"✅ Розклад збережено!\n"
                f"📅 Дати: {dates_label}\n"
                f"📌 Публікацій на добу: {count} (усього {len(schedule_rows)})\n"
                f"🕒 Години: {' - '.join(times)}\n"
                f"📍 Місце: {destination}\n"
                "Усі години — київські. Скасування доступне в запланованих публікаціях."
            )
            await admin_home_reply(message, context)
        except Exception as error:
            print("MULTI-DATE SCHEDULE SAVE ERROR:", repr(error), flush=True)
            await admin_status_reply(message, context, "❌ Не вдалося зберегти розклад. Перевір помилку в логах.")
        return

    if context.user_data.get("waiting_for_week_times"):
        value = (message.text or "").strip()
        count = int(context.user_data.get("post_week_count") or 0)
        times = [part.strip() for part in re.split(r"[,;\s]+", value) if part.strip()]
        if count not in (1, 2, 3) or len(times) != count:
            await admin_status_reply(message, context, 
                f"Введи рівно {count} час(и) через кому. Наприклад: "
                + ("10:00, 18:00" if count == 2 else "10:00")
            )
            return
        if any(not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", item) for item in times):
            await admin_status_reply(message, context, "Неправильний формат. Приклад: 10:00, 18:00.")
            return
        if len(set(times)) != len(times):
            await admin_status_reply(message, context, "Часи мають бути різними. Наприклад: 10:00, 18:00.")
            return

        target_chat_id = context.user_data.get("post_target_chat_id")
        draft = context.user_data.get("post_draft")
        week_start = context.user_data.get("post_week_start")
        if not target_chat_id or not draft or not week_start:
            context.user_data["waiting_for_week_times"] = False
            await admin_status_reply(message, context, "Чернетку або початкову дату не знайдено. Почни заново командою /post.")
            return

        try:
            start_date = datetime.strptime(week_start, "%Y-%m-%d").date()
            now_kyiv = datetime.now(KYIV_TZ)
            schedule_rows = []
            for offset in range(7):
                current_date = start_date + timedelta(days=offset)
                for clock in times:
                    scheduled_at = datetime.strptime(
                        current_date.isoformat() + " " + clock, "%Y-%m-%d %H:%M"
                    ).replace(tzinfo=KYIV_TZ)
                    if scheduled_at <= now_kyiv:
                        await admin_status_reply(message, context, 
                            f"❌ Час {current_date.strftime('%d.%m')} о {clock} уже минув. "
                            "Вибери інші години або початкову дату."
                        )
                        return
                    schedule_rows.append((
                        target_chat_id,
                        scheduled_at.isoformat(),
                        json.dumps(draft, ensure_ascii=False),
                        now_kyiv.isoformat()
                    ))

            with sqlite3.connect(MAP_DB) as db:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS scheduled_posts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        target_chat_id INTEGER NOT NULL,
                        scheduled_at TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                """)
                conflicts = []
                for target_id, scheduled_iso, _, _ in schedule_rows:
                    if db.execute(
                        "SELECT 1 FROM scheduled_posts WHERE target_chat_id = ? AND scheduled_at = ? LIMIT 1",
                        (target_id, scheduled_iso)
                    ).fetchone():
                        conflicts.append(scheduled_iso)
                if conflicts:
                    first_conflict = datetime.fromisoformat(conflicts[0]).astimezone(KYIV_TZ)
                    await admin_status_reply(message, context, 
                        f"❌ На {first_conflict.strftime('%d.%m.%Y о %H:%M')} у цьому місці "
                        "вже є публікація. Скасуй її або вибери інший час."
                    )
                    return
                db.executemany(
                    "INSERT INTO scheduled_posts (target_chat_id, scheduled_at, payload_json, created_at) VALUES (?, ?, ?, ?)",
                    schedule_rows
                )

            context.user_data["waiting_for_week_times"] = False
            context.user_data.pop("post_week_start", None)
            context.user_data.pop("post_week_count", None)
            destination = "чат" if target_chat_id == CHAT_ID else "канал"
            end_date = start_date + timedelta(days=6)
            await admin_status_reply(message, context, 
                f"✅ Тижневий розклад збережено!\n"
                f"📅 {start_date.strftime('%d.%m.%Y')} — {end_date.strftime('%d.%m.%Y')}\n"
                f"📌 {count} пости(ів) щодня, разом {len(schedule_rows)} публікацій\n"
                f"🕒 Час: {', '.join(times)}\n"
                f"📍 Місце: {destination}\n"
                "Усі години — за Києвом. Кожну публікацію можна скасувати в календарі."
            )
            calendar_text, calendar_markup = build_post_calendar(end_date.year, end_date.month)
            await admin_status_reply(message, context, calendar_text, reply_markup=calendar_markup)
        except Exception as error:
            print("WEEK SCHEDULE SAVE ERROR:", repr(error), flush=True)
            await admin_status_reply(message, context, "❌ Не вдалося зберегти тижневий розклад. Нічого не було підтверджено.")
        return

    if context.user_data.get("waiting_for_schedule_time"):
        value = (message.text or "").strip()
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
            await admin_status_reply(message, context, "Введи час у форматі ГГ:ХХ, наприклад 14:00.")
            return

        target_chat_id = context.user_data.get("post_target_chat_id")
        draft = context.user_data.get("post_draft")
        selected_date = context.user_data.get("post_schedule_date")
        if not target_chat_id or not draft or not selected_date:
            context.user_data["waiting_for_schedule_time"] = False
            await admin_status_reply(message, context, "Чернетку або дату не знайдено. Почни створення заново командою /post.")
            return

        try:
            scheduled_at = datetime.strptime(
                selected_date + " " + value, "%Y-%m-%d %H:%M"
            ).replace(tzinfo=KYIV_TZ)
            now_kyiv = datetime.now(KYIV_TZ)
            if scheduled_at <= now_kyiv:
                await admin_status_reply(message, context, "❌ Цей час уже минув. Вибери майбутній час за Києвом.")
                return

            with sqlite3.connect(MAP_DB) as db:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS scheduled_posts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        target_chat_id INTEGER NOT NULL,
                        scheduled_at TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                """)
                db.execute(
                    "INSERT INTO scheduled_posts (target_chat_id, scheduled_at, payload_json, created_at) VALUES (?, ?, ?, ?)",
                    (target_chat_id, scheduled_at.isoformat(), json.dumps(draft, ensure_ascii=False), now_kyiv.isoformat())
                )

            context.user_data["waiting_for_schedule_time"] = False
            context.user_data.pop("post_schedule_date", None)
            destination = "чат" if target_chat_id == CHAT_ID else "канал"
            await admin_status_reply(message, context, 
                f"✅ Заплановано на {scheduled_at.strftime('%d.%m.%Y о %H:%M')} за київським часом у {destination}. Можеш вибрати ще один день у календарі."
            )
            calendar_text, calendar_markup = build_post_calendar(scheduled_at.year, scheduled_at.month)
            await admin_status_reply(message, context, calendar_text, reply_markup=calendar_markup)
        except Exception as error:
            print("SCHEDULE POST SAVE ERROR:", repr(error), flush=True)
            await admin_status_reply(message, context, "❌ Не вдалося зберегти розклад публікації.")
        return

    if not context.user_data.get("waiting_for_publication"):
        return

    raw_text = message.text if message.text is not None else (message.caption or "")
    photo_file_id = message.photo[-1].file_id if message.photo else None
    source_entities = message.entities if message.text is not None else message.caption_entities
    raw_text, custom_emoji_tags = preserve_custom_emoji_as_html(
        raw_text, source_entities
    )
    raw_text = raw_text.strip()

    if not raw_text and not photo_file_id:
        await admin_status_reply(message, context, "Надішли текст або фотографію з підписом.")
        return

    if len(raw_text) > (1024 if photo_file_id else 4096):
        await admin_status_reply(message, context, 
            "❌ Текст задовгий. Максимум: 1024 символи для підпису фото або 4096 для текстового поста."
        )
        return

    buttons = []
    result_text = raw_text

    # Команди кнопок видаляються з тексту та перетворюються на inline-кнопки.
    map_pattern = re.compile(r"(?im)^\s*\\button\s+map\s*$")
    if map_pattern.search(result_text):
        buttons.append(InlineKeyboardButton(
            "🗺 Відкрити карту",
            url="https://t.me/PartTimeJobHub_bot_bot?startapp"
        ))
        result_text = map_pattern.sub("", result_text)

    user_pattern = re.compile(r"(?im)^\s*\\button\s+user\s+(\d+)\s*$")
    user_ids = [int(value) for value in user_pattern.findall(result_text)]
    result_text = user_pattern.sub("", result_text)

    for target_user_id in user_ids:
        try:
            target_user = await context.bot.get_chat(target_user_id)
            display_name = " ".join(
                part for part in [target_user.first_name, target_user.last_name] if part
            ).strip() or (f"@{target_user.username}" if target_user.username else "Написати роботодавцю")
        except Exception as error:
            print("POST USER BUTTON LOOKUP ERROR:", target_user_id, repr(error))
            display_name = "Написати роботодавцю"

        buttons.append(InlineKeyboardButton(
            display_name[:64],
            url=f"tg://user?id={target_user_id}"
        ))

    # Формат: \link Текст речення (https://адреса)
    link_pattern = re.compile(
        r"\\link\s+(.+?)\s+\((https?://[^)\s]+)\)",
        re.IGNORECASE | re.DOTALL
    )

    def replace_hidden_link(match):
        link_text = match.group(1).strip()
        link_url = match.group(2).strip()
        return (
            f'<a href="{html.escape(link_url, quote=True)}">'
            f'{html.escape(link_text)}</a>'
        )

    # Спершу екрануємо звичайний текст, потім вставляємо безпечні HTML-посилання.
    pieces = []
    cursor = 0
    for match in link_pattern.finditer(result_text):
        pieces.append(html.escape(result_text[cursor:match.start()]))
        pieces.append(replace_hidden_link(match))
        cursor = match.end()
    pieces.append(html.escape(result_text[cursor:]))
    final_text = "".join(pieces).strip()
    final_text = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", final_text)
    # Повертаємо справжні custom-emoji теги вже після HTML-екранування,
    # щоб не перетворити їх на звичайний текст.
    for token, emoji_html in custom_emoji_tags.items():
        final_text = final_text.replace(token, emoji_html)

    if not re.sub(r"<[^>]+>", "", final_text).strip() and not photo_file_id:
        await admin_status_reply(message, context, "❌ Додай текст публікації.")
        return

    keyboard = InlineKeyboardMarkup([[button] for button in buttons]) if buttons else None
    context.user_data["post_draft"] = {
        "text": final_text,
        "photo_file_id": photo_file_id,
        "keyboard": [[{"text": b.text, "url": b.url}] for b in buttons],
    }

    # Зберігаємо повний готовий макет поста для повторного використання.
    try:
        with sqlite3.connect(MAP_DB) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS post_templates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            db.execute(
                "INSERT INTO post_templates (payload_json, created_at) VALUES (?, ?)",
                (json.dumps(context.user_data["post_draft"], ensure_ascii=False),
                 datetime.now(KYIV_TZ).isoformat())
            )
    except Exception as template_error:
        print("POST TEMPLATE SAVE ERROR:", repr(template_error), flush=True)

    choose_keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👥 Опублікувати в чаті", callback_data="post_target:chat"),
            InlineKeyboardButton("📢 Опублікувати в каналі", callback_data="post_target:channel"),
        ],
        [InlineKeyboardButton("❌ Скасувати", callback_data="post_target:cancel")]
    ])

    context.user_data["waiting_for_publication"] = False
    await admin_status_reply(message, context, 
        "👀 Чернетку підготовлено. Перевір текст і вибери місце публікації:",
        reply_markup=choose_keyboard
    )


async def post_target_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.message:
        context.user_data["admin_status_message_id"] = query.message.message_id
    user = query.from_user

    if (
        query.message.chat.type != "private"
        or user.id not in admin_sessions
    ):
        await query.answer("Немає доступу.", show_alert=True)
        return

    action = query.data.split(":", 1)[1]
    if action == "cancel":
        context.user_data.pop("post_draft", None)
        context.user_data.pop("post_target_chat_id", None)
        await query.answer("Створення публікації скасовано.")
        await finish_admin_mode(update, context)
        return

    if action in ("chat", "channel"):
        target_chat_id = CHAT_ID if action == "chat" else CHANNEL_ID
        context.user_data["post_target_chat_id"] = target_chat_id
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🚀 Опублікувати зараз", callback_data="post_when:now")],
            [InlineKeyboardButton("🗓 Календар на місяць", callback_data="post_when:calendar")],
            [InlineKeyboardButton("❌ Скасувати", callback_data="post_when:cancel")]
        ])
        destination = "чат" if action == "chat" else "канал"
        await query.edit_message_text(
            f"Куди: {destination}.\nКоли публікувати?",
            reply_markup=keyboard
        )
        await query.answer()
        return

    await query.answer("Невідома дія.", show_alert=True)


async def post_when_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.message:
        context.user_data["admin_status_message_id"] = query.message.message_id
    user = query.from_user

    if (
        query.message.chat.type != "private"
        or user.id not in admin_sessions
    ):
        await query.answer("Немає доступу.", show_alert=True)
        return

    action = query.data.split(":", 1)[1]
    if action == "cancel":
        context.user_data.pop("post_draft", None)
        context.user_data.pop("post_target_chat_id", None)
        context.user_data.pop("waiting_for_schedule_time", None)
        context.user_data.pop("waiting_for_week_times", None)
        context.user_data.pop("post_week_start", None)
        context.user_data.pop("post_week_count", None)
        await query.answer("Створення публікації скасовано.")
        await finish_admin_mode(update, context)
        return

    target_chat_id = context.user_data.get("post_target_chat_id")
    draft = context.user_data.get("post_draft")
    if not target_chat_id or not draft:
        await query.answer("Чернетку не знайдено. Почни з /post.", show_alert=True)
        return

    if action in ("tomorrow", "calendar"):
        now_kyiv = datetime.now(KYIV_TZ)
        context.user_data["post_selected_dates"] = []
        context.user_data.pop("post_multi_count", None)
        context.user_data["waiting_for_multi_times"] = False
        calendar_text, calendar_markup = build_post_calendar(now_kyiv.year, now_kyiv.month, [], None)
        await query.edit_message_text(calendar_text, reply_markup=calendar_markup)
        await query.answer()
        return

    try:
        await publish_post_draft(
            context.bot, target_chat_id, draft,
            delete_after_seconds=12 * 60 * 60
        )
        destination = "чаті" if target_chat_id == CHAT_ID else "каналі"
        context.user_data.pop("post_draft", None)
        context.user_data.pop("post_target_chat_id", None)
        await query.answer("Опубліковано")
        await finish_admin_mode(update, context)
    except Exception as error:
        print("PUBLICATION ERROR:", repr(error))
        await query.answer("Не вдалося опублікувати. Перевір права бота та формат тексту.", show_alert=True)


def build_post_calendar(year, month, selected_dates=None, selected_count=None):
    """Місячний календар із вибором кількох дат для пакетного планування."""
    selected_dates = set(selected_dates or [])
    with sqlite3.connect(MAP_DB) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS scheduled_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_chat_id INTEGER NOT NULL,
                scheduled_at TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                geo_address TEXT,
                geo_latitude REAL,
                geo_longitude REAL,
                geo_label TEXT,
                geo_user_id INTEGER
            )
        """)
        rows = db.execute("SELECT scheduled_at FROM scheduled_posts").fetchall()

    counts = {}
    for (raw_time,) in rows:
        try:
            value = datetime.fromisoformat(raw_time)
            if value.tzinfo is None:
                value = value.replace(tzinfo=KYIV_TZ)
            key = value.astimezone(KYIV_TZ).strftime("%Y-%m-%d")
            counts[key] = counts.get(key, 0) + 1
        except Exception:
            continue

    today = datetime.now(KYIV_TZ).date()
    month_names = {
        1:"СІЧЕНЬ",2:"ЛЮТИЙ",3:"БЕРЕЗЕНЬ",4:"КВІТЕНЬ",
        5:"ТРАВЕНЬ",6:"ЧЕРВЕНЬ",7:"ЛИПЕНЬ",8:"СЕРПЕНЬ",
        9:"ВЕРЕСЕНЬ",10:"ЖОВТЕНЬ",11:"ЛИСТОПАД",12:"ГРУДЕНЬ"
    }
    keyboard = [[
        InlineKeyboardButton(day, callback_data="post_calendar:noop")
        for day in ("Пн","Вт","Ср","Чт","Пт","Сб","Нд")
    ]]
    for week in calendar.monthcalendar(year, month):
        row = []
        for day in week:
            if not day:
                row.append(InlineKeyboardButton("·", callback_data="post_calendar:noop"))
                continue
            key = f"{year:04d}-{month:02d}-{day:02d}"
            count = counts.get(key, 0)
            if datetime(year, month, day).date() < today:
                label = "❌" + str(day)
                callback = "post_calendar:noop"
            else:
                label = str(day)
                if count:
                    label += f"·{count}"
                callback = f"post_calendar:day:{key}"
            row.append(InlineKeyboardButton(
                label,
                callback_data=callback,
                api_kwargs={"style": "primary"} if key in selected_dates and datetime(year, month, day).date() >= today else None
            ))
        keyboard.append(row)

    previous = datetime(year, month, 1) - timedelta(days=1)
    following = datetime(year, month, calendar.monthrange(year, month)[1]) + timedelta(days=1)
    keyboard.append([
        InlineKeyboardButton("◀️", callback_data=f"post_calendar:month:{previous.year}-{previous.month:02d}"),
        InlineKeyboardButton("▶️", callback_data=f"post_calendar:month:{following.year}-{following.month:02d}")
    ])
    keyboard.append([
        InlineKeyboardButton("1 на добу", callback_data="post_calendar:multi_count:1"),
        InlineKeyboardButton("2 на добу", callback_data="post_calendar:multi_count:2"),
        InlineKeyboardButton("3 на добу", callback_data="post_calendar:multi_count:3")
    ])
    keyboard.append([InlineKeyboardButton("❌ Скасувати публікацію", callback_data="post_calendar:cancel_publication")])
    keyboard.append([InlineKeyboardButton("✅ Завершити планування", callback_data="post_calendar:finish")])
    selected_label = ", ".join(
        datetime.strptime(item, "%Y-%m-%d").strftime("%d")
        for item in sorted(selected_dates)
    ) or "ще не вибрано"
    count_label = f"Обрано: {selected_count} публікації(й) на добу. " if selected_count else ""
    text_value = (
        f"🗓 ПЛАН ПУБЛІКАЦІЙ — {month_names[month]} {year}\n"
        "Натискай на дати, щоб вибрати або прибрати їх. Вибрані дні стають синіми.\n"
        f"Дати: {selected_label}\n"
        f"{count_label}"
        "Після вибору дат натисни кількість публікацій на добу."
    )
    return text_value, InlineKeyboardMarkup(keyboard)


def build_post_day_view(day_key):
    selected = datetime.strptime(day_key, "%Y-%m-%d").date()
    with sqlite3.connect(MAP_DB) as db:
        rows = db.execute(
            "SELECT id, target_chat_id, scheduled_at FROM scheduled_posts ORDER BY scheduled_at"
        ).fetchall()

    entries = []
    for post_id, target_chat_id, raw_time in rows:
        try:
            value = datetime.fromisoformat(raw_time)
            if value.tzinfo is None:
                value = value.replace(tzinfo=KYIV_TZ)
            value = value.astimezone(KYIV_TZ)
            if value.date() == selected:
                entries.append((post_id, target_chat_id, value))
        except Exception:
            continue
    entries.sort(key=lambda item: item[2])

    lines = [f"📅 {selected.strftime('%d.%m.%Y')}", f"Заплановано публікацій: {len(entries)}"]
    buttons = []
    for post_id, target_chat_id, value in entries:
        destination = "чат" if target_chat_id == CHAT_ID else "канал"
        lines.append(f"• {value.strftime('%H:%M')} — {destination} (№{post_id})")
        buttons.append([InlineKeyboardButton(
            f"❌ Скасувати {value.strftime('%H:%M')} №{post_id}",
            callback_data=f"post_calendar:cancel:{post_id}:{day_key}"
        )])
    if not entries:
        lines.append("На цей день публікацій ще немає.")
    buttons.append([InlineKeyboardButton(
        "➕ Додати одну публікацію на цей день",
        callback_data=f"post_calendar:add:{day_key}"
    )])
    buttons.append([InlineKeyboardButton(
        "📆 Запланувати на 7 днів від цієї дати",
        callback_data=f"post_calendar:week:{day_key}"
    )])
    buttons.append([InlineKeyboardButton(
        "⬅️ До календаря",
        callback_data=f"post_calendar:month:{selected.year}-{selected.month:02d}"
    )])
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


async def post_calendar_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.message:
        context.user_data["admin_status_message_id"] = query.message.message_id
    user = query.from_user
    if query.message.chat.type != "private" or not user or user.id not in admin_sessions:
        await query.answer("Немає доступу.", show_alert=True)
        return

    parts = query.data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    if action == "noop":
        await query.answer()
        return
    if action == "month":
        year, month = map(int, parts[2].split("-"))
        text_value, markup = build_post_calendar(
            year, month,
            context.user_data.get("post_selected_dates", []),
            context.user_data.get("post_multi_count")
        )
        await safe_admin_query_edit(query, text_value, reply_markup=markup)
        await query.answer()
        return
    if action == "day":
        day_key = parts[2]
        selected = set(context.user_data.get("post_selected_dates", []))
        selected_date = datetime.strptime(day_key, "%Y-%m-%d").date()
        if selected_date < datetime.now(KYIV_TZ).date():
            await query.answer("Минулі дати вибирати не можна.", show_alert=True)
            return
        if day_key in selected:
            selected.remove(day_key)
        else:
            selected.add(day_key)
        context.user_data["post_selected_dates"] = sorted(selected)
        shown = datetime.strptime(day_key, "%Y-%m-%d")
        text_value, markup = build_post_calendar(
            shown.year, shown.month,
            context.user_data["post_selected_dates"],
            context.user_data.get("post_multi_count")
        )
        await safe_admin_query_edit(query, text_value, reply_markup=markup)
        await query.answer("Дату вибрано." if day_key in selected else "Вибір дати скасовано.")
        return
    if action == "multi_count":
        count = int(parts[2])
        selected_dates = sorted(set(context.user_data.get("post_selected_dates", [])))
        if count not in (1, 2, 3):
            await query.answer("Можна вибрати 1, 2 або 3 публікації на добу.", show_alert=True)
            return
        if not selected_dates:
            await query.answer("Спочатку вибери дати в календарі.", show_alert=True)
            return
        if not context.user_data.get("post_draft") or not context.user_data.get("post_target_chat_id"):
            await query.answer("Спочатку створи публікацію через /post.", show_alert=True)
            return
        context.user_data["post_multi_count"] = count
        context.user_data["post_selected_hours"] = []
        context.user_data["waiting_for_multi_times"] = False
        hour_buttons = []
        for hour in range(24):
            clock = f"{hour:02d}:00"
            hour_buttons.append(InlineKeyboardButton(
                clock,
                callback_data=f"post_calendar:multi_time:{hour:02d}",
                api_kwargs={"style": "primary"} if clock in context.user_data["post_selected_hours"] else None
            ))
        keyboard = [hour_buttons[index:index + 4] for index in range(0, 24, 4)]
        keyboard.append([InlineKeyboardButton(
            f"✅ Підтвердити ({len(context.user_data['post_selected_hours'])}/{count})",
            callback_data="post_calendar:multi_confirm"
        )])
        keyboard.append([InlineKeyboardButton(
            "⬅️ Назад до календаря",
            callback_data="post_calendar:multi_back"
        )])
        await safe_admin_query_edit(query, 
            f"🕒 Обери {count} години публікацій на добу.\\n"
            f"Днів вибрано: {len(selected_dates)}.\\n"
            "Натисни потрібні години від 00:00 до 23:00, потім підтверди.",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        await query.answer()
        return
    if action == "multi_time":
        hour = int(parts[2])
        if not 0 <= hour <= 23:
            await query.answer("Неправильна година.", show_alert=True)
            return
        count = int(context.user_data.get("post_multi_count") or 0)
        selected_hours = set(context.user_data.get("post_selected_hours", []))
        clock = f"{hour:02d}:00"
        if clock in selected_hours:
            selected_hours.remove(clock)
        elif len(selected_hours) < count:
            selected_hours.add(clock)
        else:
            await query.answer(f"Можна вибрати лише {count} години.", show_alert=True)
            return
        context.user_data["post_selected_hours"] = sorted(selected_hours)
        keyboard = []
        row = []
        for value in range(24):
            item = f"{value:02d}:00"
            row.append(InlineKeyboardButton(
                item,
                callback_data=f"post_calendar:multi_time:{value:02d}",
                api_kwargs={"style": "primary"} if item in selected_hours else None
            ))
            if len(row) == 4:
                keyboard.append(row)
                row = []
        if row:
            keyboard.append(row)
        keyboard.append([InlineKeyboardButton(
            f"✅ Підтвердити ({len(selected_hours)}/{count})",
            callback_data="post_calendar:multi_confirm"
        )])
        keyboard.append([InlineKeyboardButton(
            "⬅️ Назад до календаря",
            callback_data="post_calendar:multi_back"
        )])
        await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(keyboard))
        await query.answer(f"{clock}: " + ("вибрано" if clock in selected_hours else "скасовано"))
        return
    if action == "multi_back":
        context.user_data.pop("post_selected_hours", None)
        context.user_data.pop("post_multi_count", None)
        now_kyiv = datetime.now(KYIV_TZ)
        text_value, markup = build_post_calendar(
            now_kyiv.year, now_kyiv.month,
            context.user_data.get("post_selected_dates", []), None
        )
        await safe_admin_query_edit(query, text_value, reply_markup=markup)
        await query.answer()
        return
    if action == "multi_confirm":
        count = int(context.user_data.get("post_multi_count") or 0)
        selected_hours = sorted(set(context.user_data.get("post_selected_hours", [])))
        selected_dates = sorted(set(context.user_data.get("post_selected_dates", [])))
        target_chat_id = context.user_data.get("post_target_chat_id")
        draft = context.user_data.get("post_draft")
        if count not in (1, 2, 3) or len(selected_hours) != count:
            await query.answer(f"Вибери рівно {count} години.", show_alert=True)
            return
        if not selected_dates or not target_chat_id or not draft:
            await query.answer("Не знайдено дати або чернетку публікації.", show_alert=True)
            return

        now_kyiv = datetime.now(KYIV_TZ)
        schedule_rows = []
        for day_key in selected_dates:
            for clock in selected_hours:
                scheduled_at = datetime.strptime(
                    day_key + " " + clock, "%Y-%m-%d %H:%M"
                ).replace(tzinfo=KYIV_TZ)
                if scheduled_at <= now_kyiv:
                    await query.answer(
                        f"Час {clock} на {datetime.strptime(day_key, '%Y-%m-%d').strftime('%d.%m')} уже минув.",
                        show_alert=True
                    )
                    return
                schedule_rows.append((
                    target_chat_id, scheduled_at.isoformat(),
                    json.dumps(draft, ensure_ascii=False), now_kyiv.isoformat()
                ))
        try:
            with sqlite3.connect(MAP_DB) as db:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS scheduled_posts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        target_chat_id INTEGER NOT NULL,
                        scheduled_at TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                """)
                conflicts = [
                    scheduled_iso for target_id, scheduled_iso, _, _ in schedule_rows
                    if db.execute(
                        "SELECT 1 FROM scheduled_posts WHERE target_chat_id = ? AND scheduled_at = ? LIMIT 1",
                        (target_id, scheduled_iso)
                    ).fetchone()
                ]
                if conflicts:
                    first = datetime.fromisoformat(conflicts[0]).astimezone(KYIV_TZ)
                    await query.answer(
                        f"На {first.strftime('%d.%m о %H:%M')} уже є публікація. Нічого не додано.",
                        show_alert=True
                    )
                    return
                db.executemany(
                    "INSERT INTO scheduled_posts (target_chat_id, scheduled_at, payload_json, created_at) VALUES (?, ?, ?, ?)",
                    schedule_rows
                )

            destination = "чат" if target_chat_id == CHAT_ID else "канал"
            dates_label = ", ".join(
                datetime.strptime(item, "%Y-%m-%d").strftime("%d.%m")
                for item in selected_dates
            )
            for key in (
                "post_draft", "post_target_chat_id", "post_selected_dates",
                "post_multi_count", "post_selected_hours", "waiting_for_multi_times",
                "post_schedule_date", "waiting_for_schedule_time",
                "waiting_for_week_times", "post_week_start", "post_week_count"
            ):
                context.user_data.pop(key, None)
            await safe_admin_query_edit(query, 
                f"✅ Розклад збережено!\\n"
                f"📅 Дати: {dates_label}\\n"
                f"📌 Публікацій на добу: {count} (усього {len(schedule_rows)})\\n"
                f"🕒 Години: {', '.join(selected_hours)}\\n"
                f"📍 Місце: {destination}\\n"
                "Усі години — за Києвом."
            )
            await query.answer("Розклад збережено.")
            # Збереження розкладу завершує роботу з оголошенням:
            # виходимо з адмінрежиму та автоматично показуємо карту як після /start.
            await finish_admin_mode(update, context)
        except Exception as error:
            print("MULTI-DATE BUTTON SCHEDULE ERROR:", repr(error), flush=True)
            await query.answer("Не вдалося зберегти розклад.", show_alert=True)
        return
    if action == "week":
        day_key = parts[2]
        if not context.user_data.get("post_draft") or not context.user_data.get("post_target_chat_id"):
            await query.answer("Спочатку створи чернетку через /post.", show_alert=True)
            return
        selected = datetime.strptime(day_key, "%Y-%m-%d").date()
        if selected < datetime.now(KYIV_TZ).date():
            await query.answer("Не можна починати розклад із минулої дати.", show_alert=True)
            return
        context.user_data["post_week_start"] = day_key
        buttons = [
            [InlineKeyboardButton("1 пост на добу", callback_data="post_calendar:week_count:1")],
            [InlineKeyboardButton("2 пости на добу", callback_data="post_calendar:week_count:2")],
            [InlineKeyboardButton("3 пости на добу", callback_data="post_calendar:week_count:3")],
            [InlineKeyboardButton("⬅️ Назад", callback_data=f"post_calendar:day:{day_key}")]
        ]
        await safe_admin_query_edit(query, 
            f"📆 Планування на 7 днів: {selected.strftime('%d.%m.%Y')} — "
            f"{(selected + timedelta(days=6)).strftime('%d.%m.%Y')}\n\n"
            "Скільки публікацій робити щодня?",
            reply_markup=InlineKeyboardMarkup(buttons)
        )
        await query.answer()
        return
    if action == "week_count":
        count = int(parts[2])
        if count not in (1, 2, 3):
            await query.answer("Непідтримувана кількість публікацій.", show_alert=True)
            return
        day_key = context.user_data.get("post_week_start")
        if not day_key or not context.user_data.get("post_draft") or not context.user_data.get("post_target_chat_id"):
            await query.answer("Почни планування через /post ще раз.", show_alert=True)
            return
        context.user_data["post_week_count"] = count
        context.user_data["waiting_for_week_times"] = True
        await safe_admin_query_edit(query, 
            f"🕒 Вкажи {count} час(и) публікацій щодня.\n"
            "Наприклад для двох постів: 10:00, 18:00\n"
            "Використовуй 24-годинний київський час. Часи розділяй комами."
        )
        await query.answer()
        return
    if action == "add":
        day_key = parts[2]
        if not context.user_data.get("post_draft") or not context.user_data.get("post_target_chat_id"):
            await query.answer("Спочатку створи чернетку через /post.", show_alert=True)
            return
        selected = datetime.strptime(day_key, "%Y-%m-%d").date()
        if selected < datetime.now(KYIV_TZ).date():
            await query.answer("Не можна планувати на минулу дату.", show_alert=True)
            return
        context.user_data["post_schedule_date"] = day_key
        context.user_data["waiting_for_schedule_time"] = True
        await safe_admin_query_edit(query, 
            f"🕒 Введи час для {selected.strftime('%d.%m.%Y')} у форматі ГГ:ХХ, наприклад 14:00.\n"
            "Час перевіряється за часовим поясом Europe/Kyiv."
        )
        await query.answer()
        return
    if action == "cancel":
        post_id = int(parts[2])
        day_key = parts[3]
        with sqlite3.connect(MAP_DB) as db:
            db.execute("DELETE FROM scheduled_posts WHERE id = ?", (post_id,))
        text_value, markup = build_post_day_view(day_key)
        await safe_admin_query_edit(query, text_value, reply_markup=markup)
        await query.answer("Публікацію скасовано.")
        return
    if action == "cancel_publication":
        # Скасовуємо лише поточний режим планування. Чернетку тексту
        # та вже збережені заплановані публікації не видаляємо.
        for key in (
            "post_selected_dates", "post_multi_count", "post_selected_hours",
            "waiting_for_multi_times", "post_schedule_date",
            "waiting_for_schedule_time", "waiting_for_week_times",
            "post_week_start", "post_week_count"
        ):
            context.user_data.pop(key, None)

        await admin_home_query(query, context)
        await query.answer("Повернуто до головного меню. Текст публікації збережено.")
        return
    if action == "finish":
        for key in (
            "post_selected_dates", "post_multi_count", "waiting_for_multi_times",
            "post_draft", "post_target_chat_id", "post_schedule_date",
            "waiting_for_schedule_time", "waiting_for_week_times",
            "post_week_start", "post_week_count"
        ):
            context.user_data.pop(key, None)
        await query.answer("Планування завершено.")
        await finish_admin_mode(update, context)
        return
    await query.answer("Невідома дія.", show_alert=True)


async def post_templates_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = query.from_user
    if not query.message or query.message.chat.type != "private" or not user or user.id not in admin_sessions:
        await query.answer("Спочатку пройди авторизацію командою /admin.", show_alert=True)
        return

    action = query.data.split(":", 1)[1]
    if action == "list":
        with sqlite3.connect(MAP_DB) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS post_templates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            rows = db.execute(
                "SELECT id, payload_json, created_at FROM post_templates ORDER BY id DESC LIMIT 30"
            ).fetchall()

        if not rows:
            await safe_admin_query_edit(
                query, "♻️ Збережених публікацій поки немає.\n\nСтвори пост через /post — його повний текст, фото та кнопки збережуться автоматично.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🏠 Головна", callback_data="scheduled_posts:home")]
                ])
            )
            await query.answer()
            return

        buttons = []
        lines = ["♻️ ЗБЕРЕЖЕНІ ПУБЛІКАЦІЇ", "", "Натисни на потрібну, щоб використати її знову."]
        for template_id, payload_json, created_at in rows:
            try:
                draft = json.loads(payload_json)
                plain = re.sub(r"</?a\\b[^>]*>", "", draft.get("text", ""), flags=re.IGNORECASE)
                plain = html.unescape(re.sub(r"<[^>]+>", "", plain)).strip()
                title = (plain.splitlines()[0] if plain else ("Публікація з фото" if draft.get("photo_file_id") else "Публікація"))
                title = title[:42]
            except Exception:
                title = "Збережена публікація"
            buttons.append([InlineKeyboardButton(f"♻️ {title}", callback_data=f"post_templates:use:{template_id}")])
        buttons.append([InlineKeyboardButton("🏠 Головна", callback_data="scheduled_posts:home")])
        await safe_admin_query_edit(query, "\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons))
        await query.answer()
        return

    if action.startswith("use:"):
        try:
            template_id = int(action.split(":", 1)[1])
            with sqlite3.connect(MAP_DB) as db:
                row = db.execute("SELECT payload_json FROM post_templates WHERE id = ?", (template_id,)).fetchone()
            if not row:
                await query.answer("Шаблон не знайдено.", show_alert=True)
                return
            draft = json.loads(row[0])
            context.user_data["post_draft"] = draft
            context.user_data["waiting_for_publication"] = False
            choose_keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("👥 Опублікувати в чаті", callback_data="post_target:chat"),
                    InlineKeyboardButton("📢 Опублікувати в каналі", callback_data="post_target:channel"),
                ],
                [InlineKeyboardButton("❌ Скасувати", callback_data="post_target:cancel")]
            ])
            await safe_admin_query_edit(
                query,
                "✅ Готову публікацію завантажено: текст, фото та кнопки збережені.\n\nОбери місце публікації:",
                reply_markup=choose_keyboard
            )
            await query.answer("Шаблон готовий до публікації.")
        except Exception as error:
            print("POST TEMPLATE LOAD ERROR:", repr(error), flush=True)
            await query.answer("Не вдалося завантажити шаблон.", show_alert=True)
        return

    await query.answer("Невідома дія.", show_alert=True)


async def scheduled_posts_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.message:
        context.user_data["admin_status_message_id"] = query.message.message_id
    user = query.from_user

    if (
        query.message.chat.type != "private"
        or not user
        or user.id not in admin_sessions
    ):
        await query.answer("Спочатку пройди авторизацію командою /admin.", show_alert=True)
        return

    action = query.data.split(":", 1)[1]

    if action == "home":
        await delete_admin_preview_messages(context.bot, user.id, context)
        await admin_home_query(query, context)
        await query.answer()
        return

    if action == "list":
        try:
            with sqlite3.connect(MAP_DB) as db:
                rows = db.execute(
                    "SELECT id, target_chat_id, scheduled_at FROM scheduled_posts ORDER BY scheduled_at"
                ).fetchall()

            if not rows:
                await safe_admin_query_edit(query,
                    "🗓 Запланованих публікацій поки немає.",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("↻ Оновити", callback_data="scheduled_posts:list")],
                        [InlineKeyboardButton("🏠 Головна", callback_data="scheduled_posts:home")]
                    ])
                )
                await query.answer()
                return

            buttons = []
            lines = ["🗓 ЗАПЛАНОВАНІ ПУБЛІКАЦІЇ", "", "Натисни на публікацію, щоб переглянути її або скасувати."]
            for number, (post_id, target_chat_id, scheduled_at) in enumerate(rows, start=1):
                when = datetime.fromisoformat(scheduled_at)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=KYIV_TZ)
                when = when.astimezone(KYIV_TZ)
                destination = "чат" if target_chat_id == CHAT_ID else "канал"
                lines.append(f"• №{number} — {when.strftime('%d/%m о %H:%M')} — {destination}")
                buttons.append([
                    InlineKeyboardButton(
                        f"📌 Публікація №{number} — {when.strftime('%d/%m о %H:%M')}",
                        callback_data=f"scheduled_posts:item:{post_id}"
                    )
                ])

            buttons.append([InlineKeyboardButton("↻ Оновити список", callback_data="scheduled_posts:list")])
            buttons.append([InlineKeyboardButton("🏠 Головна", callback_data="scheduled_posts:home")])
            await safe_admin_query_edit(query,
                "\n".join(lines),
                reply_markup=InlineKeyboardMarkup(buttons)
            )
            await query.answer()
        except Exception as error:
            print("SCHEDULED POSTS LIST ERROR:", repr(error), flush=True)
            await query.answer("Не вдалося завантажити заплановані тексти.", show_alert=True)
        return

    if action.startswith("geo_set:"):
        try:
            post_id = int(action.split(":", 1)[1])
            with sqlite3.connect(MAP_DB) as db:
                row = db.execute("SELECT series_id, geo_address FROM scheduled_posts WHERE id = ?", (post_id,)).fetchone()
            if not row:
                await query.answer("Публікацію вже прибрано з розкладу.", show_alert=True)
                return
            context.user_data["scheduled_geo_waiting"] = row[0]
            context.user_data["scheduled_geo_post_id"] = post_id
            await safe_admin_query_edit(
                query,
                "📍 Вкажіть вулицю або адресу. Я знайду координати через пошук карти й застосую адресу до всіх повторень цієї папки. Надішліть адресу одним повідомленням.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("✖️ Скасувати", callback_data="scheduled_posts:geo_cancel")
                ]])
            )
            await query.answer()
        except Exception as error:
            print("SCHEDULED GEO SETUP ERROR:", repr(error), flush=True)
            await query.answer("Не вдалося відкрити налаштування геолокації.", show_alert=True)
        return

    if action == "geo_cancel":
        context.user_data.pop("scheduled_geo_waiting", None)
        context.user_data.pop("scheduled_geo_post_id", None)
        await safe_admin_query_edit(query, "Встановлення геолокації скасовано.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🗓 Заплановані публікації", callback_data="scheduled_posts:list")]]))
        await query.answer()
        return

    if action.startswith("geo_remove:"):
        try:
            post_id = int(action.split(":", 1)[1])
            with sqlite3.connect(MAP_DB) as db:
                row = db.execute("SELECT series_id FROM scheduled_posts WHERE id = ?", (post_id,)).fetchone()
                if not row:
                    await query.answer("Папку не знайдено.", show_alert=True)
                    return
                db.execute("""
                    UPDATE scheduled_posts
                    SET geo_address = NULL, geo_latitude = NULL, geo_longitude = NULL,
                        geo_label = NULL, geo_user_id = NULL
                    WHERE series_id = ?
                """, (row[0],))
            await query.answer("Геолокацію прибрано для всієї папки.")
            await safe_admin_query_edit(query, "🗑 Геолокацію прибрано для всіх публікацій цієї папки.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("📍 Геолокація", callback_data=f"scheduled_posts:geo_set:{post_id}")],
                    [InlineKeyboardButton("⬅️ До запланованих публікацій", callback_data="scheduled_posts:list")],
                    [InlineKeyboardButton("🏠 Головна", callback_data="scheduled_posts:home")]
                ]))
        except Exception as error:
            print("SCHEDULED GEO REMOVE ERROR:", repr(error), flush=True)
            await query.answer("Не вдалося прибрати геолокацію.", show_alert=True)
        return

    if action.startswith("item:"):
        try:
            post_id = int(action.split(":", 1)[1])
            with sqlite3.connect(MAP_DB) as db:
                row = db.execute(
                    "SELECT target_chat_id, scheduled_at, created_at, geo_address FROM scheduled_posts WHERE id = ?",
                    (post_id,)
                ).fetchone()
            if not row:
                await query.answer("Цю публікацію вже скасовано або її немає в розкладі.", show_alert=True)
                return
            target_chat_id, scheduled_at, series_created_at, geo_address = row
            when = datetime.fromisoformat(scheduled_at)
            if when.tzinfo is None:
                when = when.replace(tzinfo=KYIV_TZ)
            when = when.astimezone(KYIV_TZ)
            destination = "чат" if target_chat_id == CHAT_ID else "канал"
            await safe_admin_query_edit(query, 
                f"📌 ЗАПЛАНОВАНА ПУБЛІКАЦІЯ №{post_id}\n\n"
                f"📅 Дата: {when.strftime('%d.%m.%Y')}\n"
                f"🕒 Час: {when.strftime('%H:%M')} (Київ)\n"
                f"📍 Місце: {destination}",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton(
                        "✏️ Змінити вулицю" if geo_address else "📍 Геолокація",
                        callback_data=f"scheduled_posts:geo_set:{post_id}"
                    )],
                    *([[InlineKeyboardButton("🗑 Прибрати геолокацію", callback_data=f"scheduled_posts:geo_remove:{post_id}")]] if geo_address else []),
                    [InlineKeyboardButton("👁 Переглянути пост", callback_data=f"scheduled_posts:preview:{post_id}")],
                    [InlineKeyboardButton("❌ Скасувати публікацію", callback_data=f"scheduled_posts:cancel:{post_id}")],
                    [InlineKeyboardButton("⬅️ До запланованих публікацій", callback_data="scheduled_posts:list")],
                    [InlineKeyboardButton("🏠 Головна", callback_data="scheduled_posts:home")]
                ])
            )
            await query.answer()
        except Exception as error:
            print("SCHEDULED POST ITEM ERROR:", repr(error), flush=True)
            await query.answer("Не вдалося відкрити публікацію.", show_alert=True)
        return

    if action.startswith("cancel:"):
        try:
            post_id = int(action.split(":", 1)[1])
            with sqlite3.connect(MAP_DB) as db:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS canceled_scheduled_posts (
                        id INTEGER PRIMARY KEY,
                        target_chat_id INTEGER NOT NULL,
                        scheduled_at TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        canceled_at TEXT NOT NULL
                    )
                """)
                db.execute("""
                    INSERT OR REPLACE INTO canceled_scheduled_posts
                    (id, target_chat_id, scheduled_at, payload_json, created_at, canceled_at)
                    SELECT id, target_chat_id, scheduled_at, payload_json, created_at, ?
                    FROM scheduled_posts WHERE id = ?
                """, (datetime.now(KYIV_TZ).isoformat(), post_id))
                cursor = db.execute("DELETE FROM scheduled_posts WHERE id = ?", (post_id,))
                deleted = cursor.rowcount
            if not deleted:
                await query.answer("Публікацію вже скасовано або її немає.", show_alert=True)
                return

            with sqlite3.connect(MAP_DB) as db:
                rows = db.execute(
                    "SELECT id, target_chat_id, scheduled_at FROM scheduled_posts ORDER BY scheduled_at"
                ).fetchall()
            if not rows:
                await safe_admin_query_edit(query, 
                    "✅ Публікацію скасовано.\n\n🗓 Запланованих публікацій більше немає.",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("↻ Оновити список", callback_data="scheduled_posts:list")],
                        [InlineKeyboardButton("🏠 Головна", callback_data="scheduled_posts:home")]
                    ])
                )
            else:
                buttons = []
                lines = ["✅ Публікацію скасовано.", "", "🗓 ЗАПЛАНОВАНІ ПУБЛІКАЦІЇ"]
                for number, (item_id, target_chat_id, scheduled_at) in enumerate(rows, start=1):
                    when = datetime.fromisoformat(scheduled_at)
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=KYIV_TZ)
                    when = when.astimezone(KYIV_TZ)
                    destination = "чат" if target_chat_id == CHAT_ID else "канал"
                    lines.append(f"• №{number} — {when.strftime('%d/%m о %H:%M')} — {destination}")
                    buttons.append([
                        InlineKeyboardButton(
                            f"📌 Публікація №{number} — {when.strftime('%d/%m о %H:%M')}",
                            callback_data=f"scheduled_posts:item:{item_id}"
                        )
                    ])
                buttons.append([InlineKeyboardButton("↻ Оновити список", callback_data="scheduled_posts:list")])
                buttons.append([InlineKeyboardButton("🏠 Головна", callback_data="scheduled_posts:home")])
                await safe_admin_query_edit(query, "\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons))
            await query.answer("Публікацію скасовано.")
        except Exception as error:
            print("SCHEDULED POST CANCEL ERROR:", repr(error), flush=True)
            await query.answer("Не вдалося скасувати публікацію.", show_alert=True)
        return

    if action.startswith("preview:"):
        try:
            post_id = int(action.split(":", 1)[1])
            with sqlite3.connect(MAP_DB) as db:
                row = db.execute(
                    "SELECT target_chat_id, scheduled_at, payload_json FROM scheduled_posts WHERE id = ?",
                    (post_id,)
                ).fetchone()

            if not row:
                await query.answer("Цю заплановану публікацію вже немає в списку.", show_alert=True)
                return

            target_chat_id, scheduled_at, payload_json = row
            when = datetime.fromisoformat(scheduled_at).astimezone(KYIV_TZ)
            destination = "чат" if target_chat_id == CHAT_ID else "канал"
            await query.answer("Надсилаю попередній перегляд…")
            header_message = await context.bot.send_message(
                chat_id=user.id,
                text=(
                    f"👁 ПЕРЕГЛЯД ЗАПЛАНОВАНОЇ ПУБЛІКАЦІЇ №{post_id}\n"
                    f"🗓 Дата й час: {when.strftime('%d.%m.%Y о %H:%M')} (Київ)\n"
                    f"📍 Місце публікації: {destination}\n\n"
                    "👇 Нижче показано сам пост — із текстом, фото та кнопками, "
                    "так, як його побачать у чаті."
                )
            )
            track_admin_service_message(context, header_message)
            draft = json.loads(payload_json)
            preview_warning = None
            try:
                preview_message = await publish_post_draft(context.bot, user.id, draft)
                track_admin_service_message(context, preview_message)
            except Exception as preview_error:
                print("SCHEDULED POST PREVIEW SEND ERROR:", repr(preview_error), flush=True)
                preview_warning = str(preview_error)[:700]

                # Якщо Telegram не прийняв фото або кнопки, показуємо хоча б текст поста.
                plain_text = re.sub(r"</?a\b[^>]*>", "", draft.get("text", ""), flags=re.IGNORECASE)
                plain_text = re.sub(r"<[^>]+>", "", plain_text)
                plain_text = html.unescape(plain_text).strip()
                if plain_text:
                    fallback_message = await context.bot.send_message(
                        chat_id=user.id,
                        text="⚠️ Не вдалося відобразити фото або кнопки. Текст публікації:\n\n" + plain_text,
                        disable_web_page_preview=True
                    )
                    track_admin_service_message(context, fallback_message)
                else:
                    fallback_message = await context.bot.send_message(
                        chat_id=user.id,
                        text="⚠️ Telegram не зміг показати попередній перегляд. Помилка: " + preview_warning
                    )
                    track_admin_service_message(context, fallback_message)
        except Exception as error:
            print("SCHEDULED POST PREVIEW ERROR:", repr(error), flush=True)
            try:
                error_message = await context.bot.send_message(
                    chat_id=user.id,
                    text=f"❌ Не вдалося показати заплановану публікацію №{post_id}: {str(error)[:700]}"
                )
                track_admin_service_message(context, error_message)
            except Exception:
                pass
            await query.answer("Не вдалося показати перегляд. Деталі надіслав у чат.", show_alert=True)


async def publish_post_draft(bot, target_chat_id, draft, delete_after_seconds=None, geo=None):
    keyboard_rows = [
        [InlineKeyboardButton(item["text"], url=item["url"]) for item in row]
        for row in draft.get("keyboard", [])
    ]
    keyboard = InlineKeyboardMarkup(keyboard_rows) if keyboard_rows else None

    if draft.get("photo_file_id"):
        sent_message = await bot.send_photo(
            chat_id=target_chat_id,
            photo=draft["photo_file_id"],
            caption=draft["text"] or None,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_notification=True
        )
    else:
        sent_message = await bot.send_message(
            chat_id=target_chat_id,
            text=draft["text"],
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_notification=True,
            disable_web_page_preview=True
        )

    if geo and sent_message and sent_message.chat and sent_message.chat.id in (CHAT_ID, CHANNEL_ID):
        try:
            created = datetime.utcnow()
            with sqlite3.connect(MAP_DB) as db:
                cursor = db.execute("""
                    INSERT INTO vacancy_markers
                    (user_id, chat_id, message_id, text, latitude, longitude,
                     label, created_at, expires_at, button_message_id, is_closed, is_manual)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, 0)
                """, (
                    int(geo.get("user_id") or 0), sent_message.chat.id,
                    sent_message.message_id,
                    (draft.get("text") or geo.get("address") or "Запланована публікація")[:3000],
                    float(geo["latitude"]), float(geo["longitude"]),
                    geo.get("label") or geo.get("address") or "Місце публікації",
                    created.isoformat(), (created + timedelta(hours=12)).isoformat()
                ))
                marker_id = cursor.lastrowid
            map_button = InlineKeyboardButton(
                "🗺 Переглянути на карті",
                url=f"https://t.me/PartTimeJobHub_bot_bot?startapp=marker_{marker_id}"
            )
            keyboard_rows.append([map_button])
            await bot.edit_message_reply_markup(
                chat_id=sent_message.chat.id, message_id=sent_message.message_id,
                reply_markup=InlineKeyboardMarkup(keyboard_rows)
            )
            print("SCHEDULED POST MAP MARKER CREATED:", {
                "message_id": sent_message.message_id, "marker_id": marker_id,
                "address": geo.get("address")
            }, flush=True)
        except Exception as geo_error:
            print("SCHEDULED POST GEO PUBLISH ERROR:", repr(geo_error), flush=True)

    if (
        delete_after_seconds
        and sent_message
        and sent_message.chat
        and sent_message.chat.id in (CHAT_ID, CHANNEL_ID)
    ):
        schedule_bot_message_deletion(
            sent_message.chat.id, sent_message.message_id, delete_after_seconds
        )
    return sent_message


async def scheduled_posts_worker(app):
    """Відновлює заплановані пости після перезапуску та публікує у визначений час."""
    with sqlite3.connect(MAP_DB) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS scheduled_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_chat_id INTEGER NOT NULL,
                scheduled_at TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                geo_address TEXT,
                geo_latitude REAL,
                geo_longitude REAL,
                geo_label TEXT,
                geo_user_id INTEGER
            )
        """)

    while True:
        try:
            now_kyiv = datetime.now(KYIV_TZ)
            with sqlite3.connect(MAP_DB) as db:
                rows = db.execute(
                    "SELECT id, target_chat_id, scheduled_at, payload_json, geo_address, geo_latitude, geo_longitude, geo_label, geo_user_id FROM scheduled_posts ORDER BY scheduled_at"
                ).fetchall()

            due_rows = []
            for row in rows:
                try:
                    stored_time = datetime.fromisoformat(row[2])
                    if stored_time.tzinfo is None:
                        stored_time = stored_time.replace(tzinfo=KYIV_TZ)
                    if stored_time.astimezone(KYIV_TZ) <= now_kyiv:
                        due_rows.append(row)
                except Exception as time_error:
                    print("SCHEDULED POST INVALID TIME:", row[0], repr(time_error), flush=True)

            for post_id, target_chat_id, scheduled_at, payload_json, geo_address, geo_latitude, geo_longitude, geo_label, geo_user_id in due_rows[:10]:
                try:
                    geo = None
                    if geo_address and geo_latitude is not None and geo_longitude is not None:
                        geo = {
                            "address": geo_address, "latitude": geo_latitude,
                            "longitude": geo_longitude, "label": geo_label,
                            "user_id": geo_user_id
                        }
                    await publish_post_draft(
                        app.bot, target_chat_id, json.loads(payload_json),
                        delete_after_seconds=12 * 60 * 60, geo=geo
                    )
                    with sqlite3.connect(MAP_DB) as db:
                        db.execute("DELETE FROM scheduled_posts WHERE id = ?", (post_id,))
                    print("SCHEDULED POST PUBLISHED:", post_id, target_chat_id, flush=True)
                except Exception as error:
                    print("SCHEDULED POST ERROR:", post_id, repr(error), flush=True)
                    # Не видаляємо запис: повторимо спробу на наступному циклі.
        except Exception as error:
            print("SCHEDULED POSTS WORKER ERROR:", repr(error), flush=True)

        await asyncio.sleep(10)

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

        await finish_admin_mode(update, context)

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

        await finish_admin_mode(update, context)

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

        await finish_admin_mode(update, context)

    except Exception as e:
        print(f"ПОМИЛКА ПУБЛІКАЦІЇ В КАНАЛ: {repr(e)}")

        await update.effective_message.reply_text(
            f"❌ Помилка публікації в канал: {e}"
        )

# ================= КІНЕЦЬ ПУБЛІКАЦІЇ =================

async def cleanup_admin_private_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Прибирає приватні повідомлення адміністратора після виконання команд."""
    message = update.effective_message
    user = update.effective_user
    if (
        message
        and update.effective_chat
        and update.effective_chat.type == "private"
        and user
        and user.id in admin_sessions
    ):
        await delete_admin_input(message)


# ================= ЗАПУСК =================

def main():
    app = (
        ApplicationBuilder()
        .bot(CleanupExtBot(TOKEN))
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
    app.add_handler(
        CommandHandler("home", home_screen)
    )

    # Команда входу в адміністративну панель
    app.add_handler(
        CommandHandler("admin", admin_login)
    )
    app.add_handler(
        CommandHandler("stats", show_map_stats)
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

    app.add_handler(
        CallbackQueryHandler(post_target_callback, pattern=r"^post_target:")
    )

    app.add_handler(
        CallbackQueryHandler(post_when_callback, pattern=r"^post_when:")
    )

    app.add_handler(
        CallbackQueryHandler(post_calendar_callback, pattern=r"^post_calendar:")
    )

    app.add_handler(
        CallbackQueryHandler(scheduled_posts_callback, pattern=r"^scheduled_posts:")
    )

    app.add_handler(
        CallbackQueryHandler(post_templates_callback, pattern=r"^post_templates:")
    )
    app.add_handler(
        CallbackQueryHandler(map_stats_callback, pattern=r"^map_stats:")
    )

    app.add_handler(
        CallbackQueryHandler(main_menu_callback, pattern=r"^main_menu:")
    )

    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE,
            cleanup_admin_private_message
        ),
        group=10
    )

    # Отримання тексту для публікації
    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & (filters.TEXT | filters.PHOTO) & ~filters.COMMAND,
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

    print("БОТ ЗАПУЩАНИЙ ✅")

    app.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
