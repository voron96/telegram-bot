"""Фоновий пошуковий сервіс карти вакансій. Тут карта, а не Telegram-обробник, визначає координати."""
import asyncio
import os
import re
import sqlite3
import aiohttp
from datetime import datetime

MAP_DB = "/data/markers.db"
MAP_PORT = int(os.getenv("PORT", "8080"))

background_tasks = set()

def create_background_task(coro):
    task = asyncio.create_task(coro)
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)
    return task

async def map_search_resolve_pending_vacancy(request_id, search_address, chat_id=None, message_id=None):
    """Фоновий пошуковий механізм карти: отримує текст і повертає координати для автозбереження."""
    try:
        with sqlite3.connect(MAP_DB) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT text, message_timestamp FROM pending_map_requests WHERE request_id = ?", (request_id,)).fetchone()
        if not row:
            return
        with sqlite3.connect(MAP_DB) as db:
            db.execute("UPDATE pending_map_requests SET search_address = ? WHERE request_id = ?", (search_address, request_id))

        # Розбираємо адресу окремо від населеного пункту.
        # Для міст області не використовуємо київський словник вулиць.
        import unicodedata

        def address_norm(value):
            value = unicodedata.normalize("NFKC", str(value or "")).casefold()
            value = value.replace("ё", "е")
            value = re.sub(r"[’'`]", "", value)
            value = re.sub(r"[^a-zа-яіїєґ0-9]", "", value)
            return value

        locality_match = re.search(
            r",\s*([^,]+?)(?:,\s*Київська область)?$",
            search_address,
            re.IGNORECASE
        )
        requested_locality = locality_match.group(1).strip() if locality_match else ""
        address_part = search_address[:locality_match.start()].strip() if locality_match else search_address

        house_match = re.search(
            r"(?:\s+|,\s*)(\d+[а-яa-z]?(?:[-/]\d+[а-яa-z]?)?)\s*$",
            address_part,
            re.IGNORECASE
        )
        requested_house = house_match.group(1).lower() if house_match else ""
        street_query = address_part[:house_match.start()].strip() if house_match else address_part
        street_query = re.sub(
            r"^(?:вулиця|вул\.?|улица|ул\.?)\s*",
            "",
            street_query,
            flags=re.IGNORECASE
        ).strip()

        # Для неадресних об'єктів фіксуємо саме шукану назву.
        # Географічний суфікс (", Київ") не є частиною назви.
        expected_object_name = re.sub(
            r"^(?:(?:метро|станція метро|ст\.?\s*м\.?|ТРЦ|ТЦ|"
            r"торговий центр|торговельний центр)\s+)",
            "",
            address_part,
            flags=re.IGNORECASE
        ).strip().strip(' «»"')
        # "ЖК" / "житловий комплекс" — тип об'єкта, а не частина його назви.
        # Позначення може стояти як перед назвою, так і після неї.
        def object_name_norm(value):
            value = str(value or "").strip().strip(' «»"')
            value = re.sub(
                r"^(?:жк|житловий комплекс)\s+",
                "",
                value,
                flags=re.IGNORECASE
            )
            value = re.sub(
                r"\s+(?:жк|житловий комплекс)\.?$",
                "",
                value,
                flags=re.IGNORECASE
            )
            return address_norm(value)

        expected_object_norm = object_name_norm(expected_object_name)

        # Відомі варіанти написання Вишневого в геокодерах.
        locality_variants = {
            "київ": {"київ", "киев", "kyiv", "kiev"},
            "вишневе": {"вишневе", "вишнево", "vyshneve", "vishneve"},
            "ірпінь": {"ірпінь", "ирпень", "irpin"},
            "бровари": {"бровари", "бровары", "brovary"},
            "бориспіль": {"бориспіль", "борисполь", "boryspil", "borispol"},
            "вишгород": {"вишгород", "вышгород", "vyshhorod", "vyshgorod"},
            "буча": {"буча", "bucha"},
            "боярка": {"боярка", "boyarka"},
            "васильків": {"васильків", "васильков", "vasylkiv"},
            "обухів": {"обухів", "обухов", "obukhiv"},
            "гатне": {"гатне", "гатное", "hatne", "gatne"},
        }
        requested_locality_norm = address_norm(requested_locality)
        expected_locality_names = locality_variants.get(
            requested_locality_norm,
            {requested_locality_norm} if requested_locality_norm else set()
        )

        is_street_search = bool(
            requested_house or re.match(
                r"^(?:вулиця|вул\.?|улица|ул\.?)\s*",
                search_address,
                re.IGNORECASE
            )
        )

        latitude = longitude = None
        label = search_address

        # Київський довідник дозволено використовувати лише для адрес Києва.
        if is_street_search and (
            not requested_locality or
            requested_locality_norm in {"київ", "киев", "kyiv", "kiev"}
        ):
            try:
                dictionary_street = street_query
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
                    async with session.post(
                        f"http://127.0.0.1:{MAP_PORT}/api/kyiv-dictionary-search",
                        json={"street": dictionary_street, "house": requested_house}
                    ) as response:
                        data = await response.json()
                        result = data.get("result") or {}
                        print("MAP SEARCH DICTIONARY RESULT:", {
                            "request_id": request_id,
                            "query": search_address,
                            "http_status": response.status,
                            "found": data.get("found"),
                            "match_type": result.get("matchType"),
                            "result_type": result.get("resultType"),
                            "exact": result.get("exact"),
                            "message": result.get("message"),
                            "label": result.get("label")
                        }, flush=True)
                        house_message = str(result.get("message") or "").casefold()
                        nearby_house_estimate = (
                            "між сусідніми адресами" in house_message
                            or "найближчого будинку" in house_message
                        )
                        if data.get("found") and (
                            result.get("matchType") == "exact"
                            and (
                                not requested_house
                                or result.get("exact") is True
                                or (
                                    result.get("resultType") == "dictionary_address"
                                    and nearby_house_estimate
                                )
                            )
                        ):
                            latitude, longitude = float(result["lat"]), float(result["lon"])
                            label = str(result.get("label") or search_address)
                        elif data.get("found"):
                            print(
                                "MAP SEARCH DICTIONARY: будинок не точний, шукаємо точний результат у Geoapify",
                                search_address, flush=True
                            )
            except Exception as error:
                print("MAP SEARCH DICTIONARY ERROR:", repr(error), flush=True)

        # Geoapify — резервний провайдер. Приймаємо лише результат,
        # де збігаються вулиця, номер будинку (якщо він є) та населений пункт.
        if latitude is None or longitude is None:
            api_key = os.getenv("GEOAPIFY_API_KEY", "").strip()
            if api_key:
                params = {
                    "text": search_address,
                    "format": "json",
                    "lang": "uk",
                    "filter": "countrycode:ua",
                    "bias": "proximity:30.5234,50.4501",
                    "limit": "20",
                    "apiKey": api_key
                }
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
                    async with session.get("https://api.geoapify.com/v1/geocode/search", params=params) as response:
                        data = await response.json() if response.status == 200 else {}
                        geoapify_results = data.get("results") or []
                        rejected = {"outside_kyiv_region": 0, "street_mismatch": 0,
                                    "house_mismatch": 0, "locality_mismatch": 0,
                                    "object_name_mismatch": 0}
                        print("MAP SEARCH GEOAPIFY RESPONSE:", {
                            "request_id": request_id,
                            "query": search_address,
                            "http_status": response.status,
                            "result_count": len(geoapify_results)
                        }, flush=True)
                        if response.status == 200:
                            for item in geoapify_results:
                                lat = float(item.get("lat") or 0)
                                lon = float(item.get("lon") or 0)
                                if not (49.15 <= lat <= 51.85 and 29.15 <= lon <= 32.25):
                                    rejected["outside_kyiv_region"] += 1
                                    continue

                                # Geoapify не завжди заповнює поле "street":
                                # для тієї самої вулиці назва може бути в "name"
                                # або на початку "formatted". Перевіряємо ці поля,
                                # але вимагаємо повну нормалізовану назву вулиці.
                                provider_street_fields = [
                                    item.get("street"),
                                    item.get("name"),
                                    str(item.get("formatted") or "").split(",")[0]
                                ]
                                requested_street_norm = address_norm(street_query)
                                street_matches = bool(
                                    requested_street_norm and any(
                                        requested_street_norm in address_norm(value)
                                        for value in provider_street_fields
                                        if value
                                    )
                                )
                                if is_street_search and not street_matches:
                                    rejected["street_mismatch"] += 1
                                    continue

                                if requested_house:
                                    provider_house = str(item.get("housenumber") or "").lower()
                                    if provider_house != requested_house:
                                        rejected["house_mismatch"] += 1
                                        continue

                                # Для POI/метро/ТРЦ приймаємо лише точну назву,
                                # а не схожий об'єкт із додатковими словами.
                                # "Республіка" не може збігтися з
                                # "Республіка Білорусь".
                                if not is_street_search and not requested_house:
                                    provider_name = str(item.get("name") or "").strip()
                                    formatted_first_part = str(
                                        item.get("formatted") or ""
                                    ).split(",")[0].strip()
                                    accepted_names = {
                                        object_name_norm(value)
                                        for value in (provider_name, formatted_first_part)
                                        if value
                                    }
                                    if (
                                        not expected_object_norm
                                        or expected_object_norm not in accepted_names
                                    ):
                                        rejected["object_name_mismatch"] += 1
                                        continue

                                if expected_locality_names:
                                    locality_fields = [
                                        item.get("city"), item.get("suburb"),
                                        item.get("district"), item.get("county"),
                                        item.get("municipality")
                                    ]
                                    provider_localities = {
                                        address_norm(value) for value in locality_fields if value
                                    }
                                    formatted = address_norm(item.get("formatted") or "")
                                    locality_matches = bool(
                                        expected_locality_names & provider_localities
                                    ) or any(
                                        name and name in formatted
                                        for name in expected_locality_names
                                    )
                                    if not locality_matches:
                                        rejected["locality_mismatch"] += 1
                                        continue

                                latitude, longitude = lat, lon
                                label = str(item.get("formatted") or search_address)
                                print("MAP SEARCH GEOAPIFY ACCEPTED:", {
                                    "request_id": request_id,
                                    "query": search_address,
                                    "label": label,
                                    "lat": latitude,
                                    "lon": longitude
                                }, flush=True)
                                break
                        if latitude is None or longitude is None:
                            print("MAP SEARCH GEOAPIFY NO MATCH:", {
                                "request_id": request_id,
                                "query": search_address,
                                "rejected": rejected
                            }, flush=True)

        if latitude is None or longitude is None:
            with sqlite3.connect(MAP_DB) as db:
                db.execute("UPDATE pending_map_requests SET search_address = ? WHERE request_id = ?", (search_address, request_id))
            print("MAP SEARCH FAILED:", {
                "request_id": request_id,
                "reason": "no_provider_returned_acceptable_coordinates",
                "original_text": str(row["text"] or ""),
                "extracted_query": search_address,
                "provider_diagnostics": "see dictionary and Geoapify diagnostics above"
            }, flush=True)
            await asyncio.sleep(8)
            with sqlite3.connect(MAP_DB) as db:
                still_pending = db.execute(
                    "SELECT 1 FROM pending_map_requests WHERE request_id = ?",
                    (request_id,)
                ).fetchone()
            if still_pending:
                create_background_task(
                    map_search_resolve_pending_vacancy(request_id, search_address, chat_id, message_id)
                )
            return
        if not (49.15 <= latitude <= 51.85 and 29.15 <= longitude <= 32.25):
            print("MAP SEARCH: координати поза Києвом та областю", flush=True)
            return

        auto_save_at = float(row["message_timestamp"] or datetime.utcnow().timestamp()) + 60
        with sqlite3.connect(MAP_DB) as db:
            db.execute("""
                UPDATE pending_map_requests
                SET search_address = ?, latitude = ?, longitude = ?, label = ?, auto_save_at = ?
                WHERE request_id = ?
            """, (search_address, latitude, longitude, label, auto_save_at, request_id))
        print("MAP SEARCH READY:", {"request_id": request_id, "address": search_address,
              "lat": latitude, "lon": longitude, "auto_save_at": auto_save_at}, flush=True)

    except Exception as error:
        print("MAP SEARCH ERROR:", request_id, repr(error), flush=True)
