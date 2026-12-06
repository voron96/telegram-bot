"""Єдиний серверний пошук адрес і розпізнавання місць в оголошеннях.

Цей модуль винесений з bot.py без зміни алгоритмів.
Бот і Mini App використовують HTTP-обробник geocode_address.
"""

import asyncio
import os
import html
import unicodedata
import regex as re
import aiohttp

from difflib import SequenceMatcher
from aiohttp import web


async def geocode_address(request):
    import unicodedata
    from difflib import SequenceMatcher

    try:
        query = request.query.get("text", "").strip()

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
                r"\b(київ|киев|kyiv|kiev|україна|ukraine)\b",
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

        house_match = re.search(
            r"(?<!\d)(\d{1,4}[a-zа-яіїєґ]?"
            r"(?:[-/]\d{1,4}[a-zа-яіїєґ]?)?)(?!\d)",
            query_norm
        )

        requested_house = house_match.group(1) if house_match else None

        street_query = query_norm

        if requested_house:
            street_query = normalize(
                query_norm.replace(requested_house, " ")
            )

        # Старі назви київських вулиць: використовуємо той самий
        # перевірений словник, що й у Mini App. Номер будинку зберігаємо.
        KYIV_STREET_ALIASES = {
            "амурська": "Академіка Книшова",
            "екскаваторна": "Авіаконструктора Петра Балабуєва",
            "андрія бубнова": "Маричанська",
            "гайдара": "Сім’ї Прахових",
            "профінтерну": "Забайківська",
            "онуфрія трутенка": "Михайла Максимовича",
            "тельмана": "Німецька",
            "дніпродзержинська": "Кам’янська",
            "жданова": "Варвари Маслюченко",
            "ілліча": "Юрія Пасхаліна",
            "комуністична": "Трипільська",
            "крупської": "Павла Чубинського",
            "євгена харченка стара леніна": "Євгена Харченка",
            "малоземельна": "Алімпія Галика",
            "російська": "Юрія Литвинського",
            "руднєва миколи": "Юрія Шевельова",
            "валентини терешкової": "Святищенська",
            "боженка": "Гійома де Боплана",
            "дзержинського": "Стефана Таранушенка",
            "курнатовського": "Остафія Дашкевича",
            "маршала жукова": "Кубанської України",
            "олександра сабурова": "Сержа Лифаря",
            "павла вірського": "Анатолія Авдієвського",
            "олеко дундича": "Василя Вишиваного",
            "луначарського": "Митрополита Андрея Шептицького",
            "марини раскової": "Євгена Сверстюка",
            "миколи лебедєва": "Юрія Поправки",
            "олександра мильчакова": "Всеволода Нестайка",
            "новоросійська": "Опришківська",
            "олександра бойченка": "Анатолія Солов’яненка",
            "панельна": "Андрія Аболмасова",
            "степана сагайдака": "Євгена Маланюка",
            "серафимовича": "Івана Миколайчука",
            "чудновського": "Григорія Чупринки",
            "возз’єднання": "Соборності",
            "антонова овсієнка": "Володимира Наумовича",
            "омеляна горбачова": "Ґалаґанівська",
            "калінінська": "Юрія Клена",
            "картвелішвілі": "Володимира Покотила",
            "кіровська": "Старицької-Черняхівської",
            "коллонтай": "Дмитра Яворницького",
            "командарма уборевича": "Академіка Єфремова",
            "комісара рикова": "Петра Курінного",
            "костюка": "Професора Ейхельмана",
            "криленка": "Олексія Береста",
            "миколи кузнєцова": "Олеся Бабія",
            "ленінська": "Петра Дорошенка",
            "маршала тухачевського": "Михайла Драй-Хмари",
            "павленка": "Христини Сушко",
            "примакова": "Рейнгольда Глієра",
            "тимофія строкача": "Сім’ї Стешенків",
            "фадєєва": "Анни Ярославни",
            "івана федька": "Володимира Шульгина",
            "якутська": "Родини Бунґе",
            "виборзька": "Олекси Тихого",
            "дніпропетровська": "Новокодацька",
            "івана клименка": "Преображенська",
            "калінінградська": "Гладківська",
            "колективізації": "Джеймса Мейса",
            "петра красикова": "Людмили Проценко",
            "курська": "Генерала Генадія Воробйова",
            "лебедєва кумача": "Миколи Голего",
            "микола лукашевича": "Івана Огієнка",
            "максима горького": "Анатолія Лупиноса",
            "механізаторів": "Генерала Шаповала",
            "михайла мишина": "Сім’ї Ідзиковських",
            "молодогвардійська": "Володимира Сікевича",
            "народного ополчення": "Святослава Хороброго",
            "олександра горовиця": "Василя Барки",
            "миколи островського": "Патріарха Мстислава Скрипника",
            "петра заломова": "Феофіла Яновського",
            "петровського": "Івана Світличного",
            "радянська": "Отця Анатолія Жураковського",
            "миколи скрипника": "Миколи Лукаша",
            "соціалістична": "Левка Мацієвича",
            "фурманова": "Архітектора Кобелева",
            "червонопартизанська": "Братів Зерових",
            "ярослава галана": "Августина Волошина",
            "лайоша гавро": "Йорданська",
            "гамарника": "Квітки Цісик",
            "петра дегтяренка": "Сім’ї Кульженків",
            "павла дибенка": "Сім’ї Шовкоплясів",
            "михайла майорова": "Петра Калнишевського",
            "мате залки": "Олександра Архипенка",
            "павлика морозова": "Академіка Оппокова",
            "полупанова": "Пріорська",
            "червонофлотська": "Федора Максименка",
            "аніщенка": "Левандовська",
            "анрі барбюса": "Василя Тютюнника",
            "івана кудрі": "Джона Маккейна",
            "кіквідзе": "Михайла Бойчука",
            "командарма каменєва": "Петра Болбочана",
            "кутузова": "Генерала Алмазова",
            "ластовського": "Степана Ковніра",
            "патріса лумумби": "Іоанна Павла II",
            "перспективна": "Ігоря Брановицького",
            "сєдовців": "Омелютинська",
            "струтинського": "Болсуновська",
            "фіалека": "Баришівська",
            "василя блюхера": "Ігоря Турчина",
            "ванди василевської": "Богдана Гаврилишина",
            "вєтрова": "Назарівська",
            "довнар запольського": "Митрофана Довнар-Запольського",
            "ежена потьє": "Антона Цедіка",
            "желябова": "Марії Капніст",
            "котовського": "Володимира Сальського",
            "кравченка миколи": "Вільгельма Котарбінського",
            "мельникова": "Юрія Іллєнка",
            "невська": "Нивська",
            "софії перовської": "Євгенії Мірошниченко",
            "вільгельма піка": "Ружинська",
            "подвойського": "Юрія Глушка",
            "пугачова": "Академіка Ромоданова",
            "саратовська": "Павла Вірського",
            "смирнова ласточкіна": "Вознесенський узвіз",
            "галі тимофєєвої": "Провіантська",
            "тимофія шамрила": "Парково-Сирецька",
            "цулукідзе": "Наталі Забіли",
            "цюрупинська": "Георгія Дудника",
            "шевцова": "Василя Макуха",
            "щербакова": "Данила Щербаківського",
            "красноводська": "Хотинська",
            "маршала гречка": "Івана Виговського",
            "артема": "Січових Стрільців",
            "бабушкіна": "Марка Безручка",
            "баумана": "Януша Корчака",
            "байкальська": "Мелітопольська",
            "балакірєва": "Івана Підкови",
            "марії боровиченко": "Віри Ґедройць",
            "бурмистренка": "Оріхуватська",
            "академіка вільямса": "Степана Рудницького",
            "волзька": "Гайдамацька",
            "гвардійська": "Карпатської Січі",
            "маршала говорова": "Генерала Момота",
            "генерала доватора": "Катерини Грушевської",
            "володі дубініна": "Рея Бредбері",
            "єнісейська": "Бузька",
            "жигулівська": "Бескидська",
            "полковника затєвахіна": "Пустинська",
            "іртишська": "Тетерівська",
            "кайсарова": "Холодноярська",
            "камышинська": "Покільська",
            "академіка костичева": "Професора Балінського",
            "олега кошового": "Горяна",
            "ломоносова": "Юлії Здановської",
            "майкопська": "Гетьманська",
            "маршала конєва": "Самійла Кішки",
            "маршала якубовського": "Героїв Маріуполя",
            "маршальська": "Галини Севрук",
            "генерала матикина": "Конча-Заспинська",
            "москвіна": "Івана Фірцака",
            "плещеєва": "Ходосівська",
            "полковника потєхіна": "Виставкова",
            "пролетарська": "Наталії Лотоцької",
            "псковська": "Почаївська",
            "п’ятигорська": "Альпійська",
            "римського корсакова": "Римська",
            "генерала родимцева": "Горіхуватський шлях",
            "сєченова": "Зої Бутенко",
            "юри смолича": "Докії Гуменної",
            "смольна": "Братів Чучупаків",
            "столєтова": "Уласа Самчука",
            "стрілкова": "Олега Дідушка",
            "тихорецька": "Семена Палія",
            "уральська": "Чумацька",
            "адмірала ушакова": "Багринова",
            "холмогорська": "Володимира Самійленка",
            "цілинна": "Португальська",
            "декабристів": "Братства тарасівців",
            "енгельса": "Опанаса Сластіона",
            "іжевська": "Іжкарська",
            "костянтина заслонова": "Геннадія Афанасьєва",
            "канальна": "Гліба Бабіча",
            "кронштадтська": "Володимира Рибака",
            "россошанська": "Отамана Зеленого",
            "славгородська": "Дениса Антіпова",
            "сормовська": "Ісмаїла Гаспринського",
            "челюскінців": "Героїв Зміїного",
            "чернігівська": "Братів Чибінєєвих",
            "чкалова": "Сергія Світославського",
            "біломорська": "Катерини Гандзюк",
            "космонавта волкова": "Космонавта Поповича",
            "драйзера": "Рональда Рейгана",
            "електротехнічна": "Героїв Енергетиків",
            "кисловодська": "Миргородська",
            "кузбаська": "Латвійська",
            "академіка курчатова": "Ореста Левицького",
            "микола матеюка": "Василя Іваниса",
            "матросова": "Опанаса Заливахи",
            "мурманська": "Академіка Кухаря",
            "нахімова": "Квартальна",
            "рибалка натана": "Святодухівська",
            "сєдова": "Чорторийська",
            "ушицька": "Дмитра Захарчука",
            "марини цвєтаєвої": "Олександри Екстер",
            "червоноткацька": "Вінстона Черчилля",
            "перова": "Воскресенський",
            "праці": "Івана Котляревського",
            "астраханська": "Кастуся Калиновського",
            "бажова": "Сергія Набоки",
            "бутлерова академіка": "Роберта Лісовського",
            "волховська": "Енергодарська",
            "двінська": "Дністерська",
            "жмаченка генерала": "Князя Романа Мстиславича",
            "калачівська": "Слобожанська",
            "карбишева генерала": "Ірини Бекешкіної",
            "комбінатна": "Дениса Рачінського",
            "лобачевського": "Княгині Інгігерди",
            "мініна": "Олександра Лазоревського",
            "плеханова": "Бориса Мартоса",
            "сергієнка івана": "Пластова",
            "сєрова валентина": "Сірожупанників",
            "станюковича": "Любові Малої",
            "таганрозька": "Князя Любарта",
            "травнева": "Качина",
            "червонокозацька": "Вінстона Черчилля",
            "визволителів": "Георгія Нарбута",
            "кемеровська": "Гетьмана Данила Апостола",
            "алябеєва": "Гулаків-Артемовських",
            "єрмака": "Михайла Гориня",
            "новикова прибоя": "Ірини Жиленко",
            "совхозна": "Дунайська",
            "тимошенка маршала": "Левка Лук’яненка",
            "цеткін клари": "Дніпрової Чайки",
            "героїв сталінграда": "Володимира Івасюка",
            "глазунова": "Дмитра Годзенка",
            "гастелло миколи": "Бусовогірська",
            "добролюбова": "Володимира Короткевича",
            "драгомирова михайла": "Андрія Верхогляда",
            "матросова олександра": "Генерала Кульчицького",
            "немировича данченка": "Малої Шияновської",
            "раєвського миколи": "Павла Загребельного",
            "салтикова щедріна": "Сергія Миронова",
            "станіславського": "Богдана Ступки",
            "тимірязєвська": "Садово-Ботанічна",
            "чайкіної лізи": "Олени Степанів",
            "чигоріна": "Дмитра Дорошенка",
            "бестужева олександра": "Гамаліївська",
            "брестська": "Франциска Скорини",
            "брюсова": "Валентини Радзимовської",
            "верещагіна": "Ворзельська",
            "вітчизняна": "Опільська",
            "водників": "Свитязька",
            "достоєвського": "Енді Воргола",
            "кареловська": "Луки Долинського",
            "лодигіна": "Тараса Трясила",
            "одоєвського": "Байрона",
            "орська": "Василя Мови",
            "осиповського": "Байди-Вишневецького",
            "північно сирецька": "Віктора Некрасова",
            "ростовська": "Луцька",
            "тагильська": "Оксани Мешко",
            "олексія терьохіна": "Троїцько-Кирилівська",
            "червонопільська": "Перемишльська",
            "яблучкова": "Гетьмана Павла Бута",
            "правди": "Європейського Союзу",
            "кольцова": "Миколи Руденка",
            "ролана ромена": "Жуля Верна",
            "авдєєнка генерала": "Геннадія Матуляка",
            "алексухіна василя": "Степана Чобану",
            "бірюзова маршала": "Вербівська",
            "блока олександра": "Майка Йогансена",
            "бударіна": "Українського відродження",
            "булгакова": "Вахтанга Кікабідзе",
            "вітрука генерала": "Авіаконструкторська",
            "гаршина": "Василя Стефаника",
            "жолудєва": "Олександра Махова",
            "зорге ріхарда": "Василя Єрошенка",
            "качалова": "Володимира Качали",
            "котика валі": "Віденська",
            "краснова миколи": "Гетьмана Кирила Разумовського",
            "кржижановського академіка": "Омеляна Пріцака",
            "кулібіна": "Рене Декарта",
            "маршака": "Йосипа Маршака",
            "москворецька": "Збруцька",
            "наумова генерала": "Олега Мудрака",
            "огарьова": "Олександра Оксанченка",
            "онискевича григорія": "Павла Глазового",
            "пантелькіна анатолія": "Володимира Гапоненка",
            "потапова генерала": "Василя Доманицького",
            "пришвіна": "Івана Труша",
            "пухова генерала": "Князя Всеволода Ярославича",
            "пушиної феодори": "Ореста Васкула",
            "свєтлова михайла": "Олександра Дорошкевича",
            "семашка": "Мирослава Поповича",
            "сім’ї сосніних": "Івана Дзюби",
            "спартаківська": "Бахчисарайська",
            "туполєва академіка": "Мрії",
            "улітіна івана": "Улицька",
            "червонозаводська": "Олексія Бездольного",
            "яснополянська": "Клима Чурюмова",
            "агітаторська": "Видова",
            "багратіона": "Максима Левіна",
            "бакуніна": "Олега Афанаса",
            "білгородська": "Василя Овсієнка",
            "боткіна": "Професора Павловського",
            "брянська": "Богодухівська",
            "волгоградська": "Романа Ратушного",
            "вузівська": "Максима Токарева",
            "гаврилюка": "Ярова",
            "гаріна бориса": "Дачна",
            "героїв війни": "Українських повстанців",
            "глінки": "Максима Березовського",
            "громової уляни": "Катерини Ступницької",
            "дежнєва": "Миколи Миклухи-Маклая",
            "іскрівська": "Джохара Дудаєва",
            "каблукова академіка": "Віталія Скакуна",
            "карпінського академіка": "Академіка Возіанова",
            "космодем’янської зої": "Софії Галечко",
            "кудряшова": "Мокра",
            "леваневського": "Тетянинська",
            "маміна сибіряка": "Вічова",
            "мартиросяна": "Сергія Берегового",
            "металістів": "Михайла Брайчевського",
            "можайська": "Сім’ї Житецьких",
            "новгородська": "Новгород-Сіверська",
            "новомічурінська": "Князів Ґедиміновичів",
            "пироговського олександра": "Григорія Кочура",
            "пітерська": "Лондонська",
            "ползунова": "Січеславська",
            "пржевальського": "Андрія Норова",
            "радгосп совки": "Пронівська",
            "радищева": "Волноваська",
            "саврасова": "Костопалівська",
            "світлогірська": "Світлодарська",
            "смоленська": "Сім’ї Бродських",
            "суздальська": "Олекси Гірника",
            "сурікова": "Дениса Монастирського",
            "тупікова генерала": "Андрія Мельника",
            "федосєєва": "Архітектора Вишневського",
            "фучика юліуса": "Карела Чапека",
            "шутова полковника": "Грушецька",
            "андрющенка григорія": "Казарменна",
            "багговутівська": "Загорівська",
            "гончарова": "Брюссельська",
            "грекова академіка": "Родини Глаголєвих",
            "грозненська": "Ічкерська",
            "дончука василя": "Пилипівська",
            "житкова бориса": "Братів Малакових",
            "кирпоноса": "Всеволода Петріва",
            "краснодарська": "Ґолди Меїр",
            "лермонтовська": "Володимира Турця",
            "муромська": "Володимира Жаботинського",
            "некрасівська": "Івана Драча",
            "орловська": "Олешківська",
            "пестеля павла": "Скомороська",
            "петрівська": "Вознесенський Яр",
            "рибалка маршала": "Ростиславська",
            "сім’ї хохлових": "Ґарета Джонса",
            "ставропольська": "Вовчогірська",
            "тешебаєва": "Олександра Бринжали",
            "толбухіна": "Василя Данилевича",
            "тропініна": "Якубенківська",
            "трудова": "Чмелів Яр",
            "тургенєвська": "Олександра Кониського",
            "уссурійська": "Зеленого Клину",
            "чаплигіна": "Академіка Івахненка",
            "шмідта отто": "Князя Володимира Мономаха",
            "маршала рокоссовського": "Дмитра Павличка",
            "волго донська": "Павла Петриченка",
            "сулеймана стальського": "Ігоря Юхновського",
            "дунаєвського": "Цундарівська",
            "левітана": "Лукрецька",
        }

        # Спочатку шукаємо саме назву з оголошення.
        # Чинну назву додаємо другим запитом, лише як альтернативу.
        current_street_name = KYIV_STREET_ALIASES.get(street_query)
        current_street_query = (
            normalize(current_street_name)
            if current_street_name else ""
        )

        if current_street_name:
            print(
                "ЗНАЙДЕНА МОЖЛИВА ЧИННА НАЗВА:",
                street_query,
                "->",
                current_street_name
            )

        # Шукаємо тільки вказаний номер будинку.
        # Порядок пошуку номерів будинків:
        # спочатку точний, потім найближчі сусідні.
        house_variants = []

        if requested_house and requested_house.isdigit():
            base_house = int(requested_house)

            house_variants = [
                str(base_house),
                str(base_house - 1),
                str(base_house + 1),
                str(base_house - 2),
                str(base_house + 2),
                str(base_house - 3),
                str(base_house + 3),
                str(base_house - 4),
                str(base_house + 4)
            ]

            house_variants = [
                number for number in house_variants
                if int(number) > 0
            ]

        elif requested_house:
            house_variants = [requested_house]

        # Формуємо окремий запит для кожного номера.
        search_queries = []

        if requested_house and house_variants:
            for number in house_variants:
                search_queries.append(
                    re.sub(
                        re.escape(requested_house) + r"(?!\d)",
                        number,
                        query,
                        count=1,
                        flags=re.IGNORECASE
                    )
                )
        else:
            search_queries = [query]

        # Другий етап: запит за чинною назвою.
        # Він не замінює початковий запит за старою назвою.
        if current_street_name:
            current_query = (
                f"{current_street_name} {requested_house}, Київ"
                if requested_house
                else f"{current_street_name}, Київ"
            )

            if requested_house and house_variants:
                for number in house_variants:
                    alias_search_query = re.sub(
                        re.escape(requested_house) + r"(?!\d)",
                        number,
                        current_query,
                        count=1,
                        flags=re.IGNORECASE
                    )
                    if alias_search_query not in search_queries:
                        search_queries.append(alias_search_query)
            elif current_query not in search_queries:
                search_queries.append(current_query)

        print("АДРЕСА ДЛЯ ПОШУКУ:", query)
        print("РОЗПІЗНАНА ВУЛИЦЯ:", street_query)
        print("РОЗПІЗНАНИЙ НОМЕР:", requested_house)
        print("ПОШУКОВІ ЗАПИТИ:", search_queries)

        # Відповідність номера його пріоритету.
        house_priority = {
            number: index
            for index, number in enumerate(house_variants)
        }
        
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

            # Nominatim перевіряє спочатку стару назву,
            # а потім чинну назву, якщо вона відома.
            nominatim_queries = [query]
            if current_street_name:
                current_query = (
                    f"{current_street_name} {requested_house}, Київ"
                    if requested_house
                    else f"{current_street_name}, Київ"
                )
                if current_query not in nominatim_queries:
                    nominatim_queries.append(current_query)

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

        # Чи вказано в самому запиті саме місто Київ.
        explicit_kyiv = bool(
            re.search(
                r"\b(київ|киев|kyiv|kiev)\b",
                query.lower()
            )
        )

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

            # Саме місто Київ.
            is_kyiv_city = bool(
                re.search(r"\b(київ|киев|kyiv|kiev)\b", city)
                or re.fullmatch(
                    r"(місто\s+)?(київ|киев|kyiv|kiev)(\s+city)?",
                    state
                )
            )

            # Київська область.
            is_kyiv_oblast = bool(
                re.search(
                    r"(київська|киевская)\s+область|"
                    r"kyiv(ska)?\s+oblast|kyiv\s+region",
                    state
                )
            )

            if not (is_kyiv_city or is_kyiv_oblast):
                continue

            # Якщо в запиті прямо вказано Київ,
            # не дозволяємо підміняти його містом області.
            if explicit_kyiv and not is_kyiv_city:
                continue

            name = str(item.get("name") or "")
            street = str(item.get("street") or "")
            house = normalize(item.get("housenumber") or "")
            city = str(item.get("city") or "")
            formatted = str(item.get("formatted") or "")

            full_name = " ".join([
                name, street, house, city, formatted
            ])

            normalized_full = normalize(full_name)
            latin_full = latin(full_name)

            # Перевіряємо відповідність саме назви місця,
            # а не випадкову схожість усієї адреси.
            candidate_name = normalize(
                name + " " + street
            )

            requested_words = set(street_query.split())
            candidate_words = set(candidate_name.split())

            is_street_search = bool(
                street_query
                and not is_metro_query
                and not is_poi_query
            )

            matched_old_name = False
            matched_current_name = False

            if is_street_search:
                exact_name_match = requested_words.issubset(
                    candidate_words
                )

                similar_name_match = (
                    SequenceMatcher(
                        None,
                        latin(street_query),
                        latin(candidate_name)
                    ).ratio() >= 0.78
                )

                if current_street_query:
                    current_words = set(current_street_query.split())
                    exact_current_match = current_words.issubset(
                        candidate_words
                    )
                    similar_current_match = (
                        SequenceMatcher(
                            None,
                            latin(current_street_query),
                            latin(candidate_name)
                        ).ratio() >= 0.78
                    )
                else:
                    exact_current_match = False
                    similar_current_match = False

                matched_old_name = (
                    exact_name_match or similar_name_match
                )
                matched_current_name = (
                    exact_current_match or similar_current_match
                )

                if not matched_old_name and not matched_current_name:
                    continue

            score = 0

            # Якщо геокодер знайшов чинну назву за старою,
            # даємо цьому підтвердженому збігу достатній пріоритет.
            if is_street_search and matched_current_name:
                score += 80

            if query_norm and query_norm in normalized_full:
                score += 100

            if query_latin and query_latin in latin_full:
                score += 100

            if requested_words:
                overlap = len(requested_words & candidate_words)
                score += int(
                    40 * overlap / len(requested_words)
                )

            score += int(
                30 * SequenceMatcher(
                    None,
                    query_latin,
                    latin(full_name)
                ).ratio()
            )

            # Перевага місту Київ, якщо місто не було
            # явно вказане в запиті.
            if is_kyiv_city and not explicit_kyiv:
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

                    old_street_match = (
                        requested_latin in street_latin
                        or street_latin in requested_latin
                        or SequenceMatcher(
                            None,
                            requested_latin,
                            street_latin
                        ).ratio() >= 0.65
                    )

                    current_latin = latin(current_street_query)
                    current_street_match = bool(
                        current_latin and (
                            current_latin in street_latin
                            or street_latin in current_latin
                            or SequenceMatcher(
                                None,
                                current_latin,
                                street_latin
                            ).ratio() >= 0.65
                        )
                    )

                    if not old_street_match and not current_street_match:
                        continue

            if is_street_search and matched_current_name and not matched_old_name:
                item["matched_via_old_name"] = True
                item["old_street_name"] = street_query
                item["current_street_name"] = current_street_name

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


# ================= РОЗПІЗНАВАННЯ МІСЦЯ В ОГОЛОШЕННІ =================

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
        "осіб", "людей", "мм", "см",

        # Будівельні роботи
        "штукатурка", "малярка", "плитка",
        "будівництво",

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

                if norm(street_name) in forbidden:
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

        
    # Якщо знайдено адресу з номером будинку,
    # шукаємо тільки її. Метро та орієнтири не підміняють адресу.
    if address_candidates:
        candidates = address_candidates
    else:
        candidates = fallback_candidates

    if not candidates:
        print("AUTO LOCATION: чітке місце не розпізнано")
        return []

    queries = []

    for candidate in candidates:
        kind = candidate["kind"]
        place = candidate["name"]
        house = candidate.get("house")

        if kind == "address":
            query = f"{place} {house}, Київ"
        elif kind == "street":
            query = f"{place}, Київ"
        elif kind == "metro":
            query = f"метро {place}, Київ"
        elif kind == "poi":
            query = f"{place}, Київ"
        else:
            query = f"{place}, Київська область"

        if query not in queries:
            queries.append(query)

    queries = queries[:10]

    print("AUTO LOCATION CANDIDATES:", candidates)
    print("AUTO LOCATION SEARCH QUERIES:", queries)

    return queries
