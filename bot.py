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
MAP_GPKG = "/data/kyiv_addresses.gpkg"
MAP_WEBAPP_URL = "https://voron96.github.io/telegram-bot/"
MAP_START_PHOTO_URL = "https://voron96.github.io/telegram-bot/map-start.png"

def download_map_geopackage():
    if os.path.exists(MAP_GPKG) and os.path.getsize(MAP_GPKG) > 10_000_000:
        print("MAP GEOPACKAGE ALREADY EXISTS ✅")
        return

    url = "https://github.com/voron96/telegram-bot/releases/download/v1.0.0/planet_30.181.50.313_30.867.50.586.gpkg"
    temp_file = MAP_GPKG + ".part"

    print("DOWNLOADING MAP GEOPACKAGE...")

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

        print("MAP GEOPACKAGE DOWNLOADED ✅")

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
            for table in ["points", "multipolygons"]:
                count = db.execute(f"""
                    SELECT COUNT(*)
                    FROM "{table}"
                    WHERE other_tags LIKE '%addr:housenumber%'
                       OR other_tags LIKE '%addr:street%'
                       OR other_tags LIKE '%addr:full%'
                """).fetchone()[0]

                print("MAP ADDRESS COUNT:", table, count)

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
    # Старий незалежний пошук координат вимкнено.
    # Адресу має шукати сама карта через поле «Знайти».
    print(
        "AUTO LOCATION: старий пошук вимкнено; "
        "очікуємо обробку через Mini App"
    )
    return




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
                "📍 Розмістити оголошення на карті",
                url=app_url
            )
        ]])

        # 1. Публікуємо кнопку.
        sent = await msg.reply_text(
            f"Автор оголошення: {user_link(user)}",
            reply_markup=keyboard,
            parse_mode="HTML",
            disable_notification=True
        )

        # 2. Зберігаємо запит.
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

        loop = asyncio.get_running_loop()
        started_at = loop.time()

        asyncio.create_task(
            expire_map_request(
                context,
                request_id,
                msg.chat_id,
                sent.message_id
            )
        )

        # 3. Фонове автоматичне розміщення.
        async def auto_add_marker():
            try:
                print("AUTO MAP: починаю зчитування оголошення")

                detected_candidates = await find_location_in_announcement(
                    message_text
                )

                if not detected_candidates:
                    print("AUTO MAP: місце не розпізнано")
                    return

                if isinstance(detected_candidates, str):
                    detected_candidates = [detected_candidates]

                api_url = (
                    "https://telegram-bot-production-b3fe24ca"
                    ".up.railway.app/api/geocode"
                )
                timeout = aiohttp.ClientTimeout(total=50)
                best_place = None
                best_detected = ""

                # Використовуємо першу адресу з оголошення.
                # Пізніші орієнтири не можуть перемогти її за рейтингом.
                detected = str(detected_candidates[0] or "").strip()
                if not detected:
                    print("AUTO MAP: перший кандидат порожній")
                    return

                print("AUTO MAP FIRST CANDIDATE:", detected)

                detected_variants = get_street_name_variants(detected)
                if len(detected_variants) > 2:
                    print(
                        "AUTO MAP: неоднозначна стара назва; "
                        "автоматичну мітку не створюю:",
                        detected
                    )
                    return

                detected_house = re.search(
                    r"(?<!\d)(\d{1,4}(?:[-/]\d{1,4})?(?:[-/]?[a-zа-яіїєґ])?)(?!\d)",
                    detected,
                    flags=re.IGNORECASE
                )

                try:
                    async with aiohttp.ClientSession(timeout=timeout) as session:
                        async with session.get(
                            api_url,
                            params={"text": detected}
                        ) as response:
                            if response.status != 200:
                                print(
                                    "AUTO MAP GEOCODE HTTP ERROR:",
                                    response.status,
                                    detected
                                )
                                return
                            geocode_data = await response.json()
                except Exception as error:
                    print(
                        "AUTO MAP GEOCODE REQUEST ERROR:",
                        detected,
                        repr(error)
                    )
                    return

                results = geocode_data.get("results", [])
                print("AUTO MAP FIRST CANDIDATE RESULTS:", detected, results[:10])

                # Населений пункт у запиті має збігатися з результатом.
                locality_match = re.search(
                    r",\s*([^,]+),\s*Київська область(?:,|$)",
                    detected,
                    flags=re.IGNORECASE
                )
                requested_locality = (
                    locality_match.group(1).strip()
                    if locality_match else ""
                )

                valid_places = []
                requested_number = (
                    normalize_house_number(detected_house.group(1))
                    if detected_house else ""
                )

                for place in results:
                    # Автоматична мітка для адреси можлива тільки
                    # за точним номером будинку, без nearby fallback.
                    if detected_house:
                        if place.get("house_match") != "exact":
                            continue
                        returned_number = normalize_house_number(
                            place.get("housenumber") or ""
                        )
                        if returned_number != requested_number:
                            continue

                    if requested_locality:
                        locality_text = " ".join(
                            str(place.get(key) or "")
                            for key in ("city", "county", "suburb", "formatted")
                        ).lower()
                        locality_text = re.sub(
                            r"[\W_]+", " ", locality_text,
                            flags=re.UNICODE
                        )
                        expected = re.sub(
                            r"[\W_]+", " ", requested_locality.lower(),
                            flags=re.UNICODE
                        ).strip()
                        if not re.search(
                            r"(?<!\w)" + re.escape(expected) + r"(?!\w)",
                            locality_text
                        ):
                            continue

                    try:
                        score = float(place.get("rank", 0))
                        latitude = float(place["lat"])
                        longitude = float(place["lon"])
                    except (TypeError, ValueError, KeyError):
                        continue

                    if score < 50:
                        continue
                    if not (
                        49.15 <= latitude <= 51.85
                        and 29.15 <= longitude <= 32.25
                    ):
                        continue

                    valid_places.append(place)

                # Одна й та сама точка від різних геокодерів —
                # дублікат. Різні координати — неоднозначний результат.
                unique_places = {}
                for place in valid_places:
                    key = (
                        round(float(place["lat"]), 5),
                        round(float(place["lon"]), 5)
                    )
                    if (
                        key not in unique_places
                        or float(place.get("rank", 0))
                        > float(unique_places[key].get("rank", 0))
                    ):
                        unique_places[key] = place

                if len(unique_places) != 1:
                    print(
                        "AUTO MAP: немає одного однозначного результату; "
                        "мітку не створюю. Кількість:",
                        len(unique_places)
                    )
                    return

                best_place = next(iter(unique_places.values()))
                best_detected = detected

                if not best_place:
                    print(
                        "AUTO MAP: жоден кандидат не пройшов перевірку "
                        "назви, регіону та номера будинку"
                    )
                    return

                place = best_place
                detected = best_detected
                latitude = float(place["lat"])
                longitude = float(place["lon"])

                label = str(
                    place.get("formatted")
                    or place.get("name")
                    or detected
                )[:200]

                print(
                    "AUTO MAP: результат перевірено, "
                    "очікую завершення 45 секунд"
                )

                # 4. Чекаємо до 45 секунд від публікації кнопки.
                elapsed = loop.time() - started_at
                remaining = max(0, 45 - elapsed)

                if remaining:
                    await asyncio.sleep(remaining)

                # 5. Перевіряємо, чи запит досі очікує ручного підтвердження.
                created = datetime.utcnow()
                marker_expires = created + timedelta(hours=12)

                with sqlite3.connect(MAP_DB) as db:
                    pending = db.execute("""
                        SELECT request_id
                        FROM pending_map_requests
                        WHERE request_id = ?
                    """, (request_id,)).fetchone()

                    if not pending:
                        print(
                            "AUTO MAP: запит уже використано вручну "
                            "або він прострочений"
                        )
                        return

                    existing = db.execute("""
                        SELECT id
                        FROM vacancy_markers
                        WHERE chat_id = ? AND message_id = ?
                        ORDER BY created_at DESC
                        LIMIT 1
                    """, (msg.chat_id, msg.message_id)).fetchone()

                    if existing:
                        marker_id = existing[0]
                        db.execute("""
                            UPDATE vacancy_markers
                            SET user_id = ?, text = ?, latitude = ?,
                                longitude = ?, label = ?, created_at = ?,
                                expires_at = ?, button_message_id = ?,
                                is_closed = 0
                            WHERE id = ?
                        """, (
                            user.id, message_text, latitude, longitude,
                            label, created.isoformat(),
                            marker_expires.isoformat(), sent.message_id,
                            marker_id
                        ))
                        db.execute("""
                            DELETE FROM vacancy_markers
                            WHERE chat_id = ? AND message_id = ? AND id != ?
                        """, (msg.chat_id, msg.message_id, marker_id))
                        print("AUTO MAP MARKER UPDATED:", marker_id)
                    else:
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
                            user.id, msg.chat_id, msg.message_id,
                            message_text, latitude, longitude, label,
                            created.isoformat(), marker_expires.isoformat(),
                            sent.message_id
                        ))
                        marker_id = cursor.lastrowid

                    db.execute("""
                        DELETE FROM pending_map_requests
                        WHERE request_id = ?
                    """, (request_id,))

                # 6. Міняємо кнопку на перегляд мітки.
                view_url = (
                    "https://t.me/PartTimeJobHub_bot_bot"
                    f"?startapp=marker_{marker_id}"
                )

                view_keyboard = InlineKeyboardMarkup([[
                    InlineKeyboardButton(
                        "🗺 Переглянути оголошення на карті",
                        url=view_url
                    )
                ]])

                await context.bot.edit_message_reply_markup(
                    chat_id=msg.chat_id,
                    message_id=sent.message_id,
                    reply_markup=view_keyboard
                )

                print(
                    "AUTO MAP MARKER SAVED:",
                    marker_id,
                    label,
                    latitude,
                    longitude
                )

            except Exception as error:
                print("AUTO MAP ERROR:", repr(error))

        asyncio.create_task(auto_add_marker())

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

        # Розпізнаємо адресу з оригінального оголошення
        search_address = ""

        try:
            detected = await find_location_in_announcement(
                row["text"]
            )

            if isinstance(detected, list) and detected:
                search_address = detected[0].strip()
            elif isinstance(detected, str) and detected.strip():
                search_address = detected.strip()

            print(
                "MAP SEARCH ADDRESS:",
                search_address or "АДРЕСУ НЕ ЗНАЙДЕНО"
            )

        except Exception as error:
            print("MAP ADDRESS DETECTION ERROR:", error)

        return web.json_response({
            "success": True,
            "can_edit": True,
            "search_address": search_address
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

            existing = db.execute("""
                SELECT id
                FROM vacancy_markers
                WHERE chat_id = ? AND message_id = ?
                ORDER BY created_at DESC
                LIMIT 1
            """, (row["chat_id"], row["message_id"])).fetchone()

            if existing:
                marker_id = existing[0]
                db.execute("""
                    UPDATE vacancy_markers
                    SET user_id = ?, text = ?, latitude = ?,
                        longitude = ?, label = ?, created_at = ?,
                        expires_at = ?, button_message_id = ?,
                        is_closed = 0
                    WHERE id = ?
                """, (
                    user["id"], row["text"], latitude, longitude,
                    label, created.isoformat(), expires.isoformat(),
                    button_message_id, marker_id
                ))
                db.execute("""
                    DELETE FROM vacancy_markers
                    WHERE chat_id = ? AND message_id = ? AND id != ?
                """, (row["chat_id"], row["message_id"], marker_id))
            else:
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
                    user["id"], row["chat_id"], row["message_id"],
                    row["text"], latitude, longitude, label,
                    created.isoformat(), expires.isoformat(),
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

    # ================= ПОШУК АДРЕС GEOAPIFY =================


def load_street_dictionary():
    dictionary_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "street_name_dictionary.json"
    )

    try:
        with open(dictionary_path, "r", encoding="utf-8") as file:
            dictionary = json.load(file)
        return dictionary if isinstance(dictionary, dict) else {}
    except FileNotFoundError:
        print("STREET DICTIONARY: файл не знайдено")
        return {}
    except Exception as error:
        print("STREET DICTIONARY ERROR:", repr(error))
        return {}


def get_street_name_variants(query):
    """Повертає початкову назву та всі сучасні відповідники зі словника."""
    import unicodedata

    original = str(query or "").strip()
    variants = [original]
    if not original:
        return variants

    def dictionary_normalize(value):
        value = unicodedata.normalize("NFKC", str(value or "").lower())
        value = value.replace("ё", "е")
        value = re.sub(r"[’']", "", value)
        value = re.sub(r"[‐‑‒–—-]", " ", value)
        value = re.sub(
            r"\b(вулиця|вул|улица|ул|street|str|проспект|просп|пр-т|бульвар|бул|провулок|пров|площа|пл)\b",
            " ", value
        )
        value = re.sub(r"[^a-zа-яіїєґ0-9\s]", " ", value)
        return re.sub(r"\s+", " ", value).strip()

    normalized_original = dictionary_normalize(original)

    for entry in load_street_dictionary().get("aliases", []):
        old_name = str(entry.get("old_name") or "").strip()
        if not old_name:
            continue

        normalized_old = dictionary_normalize(old_name)
        if not normalized_old:
            continue

        words = normalized_old.split()
        if len(words) == 1 and len(words[0]) >= 5 and words[0].endswith(("а", "я")):
            stem = re.escape(words[0][:-1])
            old_pattern = r"(?<!\w)" + stem + r"(?:а|и|і|у|ю|ою|ею|єю|ої|ій)?(?!\w)"
        else:
            old_pattern = r"(?<!\w)" + r"\s+".join(re.escape(word) for word in words) + r"(?!\w)"

        if not re.search(old_pattern, normalized_original, flags=re.IGNORECASE):
            continue

        targets = entry.get("new_names") or []
        single_target = str(entry.get("new_name") or "").strip()
        if single_target:
            targets = [single_target]

        for target in targets:
            target = str(target or "").strip()
            if not target:
                continue

            # Якщо в початковому запиті вже є тип вулиці,
            # не додаємо його вдруге з назви-замінника.
            has_street_prefix = bool(re.match(
                r"^\s*(вулиця|вул\.?|улица|ул\.?|street|str\.?)\s+",
                original,
                flags=re.IGNORECASE
            ))
            replacement_target = target
            if has_street_prefix:
                replacement_target = re.sub(
                    r"^(вулиця|вул\.?|улица|ул\.?|street|str\.?)\s+",
                    "",
                    replacement_target,
                    flags=re.IGNORECASE
                )

            updated = re.sub(
                old_pattern,
                replacement_target,
                original,
                count=1,
                flags=re.IGNORECASE
            )
            if updated not in variants:
                variants.append(updated)

        if len(variants) == 2:
            print("STREET DICTIONARY MATCH:", old_name, "->", variants[1])
        elif len(variants) > 2:
            print("STREET DICTIONARY AMBIGUOUS:", old_name, "->", variants[1:])

    if len(variants) == 1:
        print("STREET DICTIONARY: збігів немає — шукаю початкову назву:", original)
    return variants

def apply_street_name_dictionary(query):
    """Замінює лише однозначний збіг; неоднозначні назви не вгадує."""
    variants = get_street_name_variants(query)
    return variants[1] if len(variants) == 2 else str(query or "")


def normalize_house_number(value):
    """Нормалізує запис номера будинку, не змішуючи різні корпуси."""
    normalized = (
        str(value or "")
        .strip()
        .lower()
        .replace("‐", "-")
        .replace("‑", "-")
        .replace("‒", "-")
        .replace("–", "-")
        .replace("—", "-")
        .replace(" ", "")
    )
    # 15-А та 15А — однаковий номер; 15/2 і 15-2 лишаються різними.
    return re.sub(
        r"(?<=\d)-(?=[a-zа-яіїєґ]\b)",
        "",
        normalized,
        flags=re.IGNORECASE
    )


async def geocode_address(request):
    import unicodedata
    from difflib import SequenceMatcher

    try:
        query = request.query.get("text", "").strip()

        original_query = query
        dictionary_variants = get_street_name_variants(original_query)

        # Однозначне перейменування використовуємо як основний запит.
        # Якщо стара назва має кілька сучасних відповідників,
        # перевіряємо всі варіанти, не вгадуючи один.
        query = (
            dictionary_variants[1]
            if len(dictionary_variants) == 2
            else original_query
        )

        if query != original_query:
            print("АДРЕСА ПІСЛЯ СЛОВНИКА:", query)

        if not query:
            return web.json_response(
                {"error": "Введіть адресу"},
                status=400
            )

        if len(query) > 200:
            return web.json_response(
                {"error": "Занадто довга адреса"},
                status=400
            )

        def normalize(value):
            value = unicodedata.normalize(
                "NFKC", str(value or "").lower()
            )
            value = value.replace("ё", "е")
            value = re.sub(r"[’'`]", "", value)
            value = re.sub(r"[‐‑‒–—-]", " ", value)
            value = re.sub(
                r"\b(київська\s+область|киевская\s+область|"
                r"kyiv\s+oblast|kyiv\s+region|"
                r"київ|киев|kyiv|kiev|україна|ukraine)\b",
                " ",
                value
            )
            value = re.sub(
                r"\b(вулиця|вул|улица|ул|street|str|"
                r"проспект|просп|пр-т|бульвар|бул|"
                r"провулок|пров|площа|площадь|шосе|набережна)\b",
                " ",
                value
            )
            value = re.sub(r"[^a-zа-яіїєґ0-9]", " ", value)
            return re.sub(r"\s+", " ", value).strip()

        transliteration = {
            "а": "a", "б": "b", "в": "v", "г": "h",
            "ґ": "g", "д": "d", "е": "e", "є": "ye",
            "ж": "zh", "з": "z", "и": "y", "і": "i",
            "ї": "yi", "й": "i", "к": "k", "л": "l",
            "м": "m", "н": "n", "о": "o", "п": "p",
            "р": "r", "с": "s", "т": "t", "у": "u",
            "ф": "f", "х": "kh", "ц": "ts", "ч": "ch",
            "ш": "sh", "щ": "shch", "ь": "", "ю": "yu",
            "я": "ya"
        }

        def latin(value):
            value = normalize(value)
            return "".join(
                transliteration.get(char, char)
                for char in value
            )

        query_norm = normalize(query)
        query_latin = latin(query)

        def normalize_house(value):
            return normalize_house_number(value)

        # Номер будинку виділяємо з початкового рядка,
        # до нормалізації, яка прибирає дефіси та дроби.
        house_match = re.search(
            r"(?<!\d)(\d{1,4}(?:[-/]\d{1,4})?(?:[-/]?[a-zа-яіїєґ])?)(?!\d)",
            query,
            flags=re.IGNORECASE
        )

        requested_house = (
            normalize_house(house_match.group(1))
            if house_match else None
        )

        street_query = query_norm

        if house_match:
            street_query = normalize(
                query[:house_match.start()] + " " +
                query[house_match.end():]
            )

        # Спочатку шукаємо точний номер, а якщо його немає —
        # найближчі сусідні номери (до двох будинків в обидва боки).
        house_variants = []
        if requested_house:
            house_variants.append(requested_house)

            # Для простого числового номера шукаємо сусідні будинки.
            # Складні номери на кшталт 15/2 або 15-А не змінюємо.
            simple_house = re.fullmatch(r"(\d{1,4})", requested_house)
            if simple_house:
                base_number = int(simple_house.group(1))
                for distance in (1, 2):
                    if base_number - distance > 0:
                        house_variants.append(str(base_number - distance))
                    house_variants.append(str(base_number + distance))

        # Формуємо пошукові варіанти зі словника.
        # Для загального пошуку окремо перевіряємо Київ і область.
        explicit_kyiv_oblast = bool(
            re.search(
                r"(київська|киевская)\s+область|kyiv\s+oblast|kyiv\s+region",
                original_query.lower()
            )
        )
        explicit_kyiv_city = bool(
            re.search(
                r"\b(київ|киев|kyiv|kiev)\b",
                original_query.lower()
            )
        ) and not explicit_kyiv_oblast

        known_locality_pattern = (
            r"\b(бориспіль|борисполь|бровари|буча|ірпінь|ирпень|"
            r"вишневе|васильків|васильков|обухів|обухов|вишгород|"
            r"боярка|гостомель|коцюбинське|чабани|крюківщина|"
            r"білогородка|гатне|хотів|макарів|калинівка|щасливе)\b"
        )
        requested_locality_match = re.search(
            known_locality_pattern,
            original_query.lower()
        )
        explicit_locality = bool(requested_locality_match)
        requested_locality_name = (
            requested_locality_match.group(0)
            if requested_locality_match else ""
        )

        base_search_queries = []
        source_variants = dictionary_variants or [query]

        # Підтримуємо відмінювання однословних назв вулиць.
        # Наприклад: "Екскаваторну" -> "Екскаваторна".
        # Додаємо варіант, не замінюючи початковий текст.
        inflection_variants = []
        for source_query in source_variants:
            candidate = source_query.strip()
            if not re.fullmatch(r"[а-яіїєґА-ЯІЇЄҐ]{8,}", candidate):
                continue

            lower_candidate = candidate.lower()
            nominative = ""

            if lower_candidate.endswith(("ну", "ту", "ду", "лу", "ру", "су", "зу")):
                nominative = candidate[:-1] + "а"
            elif lower_candidate.endswith(("ою", "ею")):
                nominative = candidate[:-2] + "а"
            elif lower_candidate.endswith("ої"):
                nominative = candidate[:-2] + "а"
            elif lower_candidate.endswith("ій"):
                nominative = candidate[:-2] + "а"
            elif lower_candidate.endswith("ю"):
                nominative = candidate[:-1] + "я"
            elif lower_candidate.endswith("і"):
                nominative = candidate[:-1] + "а"

            if (
                nominative
                and normalize(nominative) != normalize(candidate)
                and nominative not in source_variants
                and nominative not in inflection_variants
            ):
                inflection_variants.append(nominative)

        for source_index, source_query in enumerate(source_variants):
            if (
                (explicit_kyiv_oblast or explicit_locality)
                and source_index > 0
            ):
                # Старі назви київських вулиць не переносимо на область.
                continue

            candidate_source_queries = [source_query]

            # Додаткові відмінкові форми додаємо до основного запиту,
            # не змінюючи правила пошуку по Києву та області.
            if source_index == 0:
                candidate_source_queries.extend(inflection_variants)

            for candidate_source_query in candidate_source_queries:
                if requested_house and house_variants:
                    for number in house_variants:
                        candidate_query = re.sub(
                            re.escape(requested_house) + r"(?!\d)",
                            number,
                            candidate_source_query,
                            count=1,
                            flags=re.IGNORECASE
                        )
                        base_search_queries.append(
                            (source_index, candidate_query)
                        )
                else:
                    base_search_queries.append(
                        (source_index, candidate_source_query)
                    )

        search_queries = []
        for source_index, candidate_query in base_search_queries:
            if explicit_kyiv_city:
                scoped_queries = [candidate_query]
            elif explicit_kyiv_oblast or explicit_locality:
                scoped_queries = [candidate_query]
            elif source_index > 0:
                # Сучасні назви зі словника застосовуємо тільки в Києві.
                scoped_queries = [
                    candidate_query + ", Київ, Україна"
                ]
            else:
                scoped_queries = [
                    candidate_query + ", Київ, Україна",
                    candidate_query + ", Київська область, Україна"
                ]

            for scoped_query in scoped_queries:
                if scoped_query not in search_queries:
                    search_queries.append(scoped_query)

        street_query_variants = []
        for source_query in source_variants:
            source_without_house = source_query
            if requested_house:
                source_house_match = re.search(
                    r"(?<!\d)(\d{1,4}(?:[-/]\d{1,4})?(?:[-/]?[a-zа-яіїєґ])?)(?!\d)",
                    source_query,
                    flags=re.IGNORECASE
                )
                if source_house_match:
                    source_without_house = (
                        source_query[:source_house_match.start()] + " " +
                        source_query[source_house_match.end():]
                    )
            source_norm = normalize(source_without_house)
            if source_norm and source_norm not in street_query_variants:
                street_query_variants.append(source_norm)

        print("АДРЕСА ДЛЯ ПОШУКУ:", query)
        print("РОЗПІЗНАНА ВУЛИЦЯ:", street_query)
        print("РОЗПІЗНАНИЙ НОМЕР:", requested_house)
        print("ПОШУКОВІ ЗАПИТИ:", search_queries)

        # Відстань від шуканого номера: точний = 0,
        # сусідні будинки ранжуються за реальною різницею номерів.
        house_priority = {}
        if requested_house:
            for number in house_variants:
                normalized_number = normalize_house(number)
                if normalized_number == requested_house:
                    house_priority[normalized_number] = 0
                elif normalized_number.isdigit() and requested_house.isdigit():
                    house_priority[normalized_number] = abs(
                        int(normalized_number) - int(requested_house)
                    )
        
        is_metro_query = bool(
            re.search(r"\bметро\b", query_norm)
        )

        is_poi_query = bool(
            re.search(r"\b(трц|тц|бц)\b", query_norm)
        )

        results = []

        # Обмежуємо очікування повільних геокодерів.
        timeout = aiohttp.ClientTimeout(
            total=14,
            connect=4,
            sock_read=10
        )

        async with aiohttp.ClientSession(
            timeout=timeout,
            headers={
                "User-Agent": "PartTimeJobHub/1.0 (map geocoding)"
            }
        ) as session:
        
            # ------------------------------------------
            # 1. GEOAPIFY
            # ------------------------------------------

            async def search_geoapify(search_query):
                api_key = os.getenv("GEOAPIFY_API_KEY")

                if not api_key:
                    return []

                params = {
                    "text": search_query,
                    "format": "json",
                    "limit": 15,
                    "filter": "countrycode:ua",
                    "apiKey": api_key
                }

                try:
                    async with session.get(
                        "https://api.geoapify.com/v1/geocode/search",
                        params=params
                    ) as response:

                        if response.status != 200:
                            print("GEOAPIFY HTTP:", response.status)
                            return []

                        data = await response.json(
                            content_type=None
                        )

                    output = []

                    for item in data.get("results", []):
                        output.append({
                            "lat": item.get("lat"),
                            "lon": item.get("lon"),
                            "name": item.get("name", ""),
                            "street": item.get("street", ""),
                            "housenumber": item.get("housenumber", ""),
                            "city": item.get("city", ""),
                            "state": item.get("state", ""),
                            "county": item.get("county", ""),
                            "suburb": item.get("suburb", ""),
                            "formatted": item.get("formatted", ""),
                            "result_type": item.get("result_type", ""),
                            "category": item.get("category", ""),
                            "address_type": item.get("address_type", ""),
                            "address_line1": item.get("address_line1", ""),
                            "address_line2": item.get("address_line2", ""),
                            "place_id": item.get("place_id", ""),
                            "osm_type": item.get("osm_type", ""),
                            "osm_id": item.get("osm_id", ""),
                            "country_code": item.get("country_code", ""),
                            "source": "geoapify"
                        })

                    return output

                except Exception as error:
                    print("GEOAPIFY SEARCH ERROR:", repr(error))
                    return []

            # ------------------------------------------
            # 2. NOMINATIM
            # ------------------------------------------

            async def search_nominatim(search_query):
                params = {
                    "q": search_query,
                    "format": "jsonv2",
                    "addressdetails": 1,
                    "namedetails": 1,
                    "extratags": 1,
                    "limit": 20,
                    "countrycodes": "ua",
                    "bounded": 1,
                    "viewbox": "29.15,51.85,32.25,49.15",
                    "accept-language": "uk"
                }

                try:
                    async with session.get(
                        "https://nominatim.openstreetmap.org/search",
                        params=params
                    ) as response:

                        if response.status != 200:
                            print("NOMINATIM HTTP:", response.status)
                            return []

                        data = await response.json(
                            content_type=None
                        )

                    output = []

                    for item in data:
                        address = item.get("address") or {}
                        namedetails = item.get("namedetails") or {}

                        output.append({
                            "lat": item.get("lat"),
                            "lon": item.get("lon"),
                            "name": (
                                item.get("name")
                                or namedetails.get("name")
                                or ""
                            ),
                            "street": (
                                address.get("road")
                                or address.get("pedestrian")
                                or address.get("residential")
                                or ""
                            ),
                            "housenumber": address.get("house_number", ""),
                            "city": (
                                address.get("city")
                                or address.get("town")
                                or address.get("village")
                                or address.get("municipality")
                                or ""
                            ),
                            "state": address.get("state", ""),
                            "county": address.get("county", ""),
                            "suburb": address.get("suburb", ""),
                            "formatted": item.get("display_name", ""),
                            "result_type": item.get("type", ""),
                            "category": item.get("class", ""),
                            "address_type": item.get("addresstype", ""),
                            "address_line1": "",
                            "address_line2": "",
                            "place_id": item.get("place_id", ""),
                            "osm_type": item.get("osm_type", ""),
                            "osm_id": item.get("osm_id", ""),
                            "country_code": address.get("country_code", "ua"),
                            "source": "nominatim"
                        })

                    return output

                except Exception as error:
                    print("NOMINATIM SEARCH ERROR:", repr(error))
                    return []

            # ------------------------------------------
            # 3. PHOTON
            # ------------------------------------------

            async def search_photon(search_query):
                params = {
                    "q": search_query,
                    "lat": 50.4501,
                    "lon": 30.5234,
                    "limit": 20,
                    "lang": "default",
                    "countrycode": "UA",
                    "bbox": "29.15,49.15,32.25,51.85"
                }

                try:
                    async with session.get(
                        "https://photon.komoot.io/api/",
                        params=params
                    ) as response:

                        if response.status != 200:
                            print("PHOTON HTTP:", response.status)
                            return []

                        data = await response.json(
                            content_type=None
                        )

                    output = []

                    for feature in data.get("features", []):
                        props = feature.get("properties") or {}
                        coords = feature.get("geometry", {}).get("coordinates", [])

                        if len(coords) < 2:
                            continue

                        output.append({
                            "lat": coords[1],
                            "lon": coords[0],
                            "name": props.get("name", ""),
                            "street": props.get("street", ""),
                            "housenumber": props.get("housenumber", ""),
                            "city": (
                                props.get("city")
                                or props.get("locality")
                                or ""
                            ),
                            "state": props.get("state", ""),
                            "county": props.get("county", ""),
                            "suburb": props.get("district", ""),
                            "formatted": ", ".join(
                                str(props.get(key))
                                for key in (
                                    "name", "street", "housenumber",
                                    "city", "state", "country"
                                )
                                if props.get(key)
                            ),
                            "result_type": props.get("osm_value", ""),
                            "category": props.get("osm_key", ""),
                            "address_type": props.get("type", ""),
                            "address_line1": "",
                            "address_line2": "",
                            "place_id": "",
                            "osm_type": props.get("osm_type", ""),
                            "osm_id": props.get("osm_id", ""),
                            "country_code": "ua",
                            "source": "photon"
                        })

                    return output

                except Exception as error:
                    print("PHOTON SEARCH ERROR:", repr(error))
                    return []

            results = []

            # Geoapify та Photon шукають усі варіанти номерів паралельно.
            geo_tasks = [
                search_geoapify(search_query)
                for search_query in search_queries
            ]

            photon_tasks = [
                search_photon(search_query)
                for search_query in search_queries
            ]

            # Nominatim перевіряє основні запити для Києва та області.
            nominatim_queries = search_queries[:2] or [query]
            nominatim_tasks = [
                search_nominatim(search_query)
                for search_query in nominatim_queries
            ]

            geo_results, photon_results, nominatim_results = (
                await asyncio.gather(
                    asyncio.gather(*geo_tasks),
                    asyncio.gather(*photon_tasks),
                    asyncio.gather(*nominatim_tasks)
                )
            )

            # Об'єднуємо результати без дублювання.
            for provider_list in geo_results:
                results.extend(provider_list)

            for provider_list in nominatim_results:
                results.extend(provider_list)

            for provider_list in photon_results:
                results.extend(provider_list)

        print("ALL GEOCODING RESULTS:", len(results))

        print(
            "ПЕРШІ 15 СИРИХ РЕЗУЛЬТАТІВ:",
            [
                {
                    "name": item.get("name"),
                    "street": item.get("street"),
                    "house": item.get("housenumber"),
                    "city": item.get("city"),
                    "formatted": item.get("formatted"),
                    "source": item.get("source")
                }
                for item in results[:15]
            ]
        )

        
        ranked = []
        seen = set()

        # Регіон перевіряється за адміністративними полями геокодера.

        for item in results:
            try:
                lat = float(item.get("lat"))
                lon = float(item.get("lon"))
            except (TypeError, ValueError):
                continue

            # Залишаємо тільки територію Києва та області.
            if not (
                49.15 <= lat <= 51.85
                and 29.15 <= lon <= 32.25
            ):
                continue

            if item.get("country_code") not in ("ua", "UA", ""):
                continue

            state = str(item.get("state") or "").strip().lower()
            city = str(item.get("city") or "").strip().lower()
            county = str(item.get("county") or "").strip().lower()
            formatted_region = str(item.get("formatted") or "").strip().lower()

            # Місто Київ: поле міста або адміністративний регіон Kyiv City.
            is_kyiv_city = bool(
                re.search(r"\b(київ|киев|kyiv|kiev)\b", city)
                or re.search(
                    r"(київ|киев|kyiv|kiev)(\s+місто|\s+city)",
                    state
                )
            )

            # Київська область: назва області в state або повній адресі.
            is_kyiv_oblast = bool(
                re.search(
                    r"(київська|киевская)\s+область|"
                    r"kyiv(ska)?\s+oblast|kyiv\s+region",
                    state + " " + formatted_region
                )
            )

            # Додаткова перевірка за районом/населеним пунктом.
            # Деякі геокодери заповнюють state загальним значенням,
            # а назву Київщини повертають лише в county або city.
            kyiv_oblast_names = (
                "білоцерків", "бориспіл", "борисполь", "бровар",
                "бучан", "фастів", "фастов", "обухів", "обухов",
                "вишгород", "бояр", "васильків", "васильков",
                "гостомел", "ірпін", "ирпень", "вишнев",
                "біла церква", "bila tserkva", "boryspil",
                "brovary", "bucha", "fastiv", "obukhiv",
                "vyshhorod", "boyarka", "vasylkiv", "hostomel",
                "irpin", "vyshneve"
            )
            if not is_kyiv_city and not is_kyiv_oblast:
                locality_fields = " ".join((
                    city, county, formatted_region
                ))
                is_kyiv_oblast = any(
                    name in locality_fields
                    for name in kyiv_oblast_names
                )

            if not (is_kyiv_city or is_kyiv_oblast):
                continue

            # Не приймаємо однойменну вулицю з іншого населеного пункту.
            if requested_locality_name:
                returned_locality = " ".join((
                    city, county,
                    str(item.get("suburb") or "").strip(),
                    formatted_region
                ))
                returned_locality = normalize(returned_locality)
                expected_locality = normalize(requested_locality_name)
                if not re.search(
                    r"(?<!\w)" + re.escape(expected_locality) + r"(?!\w)",
                    returned_locality
                ):
                    continue

            if explicit_kyiv_city and not is_kyiv_city:
                continue

            if explicit_kyiv_oblast and not is_kyiv_oblast:
                continue

            item["region"] = (
                "Київ" if is_kyiv_city else "Київська область"
            )

            name = str(item.get("name") or "")
            street = str(item.get("street") or "")
            house = normalize_house(item.get("housenumber") or "")
            city = str(item.get("city") or "")
            formatted = str(item.get("formatted") or "")

            full_name = " ".join([
                name, street, house, city, formatted
            ])

            normalized_full = normalize(full_name)
            latin_full = latin(full_name)

            # Для пошуку вулиці перевіряємо саме поле вулиці.
            # Якщо провайдер не заповнив street, приймаємо name
            # лише тоді, коли сама назва явно позначена як вулиця.
            street_candidate = street.strip()

            if not street_candidate:
                name_is_street = bool(
                    re.search(
                        r"\b(вулиця|вул|улица|ул|street|str|"
                        r"проспект|просп|avenue|бульвар|бул|"
                        r"провулок|пров|lane|road|шосе)\b",
                        name.lower()
                    )
                )

                if name_is_street:
                    street_candidate = name
                else:
                    continue

            candidate_name = normalize(street_candidate)

            requested_words = set(street_query.split())
            candidate_words = set(candidate_name.split())

            is_street_search = bool(
                street_query
                and not is_metro_query
                and not is_poi_query
            )

            if is_street_search:
                name_match_found = False

                for requested_street in street_query_variants or [street_query]:
                    requested_variant_words = set(requested_street.split())
                    exact_name_match = (
                        bool(requested_variant_words)
                        and requested_variant_words.issubset(candidate_words)
                    )

                    similarity = SequenceMatcher(
                        None,
                        latin(requested_street),
                        latin(candidate_name)
                    ).ratio()

                    single_word_street_match = (
                        len(requested_variant_words) == 1
                        and len(next(iter(requested_variant_words))) >= 8
                        and len(candidate_words) == 1
                        and similarity >= 0.88
                    )

                    similar_name_match = (
                        (
                            similarity >= 0.82
                            and len(requested_variant_words) >= 2
                        )
                        or single_word_street_match
                    )

                    if exact_name_match or similar_name_match:
                        name_match_found = True
                        break

                if not name_match_found:
                    continue

            score = 0

            if query_norm and query_norm in normalized_full:
                score += 100

            if query_latin and query_latin in latin_full:
                score += 100

            best_overlap = 0
            best_similarity = 0

            for requested_street in street_query_variants or [street_query]:
                requested_variant_words = set(requested_street.split())
                if requested_variant_words:
                    overlap = len(
                        requested_variant_words & candidate_words
                    ) / len(requested_variant_words)
                    best_overlap = max(best_overlap, overlap)

                similarity = SequenceMatcher(
                    None,
                    latin(requested_street),
                    latin(candidate_name)
                ).ratio()
                best_similarity = max(best_similarity, similarity)

            score += int(40 * best_overlap)
            score += int(30 * best_similarity)

            # Перевага місту Київ, якщо місто не було
            # явно вказане в запиті.
            if is_kyiv_city and not explicit_kyiv_city:
                score += 80

            # Перевіряємо точний або сусідній номер.
            if requested_house:
                if house not in house_priority:
                    continue

                number_position = house_priority[house]

                score += 700 - number_position * 100

                item["house_match"] = (
                    "exact" if number_position == 0 else "nearby"
                )
                item["house_priority"] = number_position

                if street_query:
                    street_latin = latin(street)
                    requested_latin = latin(street_query)

                    if (
                        requested_latin not in street_latin
                        and street_latin not in requested_latin
                        and SequenceMatcher(
                            None,
                            requested_latin,
                            street_latin
                        ).ratio() < 0.65
                    ):
                        continue

            if is_metro_query:
                metro_text = normalize(
                    name + " " + street + " " + formatted
                )

                if not any(
                    normalize(word) in metro_text
                    for word in (
                        "метро", "станція", "станция",
                        "subway", "station"
                    )
                ):
                    continue

                score += 60

            if is_poi_query:
                bad_words = (
                    "басейн", "дитячий", "pool",
                    "residential", "житловий комплекс"
                )

                if any(
                    normalize(word) in normalized_full
                    for word in bad_words
                ):
                    score -= 100

            key = (round(lat, 5), round(lon, 5))

            if key in seen:
                continue

            seen.add(key)

            item["lat"] = lat
            item["lon"] = lon
            item["rank"] = score

            ranked.append(item)

        ranked.sort(
            key=lambda item: (
                item.get("house_priority", 0),
                -item["rank"]
            )
        )

        print(
            "RANKED GEOCODING RESULTS:",
            [
                {
                    "name": item.get("name"),
                    "street": item.get("street"),
                    "house": item.get("housenumber"),
                    "house_match": item.get("house_match"),
                    "city": item.get("city"),
                    "source": item.get("source"),
                    "score": item.get("rank")
                }
                for item in ranked[:10]
            ]
        )

        return web.json_response({
            "results": ranked[:30]
        })
        
    except Exception as error:
        print("GEOCODING SEARCH ERROR:", repr(error))

        return web.json_response(
            {"error": "Не вдалося виконати пошук"},
            status=500
        )
        

# ================= ПІДРАХУНОК ЕМОДЗІ =================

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
    import re
    import html
    import unicodedata

    if not text:
        return []

    original = html.unescape(str(text))
    original = re.sub(r"<[^>]+>", " ", original)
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
        r"пров(?:улок)?\.?|пров\.?|"
        r"пл(?:оща)?\.?|набережна|шосе|узвіз|алея)"
    )

    candidates = []
    address_candidates = []
    fallback_candidates = []

    def add(target, kind, name, house=None):
        name = re.sub(r"\s+", " ", str(name or "")).strip(" ,.;:-")
        if not name:
            return

        # Кожна знайдена вулиця проходить через спільний словник.
        # Неоднозначні назви залишаються без автоматичної підміни.
        if kind in ("street", "address"):
            name = apply_street_name_dictionary(name)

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
            "house": house
        })

    known_localities = [
        "Вишневе", "Буча", "Ірпінь", "Бровари", "Бориспіль",
        "Васильків", "Обухів", "Гостомель", "Коцюбинське",
        "Чабани", "Крюківщина", "Софіївська Борщагівка",
        "Петропавлівська Борщагівка", "Білогородка",
        "Вишгород", "Боярка", "Гатне", "Хотів",
        "Погреби", "Щасливе", "Калинівка", "Макарів"
    ]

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

    known_places = [
        "Республіка", "Ретровіль", "Блокбастер",
        "Лавіна", "Гулівер", "Оушен Плаза",
        "Караван", "Даринок", "Епіцентр",
        "Ашан", "Сільпо", "Новус", "METRO",
        "Мармелад", "Охматдит"
    ]

    place_aliases = {
        "ахматдит": "Охматдит",
        "ахмадит": "Охматдит",
        "охмадит": "Охматдит",
        "охмат дит": "Охматдит"
    }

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
        "осіб", "людей", "мм", "см", "м", "кв", "квм",

        # Будівельні роботи
        "штукатурка", "штукатурку", "штукатурки", "штукатуркою",
        "малярка", "малярку", "малярки", "плитка", "плитку",
        "будівництво", "будівництва",

        # Службові слова, які не є назвами вулиць
        "до", "з", "із", "від", "на", "по",
        "за", "для", "через", "після",
        "перед", "біля", "поруч"
    }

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

        if normalized_line in forbidden:
            continue

        # 0. Старі назви вулиць зі словника розпізнаємо
        # навіть без префікса «вул.» і без номера будинку.
        for entry in load_street_dictionary().get("aliases", []):
            old_name = str(entry.get("old_name") or "").strip()
            if not old_name:
                continue

            normalized_old = norm(old_name)
            old_words = normalized_old.split()
            if (
                len(old_words) == 1
                and len(old_words[0]) >= 5
                and old_words[0].endswith(("а", "я"))
            ):
                old_stem = re.escape(old_words[0][:-1])
                old_pattern = (
                    r"(?<!\w)" + old_stem
                    + r"(?:а|и|і|у|ю|ою|ею|єю|ої|ій)?(?!\w)"
                )
            else:
                old_pattern = (
                    r"(?<!\w)"
                    + r"\s+".join(re.escape(word) for word in old_words)
                    + r"(?!\w)"
                )

            if not re.search(old_pattern, normalized_line):
                continue

            targets = entry.get("new_names") or []
            single_target = str(entry.get("new_name") or "").strip()
            if single_target:
                targets = [single_target]

            targets = [
                str(target).strip()
                for target in targets
                if str(target).strip()
            ]

            # Однозначне перейменування шукаємо за новою назвою.
            # Неоднозначну стару назву залишаємо старою:
            # подальша перевірка не дозволить автоматично вгадати вулицю.
            dictionary_name = targets[0] if len(targets) == 1 else old_name
            add(fallback_candidates, "street", dictionary_name)

        
        # 1. Адреси з номером будинку.
        # Не дозволяємо захоплювати довільні слова з оголошення.
        
        address_patterns = [
            # Адреса з явним позначенням типу вулиці.
            re.compile(
                r"(?<!\w)" + street_prefix
                + r"\s+(?!в\b|у\b|на\b|до\b|біля\b|поруч\b|"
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

            # Окрема назва вулиці перед номером
            # навіть усередині речення.
            re.compile(
                r"(?<!\w)(" + word + r")"
                r"\s+(" + number + r")(?![\w:])",
                re.IGNORECASE
            )
        ]

        line_addresses = []

        for pattern in address_patterns:
            for match in pattern.finditer(prepared):
                street_name = match.group(1).strip()
                house_number = match.group(2).strip()

                street_words = norm(street_name).split()
                if (
                    norm(street_name) in forbidden
                    or (street_words and street_words[0] in forbidden)
                ):
                    continue

                # Не сприймаємо площу, вагу й оплату як номер будинку.
                after_number = prepared[match.end(2):]
                if re.match(
                    r"\s*(?:кв\.?\s*м(?:\b|$)|м(?:²|2)?\b|см\b|мм\b|"
                    r"кг\b|грн\b|%|чол\.?\b|люд(?:ей|ини?)?\b)",
                    after_number,
                    flags=re.IGNORECASE
                ):
                    continue

                # Діапазон чисел (наприклад, 2-3) не є номером будинку.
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
                    "_position": match.start()
                })

        # Зберігаємо адреси в порядку появи в оголошенні.
        line_addresses.sort(key=lambda item: item["_position"])

        for item in line_addresses:
            add(
                address_candidates,
                item["kind"],
                item["name"],
                item["house"]
            )

        # 2. Вулиця без номера, якщо є явний префікс.
        street_re = re.compile(
            r"(?<!\w)" + street_prefix + r"\s+("
            + word + r"(?:\s+" + word + r"){0,2})",
            re.IGNORECASE
        )

        for match in street_re.finditer(prepared):
            street_name = match.group(1).strip()

            if norm(street_name) not in forbidden:
                add(fallback_candidates, "street", street_name)

        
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
            if re.search(station_pattern, normalized_line):
                add(fallback_candidates, "metro", station)
        
        # 5. Відомі орієнтири, помилкові назви та ЖК

        # Спочатку перевіряємо, чи це житловий комплекс.
        # "ЖК Республіки" та "ЖК Республіка" мають
        # вести до одного правильного запиту.

        housing_complex_found = False

        housing_patterns = {
            "республіка": (
                r"\bжк\.?\s+республік(?:а|и|у|ою|і)\b",
                "ЖК Республіка"
            )
        }

        for key, (pattern, correct_name) in housing_patterns.items():
            if re.search(pattern, normalized_line):
                add(fallback_candidates, "poi", correct_name)
                housing_complex_found = True

        # Перевіряємо помилкові написання відомих об'єктів.
        for alias, correct_name in place_aliases.items():
            alias_pattern = (
                r"(?<!\w)" + re.escape(norm(alias)) + r"(?!\w)"
            )

            if re.search(alias_pattern, normalized_line):
                add(fallback_candidates, "poi", correct_name)

        # Перевіряємо звичайні назви орієнтирів.
        for place in known_places:
            if place == "Республіка" and housing_complex_found:
                continue

            place_pattern = (
                r"(?<!\w)" + re.escape(norm(place)) + r"(?!\w)"
            )

            if re.search(place_pattern, normalized_line):
                add(fallback_candidates, "poi", place)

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

        # 7. ТРЦ, ТЦ, БЦ та інші об'єкти.
        poi_re = re.compile(
            r"\b(ТРЦ|ТЦ|БЦ|торгов(?:ий|ельний)\s+центр|"
            r"торгов(?:ий|ельний)\s+комплекс|"
            r"школа|університет|коледж|ринок|вокзал|"
            r"автовокзал|завод|склад|супермаркет|аптека)"
            r"\s*[«\"']?("
            + word + r"(?:\s+" + word + r"){0,2})",
            re.IGNORECASE
        )

        for match in poi_re.finditer(prepared):
            name = (
                match.group(1) + " " + match.group(2)
            ).strip()

            add(fallback_candidates, "poi", name)

        # 8. Населений пункт із позначенням.
        locality_re = re.compile(
            r"\b(село|смт|місто|м\.|с\.)\s+"
            r"(" + word + r"(?:\s+" + word + r"){0,2})",
            re.IGNORECASE
        )

        for match in locality_re.finditer(prepared):
            add(fallback_candidates, "locality", match.group(2))

        # 9. Відомі населені пункти.
        for locality in known_localities:
            locality_pattern = (
                r"(?<!\w)" + re.escape(norm(locality)) + r"(?!\w)"
            )

            if re.search(locality_pattern, normalized_line):
                add(fallback_candidates, "locality", locality)

        # 10. Орієнтир після слів-підказок.
        context_re = re.compile(
            r"(?:біля|поруч із|поруч|навпроти|на території|"
            r"орієнтир|район|поблизу)\s+"
            r"(" + word + r"(?:\s+" + word + r"){0,2})",
            re.IGNORECASE
        )

        for match in context_re.finditer(prepared):
            candidate_name = match.group(1).strip()

            if norm(candidate_name) not in forbidden:
                add(fallback_candidates, "poi", candidate_name)

        
    # Якщо знайдено конкретну адресу з номером будинку,
    # перевіряємо всі такі адреси. Метро та орієнтири використовуємо
    # лише тоді, коли адреси з номером у тексті немає.
    selected_candidates = (
        address_candidates if address_candidates else fallback_candidates
    )

    candidates = []
    for candidate in selected_candidates:
        key = (
            candidate["kind"],
            norm(candidate["name"]),
            norm(candidate.get("house") or "")
        )
        if not any(
            (
                old["kind"],
                norm(old["name"]),
                norm(old.get("house") or "")
            ) == key
            for old in candidates
        ):
            candidates.append(candidate)

    if not candidates:
        print("AUTO LOCATION: чітке місце не розпізнано")
        return []

    queries = []

    # Якщо в оголошенні явно вказано населений пункт,
    # шукаємо адресу саме в ньому, а не примусово в Києві.
    explicit_locality = ""
    lowered_text = norm(original)
    for locality in known_localities:
        if re.search(
            r"(?<!\w)" + re.escape(norm(locality)) + r"(?!\w)",
            lowered_text
        ):
            explicit_locality = locality
            break

    explicit_oblast = bool(re.search(
        r"київська\s+область|киевская\s+область",
        lowered_text
    ))

    for candidate in candidates:
        kind = candidate["kind"]
        place = candidate["name"]
        house = candidate.get("house")

        if explicit_locality:
            scope = explicit_locality + ", Київська область"
        elif explicit_oblast:
            scope = "Київська область"
        else:
            scope = "Київ"

        if kind == "address":
            query = f"{place} {house}, {scope}"
        elif kind == "street":
            query = f"{place}, {scope}"
        elif kind == "metro":
            query = f"метро {place}, Київ"
        elif kind == "poi":
            query = f"{place}, {scope}"
        else:
            query = f"{place}, Київська область"

        if query not in queries:
            queries.append(query)

    queries = queries[:10]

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
    inspect_map_geopackage()

    app = web.Application(
        middlewares=[map_cors_middleware]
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

    # Пошук адрес через пошук карти
    app.router.add_get(
        "/api/geocode",
        geocode_address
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

    runner = web.AppRunner(app)
    await runner.setup()

    port = int(os.getenv("PORT", "8080"))

    site = web.TCPSite(
        runner,
        "0.0.0.0",
        port
    )

    await site.start()

    print(f"MAP SERVER STARTED ON PORT {port} ✅")

    return runner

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
