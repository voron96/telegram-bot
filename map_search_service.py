"""Фоновий пошуковий сервіс карти вакансій. Тут карта, а не Telegram-обробник, визначає координати."""
import asyncio
import os
import re
import sqlite3
import unicodedata
import math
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


# Класифікатори й псевдоніми синхронізовані з docs/map-search.js.
MAP_MALL_ALIASES = {
    "республіка": "Respublika Park", "республіка парк": "Respublika Park",
    "ресубліка": "Respublika Park", "respublika": "Respublika Park",
    "respublika park": "Respublika Park",
    "ретровіль": "Ретровіль", "ретровиль": "Ретровіль",
    "блокбастер": "Блокбастер", "лавіна": "Lavina Mall", "лавина": "Lavina Mall",
    "lavina mall": "Lavina Mall",
    "гулівер": "Gulliver", "gulliver": "Gulliver",
    "оушен плаза": "Ocean Plaza", "океан плаза": "Ocean Plaza", "ocean plaza": "Ocean Plaza",
    "караван": "ТРЦ Караван",
    "даринок": "Даринок", "даррінок": "Даринок",
    "бесарабка": "Бессарабський ринок", "бессарабка": "Бессарабський ринок",
    "бесарабський ринок": "Бессарабський ринок",
    "бессарабський ринок": "Бессарабський ринок",
    "бессарабский рынок": "Бессарабський ринок",
    "скаймол": "SkyMall",
    "skymall": "SkyMall", "дрім таун": "Dream Town", "дрімтаун": "Dream Town",
    "dream town": "Dream Town", "рівер молл": "River Mall", "ривер молл": "River Mall",
    "river mall": "River Mall", "cosmo multimall": "Cosmo Multimall",
    "арт молл": "Art Mall", "цум": "ЦУМ", "глобус": "Глобус",
    "метроград": "Метроград", "променада центр": "Променада Центр",
    "аладдін": "Аладдін", "new way": "New Way"
}
MAP_HEALTHCARE_ALIASES = {
    "охматдит": "Охматдит", "оматдит": "Охматдит", "охмадит": "Охматдит",
    "ахматдит": "Охматдит", "феофанія": "Клінічна лікарня Феофанія",
    "феофания": "Клінічна лікарня Феофанія",
    "лікарня феофанія": "Клінічна лікарня Феофанія",
    "олександрівська лікарня": "Олександрівська клінічна лікарня",
    "інститут серця": "Інститут серця", "институт сердца": "Інститут серця"
}
MAP_METRO_NAMES = [
    "Академмістечко", "Житомирська", "Святошин", "Нивки", "Берестейська",
    "Шулявська", "Політехнічний інститут", "Вокзальна", "Університет",
    "Театральна", "Хрещатик", "Арсенальна", "Дніпро", "Гідропарк",
    "Лівобережна", "Дарниця", "Чернігівська", "Лісова", "Сирець",
    "Дорогожичі", "Лук’янівська", "Золоті ворота", "Палац спорту", "Кловська",
    "Печерська", "Звіринецька", "Видубичі", "Славутич", "Осокорки", "Позняки",
    "Харківська", "Вирлиця", "Бориспільська", "Червоний хутір", "Теремки",
    "Іподром", "Виставковий центр", "Васильківська", "Голосіївська",
    "Деміївська", "Либідська", "Палац Україна", "Олімпійська",
    "Площа Українських Героїв", "Майдан Незалежності", "Поштова площа",
    "Контрактова площа", "Тараса Шевченка", "Почайна", "Оболонь",
    "Мінська", "Героїв Дніпра"
]
MAP_LOCATION_FORM_ALIASES = {
    "хрещатику": ("Хрещатик", "street"),
    "хрещатика": ("Хрещатик", "street"),
    "освіті": ("Освіти", "street"),
    "освіту": ("Освіти", "street"),
    "березняках": ("Березняки", "area"),
    "березняків": ("Березняки", "area"),
    "троєщині": ("Троєщина", "area"),
    "троещине": ("Троєщина", "area"),
    "оболоні": ("Оболонь", "area"),
    "позняках": ("Позняки", "area"),
    "осокорках": ("Осокорки", "area"),
    "дарниці": ("Дарниця", "area"),
    "нивках": ("Нивки", "area"),
    "святошині": ("Святошин", "area"),
    "печерську": ("Печерськ", "area"),
    "соломянці": ("Солом’янка", "area"),
    "виноградарі": ("Виноградар", "area"),
    "бортничах": ("Бортничі", "area"),
    "лісовому": ("Лісовий масив", "area"),
    "хрещатик": ("Хрещатик", "street"),
    "освіти": ("Освіти", "street")
}
MAP_METRO_ALIASES = {
    "лукяновку": "Лук’янівська", "лукянівку": "Лук’янівська",
    "лукьяновку": "Лук’янівська", "лукяновка": "Лук’янівська",
    "лукьяновка": "Лук’янівська", "лукянівка": "Лук’янівська",
    "бориспільськку": "Бориспільська", "бориспільську": "Бориспільська",
    "бориспольскую": "Бориспільська", "лісову": "Лісова", "лісовой": "Лісова",
    "позняках": "Позняки", "позняків": "Позняки",
    "осокорках": "Осокорки", "осокорків": "Осокорки",
    "дорогожичи": "Дорогожичі", "левобережная": "Лівобережна",
    "лесная": "Лісова", "позняки": "Позняки",
    "васильковская": "Васильківська", "теремки": "Теремки",
    "выдубичи": "Видубичі", "золотые ворота": "Золоті ворота",
    "дворец спорта": "Палац спорту", "дружбы народов": "Звіринецька",
    "площадь льва толстого": "Площа Українських Героїв",
    "площадь украинских героев": "Площа Українських Героїв",
    "минская": "Мінська", "оболонь": "Оболонь", "почайна": "Почайна",
    "петровка": "Почайна", "героев днепра": "Героїв Дніпра"
}

def map_norm(value):
    value = unicodedata.normalize("NFKC", str(value or "")).casefold().replace("ё", "е")
    value = re.sub(r"[’'ʼ]", "", value)
    value = re.sub(r"[-‐‑‒–—]", " ", value)
    return re.sub(r"[^a-zа-яіїєґ0-9]+", " ", value).strip()

def map_russian_street_variant(value):
    """Додаткове українське написання російської назви для пошукових провайдерів."""
    value = map_norm(value)
    if not value or not re.search(r"[ыэёъ]|ии$", value):
        return ""
    value = re.sub(r"ии$", "ії", value)
    value = value.replace("ы", "і").replace("и", "і")
    value = value.replace("э", "е").replace("ё", "йо").replace("ъ", "")
    return map_norm(value)


def map_name_matches(found, wanted):
    found, wanted = map_norm(found), map_norm(wanted)
    if not found or not wanted:
        return False
    if found == wanted or found.startswith(wanted + " ") or found.endswith(" " + wanted) or (" " + wanted + " ") in (" " + found + " "):
        return True
    def close_word(a, b):
        if a == b:
            return True
        if abs(len(a) - len(b)) > 1:
            return False
        i = j = errors = 0
        while i < len(a) and j < len(b):
            if a[i] == b[j]:
                i += 1
                j += 1
            else:
                errors += 1
                if errors > 1:
                    return False
                if len(a) > len(b):
                    i += 1
                elif len(b) > len(a):
                    j += 1
                else:
                    i += 1
                    j += 1
        return errors + int(i < len(a) or j < len(b)) <= 1
    return all(any(close_word(word, candidate) for candidate in found.split()) for word in wanted.split())

def map_item_type(item):
    return " ".join(str(item.get(key) or "") for key in ("resultType", "objectClass", "addressType")).casefold()

def map_is_street(item):
    return any(x in map_item_type(item) for x in ("street", "road", "residential", "highway", "pedestrian", "living_street"))

def map_is_settlement(item):
    return any(x in map_item_type(item) for x in ("city", "town", "village", "municipality", "hamlet", "locality", "administrative", "place"))

def map_is_metro(item):
    lat, lon = float(item.get("lat") or 0), float(item.get("lon") or 0)
    if not (50.20 <= lat <= 50.65 and 30.20 <= lon <= 30.90):
        return False
    typ = map_item_type(item)
    name, label = map_norm(item.get("name")), map_norm(item.get("label"))
    return any(x in typ for x in ("station", "subway", "metro")) or any(
        x in name or x in label for x in ("станція метро", "станция метро", "метро")
    )

def map_is_poi(item):
    return any(x in map_item_type(item) for x in (
        "shop", "mall", "supermarket", "commercial", "retail", "amenity",
        "hospital", "clinic", "pharmacy", "school", "university", "college",
        "kindergarten", "restaurant", "cafe", "cinema", "theatre", "museum",
        "attraction", "tourism", "leisure", "park", "sports", "stadium",
        "station", "bus_station", "railway", "public_transport", "bank", "atm",
        "post_office", "fuel", "marketplace", "office", "healthcare", "building"
    ))

def map_best_match(results, requested, predicate=None):
    matches = []
    for item in results:
        name = item.get("name") or item.get("street") or item.get("label")
        if (map_name_matches(name, requested) or map_name_matches(item.get("label"), requested)) and (predicate is None or predicate(item)):
            matches.append(item)
    def score(item):
        name, label = map_norm(item.get("name")), map_norm(item.get("label"))
        return (100 if name == map_norm(requested) else 70 if map_name_matches(name, requested) else 0) + (60 if label == map_norm(requested) else 35 if map_name_matches(label, requested) else 0) + (10 if map_is_poi(item) else 0) + (10 if map_is_settlement(item) else 0) + (5 if map_is_street(item) else 0)
    matches.sort(key=score, reverse=True)
    return matches[0] if matches else None

def map_find_metro_station(results, requested_name):
    """Ті самі правила підтвердження станції, що й у docs/map-search.js."""
    wanted = map_norm(requested_name)
    known_station = any(map_norm(name) == wanted for name in MAP_METRO_NAMES)
    ranked = []

    for item in results:
        typ = map_item_type(item)
        name = map_norm(item.get("name"))
        label = map_norm(item.get("label"))
        exact_name = name == wanted
        label_match = map_name_matches(label, requested_name)
        lat = float(item.get("lat") or 0)
        lon = float(item.get("lon") or 0)
        in_kyiv = 50.20 <= lat <= 50.65 and 30.20 <= lon <= 30.90
        street = map_is_street(item)
        settlement = map_is_settlement(item)
        station_type = any(word in typ for word in (
            "station", "subway", "metro", "railway", "public_transport", "transport"
        ))
        name_match = map_name_matches(name, requested_name) or label_match

        nearby_exact_count = 1
        if exact_name:
            for other in results:
                if other is item or map_norm(other.get("name")) != wanted:
                    continue
                other_lat = float(other.get("lat") or 0)
                other_lon = float(other.get("lon") or 0)
                distance = math.hypot(
                    (lat - other_lat) * 111000,
                    (lon - other_lon) * 111000 * math.cos(math.radians(lat))
                )
                if distance <= 600:
                    nearby_exact_count += 1

        known_station_cluster = known_station and exact_name and nearby_exact_count >= 2
        accepted = (
            in_kyiv and name_match and not street and not settlement
            and (map_is_metro(item) or station_type or known_station_cluster)
        )
        if not accepted:
            reason = (
                "поза межами Києва" if not in_kyiv else
                "визначено як вулицю" if street else
                "визначено як населений пункт" if settlement else
                "назва не збігається" if not name_match else
                "немає ознак станції метро"
            )
        else:
            reason = "ПРИЙНЯТО"

        print("MAP METRO CANDIDATE:", {
            "requested": requested_name,
            "name": str(item.get("name") or "")[:100],
            "label": str(item.get("label") or "")[:180],
            "type": typ[:120], "lat": lat, "lon": lon,
            "exact_name": exact_name, "label_match": label_match,
            "station_type": station_type,
            "nearby_exact_name_count": nearby_exact_count,
            "known_station_cluster": known_station_cluster,
            "accepted": accepted, "reason": reason
        }, flush=True)

        if accepted:
            score = (
                (1000 if exact_name else 0)
                + (300 if map_is_metro(item) else 0)
                + (200 if station_type else 0)
                + (50 if label_match else 0)
            )
            ranked.append((score, item))

    ranked.sort(key=lambda entry: entry[0], reverse=True)
    return ranked[0][1] if ranked else None


def map_exact_respublika_park(item):
    name = map_norm(item.get("name") or "")
    if name.startswith("трц "):
        name = name[4:]
    if name.startswith("тц "):
        name = name[3:]
    return name in ("республіка парк", "respublika park")

async def map_geoapify(session, query, structured=None):
    api_key = os.getenv("GEOAPIFY_API_KEY", "").strip()
    if not api_key:
        return []
    params = {"format": "json", "lang": "uk", "filter": "countrycode:ua",
              "bias": "proximity:30.5234,50.4501", "limit": "20", "apiKey": api_key}
    structured = structured or {}
    if structured.get("name"):
        params["name"] = structured["name"]
    else:
        params["text"] = query
    for key in ("city", "country", "type"):
        if structured.get(key):
            params[key] = structured[key]
    async with session.get("https://api.geoapify.com/v1/geocode/search", params=params) as response:
        if response.status != 200:
            print("MAP SEARCH GEOAPIFY HTTP:", response.status, query, flush=True)
            return []
        data = await response.json()
    output = []
    for raw in data.get("results") or []:
        try:
            lat, lon = float(raw.get("lat") or 0), float(raw.get("lon") or 0)
        except (TypeError, ValueError):
            continue
        if not (49.15 <= lat <= 51.85 and 29.15 <= lon <= 32.25):
            continue
        output.append({
            "lat": lat, "lon": lon, "label": raw.get("formatted") or raw.get("address_line1") or raw.get("name") or query,
            "name": raw.get("name") or raw.get("street") or "", "street": raw.get("street") or "",
            "housenumber": str(raw.get("housenumber") or "").casefold(),
            "city": raw.get("city") or raw.get("town") or raw.get("village") or raw.get("municipality") or "",
            "suburb": raw.get("suburb") or raw.get("district") or "",
            "county": raw.get("county") or "", "resultType": raw.get("result_type") or "",
            "objectClass": " ".join(raw.get("categories") or []),
            "addressType": raw.get("result_type") or "", "source": "geoapify"
        })
    return output

async def map_kyiv_gis(session, street, house):
    if not street:
        return []
    layer = "0" if house else "1"
    fields = "ukrnamef,addrnumb1,full_addr,full_addr_short,district1,addrcond" if house else "objectid,ukrnamef,codetype,districts,opysrozt,type_name"
    where = "ukrnamef = '" + street.replace("'", "''") + "'"
    if house:
        where += " AND addrnumb1 = '" + house.replace("'", "''") + "'"
    params = {"where": where, "outFields": fields, "returnGeometry": "true",
              "outSR": "4326", "resultRecordCount": "20" if house else "50", "f": "json"}
    endpoint = "https://gisserver-stage.kyivcity.gov.ua/mayno/rest/services/KYIV_API/%D0%90%D0%B4%D1%80%D0%B5%D1%81%D0%B8/MapServer/" + layer + "/query"
    async with session.get(endpoint, params=params) as response:
        if response.status != 200:
            return []
        data = await response.json()
    results = []
    for feature in data.get("features") or []:
        attrs, geom = feature.get("attributes") or {}, feature.get("geometry") or {}
        returned = str(attrs.get("ukrnamef") or "").strip()
        if map_norm(returned) != map_norm(street):
            continue
        if house:
            number = str(attrs.get("addrnumb1") or "").casefold().strip()
            if number != house.casefold() or geom.get("x") is None or geom.get("y") is None:
                continue
            lon, lat = float(geom["x"]), float(geom["y"])
            label = attrs.get("full_addr") or attrs.get("full_addr_short") or (returned + ", " + number + ", Київ")
            results.append({"lat": lat, "lon": lon, "label": label, "name": returned, "street": returned,
                "housenumber": number, "city": "Київ", "suburb": attrs.get("district1") or "",
                "resultType": "address", "objectClass": "", "addressType": "address", "source": "kyiv-gis"})
        else:
            points = [p for path in (geom.get("paths") or []) for p in path]
            if not points:
                continue
            lon, lat = points[len(points)//2][:2]
            label = ", ".join(str(v) for v in (returned, attrs.get("opysrozt"), attrs.get("districts"), "Київ") if v)
            results.append({"lat": float(lat), "lon": float(lon), "label": label, "name": returned,
                "street": returned, "city": "Київ", "suburb": attrs.get("districts") or "",
                "resultType": "street", "objectClass": "highway", "addressType": "road", "source": "kyiv-gis"})
    return [x for x in results if 49.15 <= x["lat"] <= 51.85 and 29.15 <= x["lon"] <= 32.25]

async def map_dictionary(session, street, house):
    try:
        async with session.post("http://127.0.0.1:" + str(MAP_PORT) + "/api/kyiv-dictionary-search",
                                json={"street": street, "house": house}) as response:
            data = await response.json()
        result = data.get("result") or {}
        if not data.get("found") or not result:
            return None
        return {"lat": float(result["lat"]), "lon": float(result["lon"]),
            "label": result.get("label") or street, "name": result.get("name") or result.get("street") or street,
            "street": result.get("street") or street, "housenumber": str(result.get("housenumber") or house).casefold(),
            "city": "Київ", "resultType": result.get("resultType") or "dictionary_street",
            "objectClass": "", "addressType": result.get("resultType") or "dictionary_street",
            "source": "kyiv_dictionary", "exact": result.get("exact"), "message": result.get("message")}
    except Exception as error:
        print("MAP SEARCH DICTIONARY ERROR:", repr(error), flush=True)
        return None


async def resolve_pending_vacancy(request_id, search_address, chat_id=None, message_id=None):
    """Фоновий пошук використовує ті самі типи запитів, псевдоніми й правила відбору, що й режим перегляду."""
    try:
        with sqlite3.connect(MAP_DB) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT text, message_timestamp FROM pending_map_requests WHERE request_id = ?", (request_id,)).fetchone()
        if not row:
            return
        original = str(search_address or "").strip()
        with sqlite3.connect(MAP_DB) as db:
            db.execute("UPDATE pending_map_requests SET search_address = ? WHERE request_id = ?", (original, request_id))

        query = original
        locality_match = re.search(r",\s*([^,]+?)(?:,\s*Київська область)?$", query, re.IGNORECASE)
        requested_locality = locality_match.group(1).strip() if locality_match else ""
        if locality_match:
            query = query[:locality_match.start()].strip()

        explicit_metro = bool(re.match(r"^(?:станція метро|станция метро|метро)\s*", query, re.I))
        explicit_city = bool(re.match(r"^(?:місто|м\.|село|селище|смт)\s*", query, re.I))
        explicit_street = bool(re.match(r"^(?:вулиця|вул\.?|улица|ул\.?|проспект|просп\.?|пр-т|бульвар|б-р|провулок|пров\.?|площа|пл\.?)\s*", query, re.I))
        explicit_housing = bool(re.search(r"(?:^|\s)(?:жк\.?|житловий комплекс)(?:\s|$)", query, re.I))
        explicit_healthcare = bool(re.search(r"(?:^|\s)(?:лікарня|клінічна лікарня|поліклініка|клініка|госпіталь|медичний центр|медцентр)(?:\s|$)", query, re.I))
        explicit_mall = bool(re.search(r"(?:^|\s)(?:трц|тц|торговий центр|торговельний центр|shopping mall)(?:\s|$)", query, re.I))

        query = re.sub(r"^(?:станція метро|станция метро|метро|місто|м\.|село|селище|смт|трц|тц|торговий центр|торговельний центр|shopping mall|жк\.?|житловий комплекс|лікарня|клінічна лікарня|поліклініка|клініка|госпіталь|медичний центр|медцентр|вулиця|вул\.?|улица|ул\.?|проспект|просп\.?|пр-т|бульвар|б-р|провулок|пров\.?|площа|пл\.?)\s*", "", query, flags=re.I).strip()
        query = re.sub(r"\s+(?:станція метро|станция метро|метро|місто|село|селище|смт|трц|тц|торговий центр|торговельний центр|shopping mall|житловий комплекс|клінічна лікарня|медичний центр|поліклініка|лікарня|клініка|госпіталь|медцентр|жк\.?|вулиця|вул\.?|улица|ул\.?|проспект|просп\.?|бульвар|провулок|площа)\s*$", "", query, flags=re.I).strip()

        house_match = re.search(r"(?:^|\s|,)(\d+[а-яa-z]?(?:/\d+[а-яa-z]?)?)\s*$", query, re.I)
        requested_house = house_match.group(1).casefold() if house_match else ""
        place_name = query[:house_match.start()].strip(" ,") if house_match else query.strip(" ,")
        normalized_name = map_norm(place_name)

        location_form = MAP_LOCATION_FORM_ALIASES.get(normalized_name)
        location_kind = location_form[1] if location_form else ""
        if location_form:
            place_name = location_form[0]
            normalized_name = map_norm(place_name)
            if location_kind == "street":
                explicit_street = True

        requested_mall = "" if explicit_housing else MAP_MALL_ALIASES.get(normalized_name, "")
        requested_healthcare = MAP_HEALTHCARE_ALIASES.get(normalized_name, "")
        metro_name = MAP_METRO_ALIASES.get(normalized_name, "")
        if not metro_name:
            metro_name = next((name for name in MAP_METRO_NAMES if map_norm(name) == normalized_name), "")
        if requested_mall:
            place_name = requested_mall
        if requested_healthcare:
            place_name = requested_healthcare
        if metro_name:
            place_name = metro_name

        is_address = bool(requested_house or explicit_street)
        is_area_query = location_kind == "area"
        is_metro_query = not explicit_city and not explicit_street and not requested_house and bool(explicit_metro or metro_name)
        is_healthcare_query = bool(explicit_healthcare or requested_healthcare)
        is_housing_query = bool(explicit_housing)
        is_mall_query = not explicit_housing and bool(requested_mall or explicit_mall)
        is_settlement_query = explicit_city

        timeout = aiohttp.ClientTimeout(total=12)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            selected = None
            results = []

            if is_address:
                street_query = place_name
                locality_is_kyiv = not requested_locality or map_norm(requested_locality) in {"київ", "киев", "kyiv", "kiev"}
                if locality_is_kyiv:
                    russian_variant = map_russian_street_variant(street_query)
                    search_variants = [street_query]
                    if russian_variant and russian_variant != map_norm(street_query):
                        search_variants.append(russian_variant)

                    provider_jobs = []
                    for variant in search_variants:
                        provider_jobs.extend([
                            map_kyiv_gis(session, variant, requested_house),
                            map_geoapify(
                                session,
                                variant + (" " + requested_house if requested_house else "") + ", Київ"
                            )
                        ])
                    provider_results = await asyncio.gather(*provider_jobs, return_exceptions=True)
                    for provider_result in provider_results:
                        if isinstance(provider_result, list):
                            results.extend(provider_result)
                        elif isinstance(provider_result, Exception):
                            print("MAP SEARCH PROVIDER ERROR:", repr(provider_result), flush=True)
                else:
                    results = await map_geoapify(session, original)

                if requested_house:
                    for item in results:
                        street_match = map_name_matches(item.get("street"), street_query) or map_name_matches(item.get("name"), street_query)
                        if street_match and str(item.get("housenumber") or "").casefold() == requested_house:
                            selected = item
                            break
                else:
                    selected = map_best_match(results, street_query, map_is_street)

                if not selected and locality_is_kyiv:
                    selected = await map_dictionary(session, street_query, requested_house)
                    if not selected:
                        russian_variant = map_russian_street_variant(street_query)
                        if russian_variant and russian_variant != map_norm(street_query):
                            selected = await map_dictionary(session, russian_variant, requested_house)

            elif is_area_query:
                # Район/масив шукаємо як окремий географічний об'єкт,
                # не дозволяємо POI або місту підмінити район.
                results = await map_geoapify(
                    session, place_name + ", Kyiv, Ukraine"
                )
                wanted_area = map_norm(place_name)
                area_candidates = []
                for item in results:
                    typ = map_item_type(item)
                    name = map_norm(item.get("name"))
                    label_first = map_norm(str(item.get("label") or "").split(",")[0])
                    suburb = map_norm(item.get("suburb") or "")
                    county = map_norm(item.get("county") or "")
                    area_type = any(word in typ for word in (
                        "district", "suburb", "neighbourhood", "neighborhood",
                        "quarter", "borough", "city_district"
                    ))
                    exact_area = (
                        name == wanted_area or label_first == wanted_area
                        or suburb == wanted_area or county == wanted_area
                    )
                    accepted = (
                        exact_area and area_type
                        and not map_is_metro(item)
                        and not map_is_settlement(item)
                        and not map_is_street(item)
                        and not map_is_poi(item)
                    )
                    print("MAP AREA CANDIDATE:", {
                        "requested": place_name,
                        "name": item.get("name"),
                        "label": str(item.get("label") or "")[:180],
                        "type": typ[:120],
                        "suburb": item.get("suburb"),
                        "county": item.get("county"),
                        "accepted": accepted
                    }, flush=True)
                    if accepted:
                        score = 100 if name == wanted_area else 50 if label_first == wanted_area else 25
                        area_candidates.append((score, item))
                area_candidates.sort(key=lambda pair: pair[0], reverse=True)
                selected = area_candidates[0][1] if area_candidates else None

            elif is_metro_query:
                results = await map_geoapify(session, original, {
                    "name": place_name, "city": "Kyiv", "country": "Ukraine", "type": "amenity"
                })
                # Не вважаємо наявність будь-якої станції достатньою:
                # Geoapify може повернути іншу станцію з непорожньою відповіддю.
                selected = map_find_metro_station(results, place_name)
                if not selected:
                    # Резервний текстовий запит повторює запит ручної карти.
                    text_results = await map_geoapify(
                        session, "станція метро " + place_name + ", Київ"
                    )
                    results.extend(text_results)
                    selected = map_find_metro_station(results, place_name)

            elif is_settlement_query:
                results = await map_geoapify(session, place_name + ", Україна", {"type": "city"})
                selected = map_best_match(results, place_name, map_is_settlement)

            elif is_healthcare_query:
                results = await map_geoapify(session, original, {
                    "name": place_name, "city": "Kyiv", "country": "Ukraine", "type": "amenity"
                })
                def healthcare_match(item):
                    typ = map_item_type(item)
                    category = any(word in typ for word in ("healthcare", "hospital", "clinic", "doctors", "dentist", "medical"))
                    exact_alias = bool(requested_healthcare) and (
                        map_name_matches(item.get("name"), place_name) or map_name_matches(item.get("label"), place_name)
                    )
                    return (category or exact_alias) and not map_is_metro(item) and not map_is_settlement(item) and not map_is_street(item)
                selected = map_best_match(results, place_name, healthcare_match)

            elif is_housing_query:
                results = await map_geoapify(session, original, {
                    "name": place_name, "city": "Kyiv", "country": "Ukraine"
                })
                def housing_match(item):
                    raw_name = map_norm(item.get("name"))
                    raw_label = map_norm(item.get("label"))
                    name_match = re.match(r"^(?:жк|житловий комплекс) (.+)$", raw_name)
                    label_match = re.search(r"(?:^| )(?:жк|житловий комплекс) (.+)$", raw_label)
                    has_prefix = bool(name_match)
                    housing_name = name_match.group(1) if name_match else ""
                    label_name = label_match.group(1) if label_match else ""
                    typ = map_item_type(item)
                    category = any(word in typ for word in ("building", "residential", "apartments", "house"))
                    looks_like_construction = raw_name.startswith(("будівництво", "будмайданчик", "майданчик"))
                    return has_prefix and (
                        map_name_matches(housing_name, place_name) or map_name_matches(label_name, place_name)
                    ) and not looks_like_construction and not map_is_metro(item) and not map_is_settlement(item) and not map_is_street(item) and (
                        category or "amenity" in typ or not typ
                    )
                selected = map_best_match(results, place_name, housing_match)

            elif is_mall_query:
                if requested_mall == "Respublika Park":
                    # Та сама послідовність запитів і та сама перевірка назви, що в режимі перегляду.
                    results = await map_geoapify(session, "Республіка Парк, Київ", {
                        "name": "Республіка Парк", "city": "Kyiv", "country": "Ukraine", "type": "amenity"
                    })
                    selected = next((item for item in results if map_exact_respublika_park(item)
                                     and not map_is_metro(item) and not map_is_settlement(item) and not map_is_street(item)), None)
                    mall_queries = [
                        "ЖК Республіка, Київ",
                        "Respublika Park, Кільцева дорога, 1, Київ",
                        "ТРЦ Respublika Park, Київ",
                        "Respublika Park shopping mall, Kyiv, Ukraine",
                        "Республіка Парк, Київ",
                        "Respublika Park, Теремки, Київ"
                    ]
                    for mall_query in mall_queries:
                        if selected:
                            break
                        batch = await map_geoapify(session, mall_query)
                        results.extend(batch)
                        selected = next((item for item in batch if map_exact_respublika_park(item)
                                         and not map_is_metro(item) and not map_is_settlement(item) and not map_is_street(item)), None)
                else:
                    canonical = requested_mall or place_name
                    results = await map_geoapify(session, canonical + ", Київ", {
                        "name": canonical, "city": "Kyiv", "country": "Ukraine", "type": "amenity"
                    })

                    if canonical in ("Даринок", "Бессарабський ринок"):
                        def is_kyiv_named_market(item):
                            try:
                                lat = float(item.get("lat") or 0)
                                lon = float(item.get("lon") or 0)
                            except (TypeError, ValueError):
                                return False
                            if not (50.20 <= lat <= 50.65 and 30.20 <= lon <= 30.90):
                                return False
                            candidate_text = map_norm(
                                str(item.get("name") or "") + " " + str(item.get("label") or "")
                            )
                            if canonical == "Даринок":
                                name_match = any(token in candidate_text for token in ("даринок", "даррінок", "darynok", "daryn"))
                            else:
                                name_match = any(token in candidate_text for token in ("бесараб", "бессараб", "bessarab"))
                            return name_match and map_is_poi(item) and not (
                                map_is_metro(item) or map_is_settlement(item) or map_is_street(item)
                            )

                        selected = next((item for item in results if is_kyiv_named_market(item)), None)
                        if not selected:
                            market_queries = (
                                ("Даринок, Київ, Україна", "Darynok Market, Kyiv, Ukraine", "ринок Даринок Київ")
                                if canonical == "Даринок" else
                                ("Бессарабський ринок, Київ, Україна", "Bessarabsky Market, Kyiv, Ukraine", "Бесарабський ринок, Київ")
                            )
                            for market_query in market_queries:
                                batch = await map_geoapify(session, market_query)
                                results.extend(batch)
                                selected = next((item for item in batch if is_kyiv_named_market(item)), None)
                                if selected:
                                    break
                        print("MAP KYIV MARKET SEARCH:", {
                            "requested": canonical,
                            "selected": bool(selected),
                            "candidates": [{
                                "name": item.get("name"), "label": item.get("label"),
                                "lat": item.get("lat"), "lon": item.get("lon")
                            } for item in results if is_kyiv_named_market(item)][:8]
                        }, flush=True)
                    else:
                        selected = map_best_match(results, canonical, lambda item: (
                            (any(word in map_item_type(item) for word in ("shopping_mall", "mall", "commercial", "retail")) or map_is_poi(item))
                            and not map_is_metro(item) and not map_is_settlement(item) and not map_is_street(item)
                        ))

            else:
                # Послідовність як у ручному пошуку:
                # населений пункт -> POI -> вулиця -> останній точний об'єкт.
                search_query = original
                if not requested_locality:
                    search_query = original + ", Київ"
                results = await map_geoapify(session, search_query)

                if not explicit_street:
                    selected = map_best_match(results, place_name, map_is_settlement)

                if not selected:
                    selected = map_best_match(results, place_name, lambda item: (
                        map_is_poi(item) and not map_is_metro(item)
                        and not map_is_settlement(item) and not map_is_street(item)
                    ))

                if not selected and not explicit_housing:
                    selected = map_best_match(results, place_name, map_is_street)

                if not selected and not explicit_housing:
                    selected = map_best_match(results, place_name, lambda item: (
                        not map_is_metro(item) and not map_is_settlement(item)
                        and not map_is_street(item)
                    ))

            if not selected:
                print("MAP SEARCH FAILED:", {
                    "request_id": request_id, "query": original,
                    "query_type": "address" if is_address else "mall" if is_mall_query else
                                  "housing" if is_housing_query else "healthcare" if is_healthcare_query else
                                  "area" if is_area_query else "metro" if is_metro_query else
                                  "settlement" if is_settlement_query else "poi",
                    "candidate_count": len(results),
                    "candidates": [{
                        "name": str(item.get("name") or "")[:100],
                        "label": str(item.get("label") or "")[:180],
                        "type": map_item_type(item)[:120],
                        "lat": item.get("lat"), "lon": item.get("lon")
                    } for item in results[:8]]
                }, flush=True)
                await asyncio.sleep(8)
                with sqlite3.connect(MAP_DB) as db:
                    still_pending = db.execute("SELECT 1 FROM pending_map_requests WHERE request_id = ?", (request_id,)).fetchone()
                if still_pending:
                    create_background_task(resolve_pending_vacancy(request_id, search_address, chat_id, message_id))
                return

            latitude, longitude = float(selected["lat"]), float(selected["lon"])
            if not (49.15 <= latitude <= 51.85 and 29.15 <= longitude <= 32.25):
                print("MAP SEARCH REJECTED OUTSIDE REGION:", original, latitude, longitude, flush=True)
                return

            auto_save_at = float(row["message_timestamp"] or datetime.utcnow().timestamp()) + 60
            label = str(selected.get("label") or original)
            with sqlite3.connect(MAP_DB) as db:
                db.execute("""
                    UPDATE pending_map_requests
                    SET search_address = ?, latitude = ?, longitude = ?, label = ?, auto_save_at = ?
                    WHERE request_id = ?
                """, (original, latitude, longitude, label, auto_save_at, request_id))
            print("MAP SEARCH READY:", {
                "request_id": request_id, "query": original,
                "selected_name": selected.get("name"), "selected_label": label,
                "selected_type": map_item_type(selected), "source": selected.get("source"),
                "lat": latitude, "lon": longitude, "auto_save_at": auto_save_at
            }, flush=True)
    except Exception as error:
        print("MAP SEARCH ERROR:", request_id, repr(error), flush=True)
