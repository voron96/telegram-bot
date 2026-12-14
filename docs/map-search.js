// Окремий модуль пошуку карти.
// Викликається з index.html після ініціалізації елементів і карти.
function initializeMapSearch() {
  const MAP_SEARCH_BUILD = '20261207-38';
  let mapSearchInProgress = false;
  // Спільна класифікація пошукових запитів.
  function normalizeSearchIntent(value) {
    return String(value || '').toLocaleLowerCase('uk-UA')
      .replace(/[’'\x60ʼ]/g, '').replace(/[.,;:()[\]"!?/\\]/g, ' ')
      .replace(/\s+/g, ' ').trim();
  }
  const MAP_METRO_NAMES = [
    'Академмістечко','Житомирська','Святошин','Нивки','Берестейська','Шулявська',
    'Політехнічний інститут','Вокзальна','Університет','Театральна','Хрещатик',
    'Арсенальна','Дніпро','Гідропарк','Лівобережна','Дарниця','Чернігівська',
    'Лісова','Сирець','Дорогожичі','Лук’янівська','Золоті ворота','Палац спорту',
    'Кловська','Печерська','Звіринецька','Видубичі','Славутич','Осокорки','Позняки',
    'Харківська','Вирлиця','Бориспільська','Червоний хутір','Теремки','Іподром',
    'Виставковий центр','Васильківська','Голосіївська','Деміївська','Либідська',
    'Палац Україна','Олімпійська','Площа Українських Героїв','Майдан Незалежності',
    'Поштова площа','Контрактова площа','Тараса Шевченка','Почайна','Оболонь',
    'Мінська','Героїв Дніпра'
  ];
  const MAP_MALL_NAMES = [
    'республіка','республіка парк','respublika park','ретровіль','ретровиль',
    'блокбастер','лавіна','лавина','lavina mall','гулівер','gulliver',
    'оушен плаза','океан плаза','ocean plaza','караван','даринок','скаймол',
    'skymall','дрім таун','dream town','рівер молл','river mall','cosmo multimall',
    'арт молл','цум','глобус','метроград','променада центр','аладдін','new way'
  ];
  function isMallSearchText(value) {
    const raw = String(value || '');
    const q = normalizeSearchIntent(raw)
      .replace(/^(?:трц|тц|торговий центр|торговельний центр|торговий комплекс|торговельний комплекс)\s+/u, '')
      .replace(/,?\s*київ$/u, '').trim();
    return /(?:\bтрц\b|\bтц\b|торгов(?:ий|ельний)\s+(?:центр|комплекс)|shopping\s+mall)/iu.test(raw) ||
      MAP_MALL_NAMES.includes(q);
  }
  function isMetroSearchText(value, forceStreet) {
    if (forceStreet) return false;
    const raw = String(value || '');
    const q = normalizeSearchIntent(raw)
      .replace(/^(?:станція метро|станция метро|метро)\s+/u, '')
      .replace(/,?\s*київ$/u, '').trim();
    if (!q || /\d+\s*[а-яa-z]?$/iu.test(q)) return false;
    if (/^(?:вулиця|вул|улица|ул|проспект|просп|бульвар|бул|провулок|пров|площа|пл)\b/iu.test(raw.trim())) return false;
    if (/(?:вулиця|вул|улица|ул|проспект|просп|бульвар|бул|провулок|пров|шосе|набережна)$/iu.test(q)) return false;
    return /^(?:станція метро|станция метро|метро)\s+/iu.test(raw) ||
      MAP_METRO_NAMES.some(name => normalizeSearchIntent(name) === q);
  }
  const MAP_HEALTHCARE_ALIASES = {
    'охматдит': 'Охматдит',
    'оматдит': 'Охматдит',
    'охмадит': 'Охматдит',
    'ахматдит': 'Охматдит',
    'феофанія': 'Клінічна лікарня Феофанія',
    'феофания': 'Клінічна лікарня Феофанія',
    'лікарня феофанія': 'Клінічна лікарня Феофанія',
    'олександрівська лікарня': 'Олександрівська клінічна лікарня',
    'інститут серця': 'Інститут серця',
    'институт сердца': 'Інститут серця'
  };
  function isKnownHealthcareSearchText(value) {
    const q = normalizeSearchIntent(value)
      .replace(/^(?:лікарня|клінічна лікарня|поліклініка|клініка|госпіталь|медичний центр|медцентр)\s+/u, '')
      .replace(/,?\s*(?:київ|kyiv|kiev)$/u, '').trim();
    return /(?:охматдит|охмадит|ахматдит|дитяча лікарня|лікарня|госпіталь|hospital|clinic|поліклініка|клініка)/iu.test(normalizeSearchIntent(value)) ||
      Object.prototype.hasOwnProperty.call(MAP_HEALTHCARE_ALIASES, q);
  }
  function isHousingComplexSearchText(value) {
    // \b у JavaScript не є межею слова для кирилиці.
    return /(?:^|\s)(?:жк\.?|житловий комплекс)(?:\s|$)/iu.test(
      normalizeSearchIntent(value)
    );
  }

// ==================================================
// 9. УНІВЕРСАЛЬНИЙ ПОШУК МІСЦЬ
// МЕТРО, МІСТА, СЕЛА, ВУЛИЦІ, БУДИНКИ,
// ТРЦ, МАГАЗИНИ ТА ІНШІ ОБ'ЄКТИ
// ==================================================

async function searchAddress() {
  const originalQuery = addressInput.value.trim();

  function sendSearchLog(event, details) {
    try {
      fetch(MAP_API_URL + '/api/map-search-log', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          event,
          input: originalQuery.slice(0, 300),
          mode: typeof mode === 'string' ? mode : '',
          details: details || {}
        }),
        keepalive: true
      }).catch(function(error) {
        console.warn('Не вдалося надіслати лог пошуку:', error);
      });
    } catch (error) {
      console.warn('Помилка журналу пошуку:', error);
    }
  }

  if (!originalQuery) {
    setStatus('Введіть назву міста, вулиці, адресу або об’єкта.');
    return;
  }

  // Ігноруємо повторний виклик, поки попередній пошук ще виконується.
  // Важливо перевірити це ДО скасування таймера автозбереження.
  if (searchButton.disabled || mapSearchInProgress) {
    sendSearchLog('search_duplicate_ignored', {
      build: MAP_SEARCH_BUILD,
      buttonDisabled: searchButton.disabled,
      searchInProgress: mapSearchInProgress
    });
    return;
  }

  mapSearchInProgress = true;
  sendSearchLog('search_module_build', { build: MAP_SEARCH_BUILD });

  // При новому пошуку прибираємо старі координати,
  // але НЕ змінюємо дедлайн, який рахується від публікації в чаті.
  if (mode === 'vacancy' &&
      typeof clearVacancySelectionForNewSearch === 'function') {
    clearVacancySelectionForNewSearch();
  }

  searchButton.disabled = true;
  resultsBox.style.display = 'none';
  resultsBox.innerHTML = '';

    // --------------------------------------------------
  // 1. НОРМАЛІЗАЦІЯ ТЕКСТУ
  // --------------------------------------------------

  
  function normalize(value) {
    return String(value || '')
      .toLocaleLowerCase('uk-UA')
      .replace(/ё/g, 'е')
      .replace(/[’'`ʼ]/g, '')
      .replace(/[‐‑‒–—-]/g, ' ')
      .replace(/[.,;:()[\]"!?\/\\]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
  }
 
  // Додатковий варіант лише для очевидних російських написань вулиць.
  // Початковий текст запиту не змінюємо.
  function russianStreetVariant(value) {
    let text = normalize(value);
    if (!text || !/[ыэёъ]/u.test(text) && !/ии$/u.test(text)) return '';
    text = text.replace(/ии$/u, 'ії')
      .replace(/ы/g, 'і')
      .replace(/и/g, 'і')
      .replace(/э/g, 'е')
      .replace(/ё/g, 'йо')
      .replace(/ъ/g, '');
    return normalize(text);
  }

  // Очищуємо запит від зайвих слів,
  // але не видаляємо звичайні номери будинків.

  function cleanQuery(value) {
    let cleaned = String(value || '').trim();

    // Прибираємо кількість працівників у кінці:
    // "2 чол.", "3 чоловіки", "5 людей".
    cleaned = cleaned.replace(
      /\s+\d+\s*(?:чол(?:овік(?:ів|а)?)?|чоловіки|люд(?:ина|ини|ей)?|працівник(?:и|ів)?|робітник(?:и|ів)?|д(?:івчина|івчини|івчат)?|чел(?:овек|овека|овеков)?)\.?\/?$/i,
      ''
    );

    // Прибираємо зайві слова на початку.
    cleaned = cleaned.replace(
      /^(?:(?:потрібно|потрібні|шукаємо|шукаю|знайти|робота|вакансія|на|біля|поблизу|коло|поряд з)\s+)+/i,
      ''
    );

    // Прибираємо службові слова перед назвою метро.
    cleaned = cleaned.replace(
      /^(станція метро|станция метро|метро)\s*/i,
      ''
    );

    // Прибираємо позначення населеного пункту.
    cleaned = cleaned.replace(
      /^(місто|м\.|село|селище|смт)\s*/i,
      ''
    );

    // Прибираємо позначення торгових центрів.
    cleaned = cleaned.replace(
      /^(трц|тц|торговий центр|торговельний центр|торговый центр|торговый комплекс|shopping mall)\s+/i,
      ''
    );

    // Тип об'єкта зберігаємо окремо, а з назви прибираємо лише префікс.
    cleaned = cleaned.replace(
      /^(?:жк\.?|житловий комплекс|лікарня|клінічна лікарня|поліклініка|клініка|госпіталь|медичний центр|медцентр)\s+/i,
      ''
    );

    // Прибираємо скорочення типів вулиць.
    cleaned = cleaned.replace(
      /^(вулиця|вул\.?|улица|ул\.?|провулок|пров\.?|перехід|проспект|просп\.?|пр-т|бульвар|б-р|площа|пл\.?)\s*/i,
      ''
    );

    // Тип об'єкта може стояти і після назви:
    // "Республіка ЖК", "Лісова метро", "Охматдит лікарня".
    // Видаляємо лише кінцеве слово-уточнення, саму назву не змінюємо.
    cleaned = cleaned.replace(
      /\s+(?:станція метро|станция метро|метро|місто|село|селище|смт|торговельний центр|торговий центр|торговый центр|торговый комплекс|shopping mall|житловий комплекс|клінічна лікарня|медичний центр|поліклініка|лікарня|клініка|госпіталь|медцентр|жк\.?|трц|тц|вулиця|вул\.?|улица|ул\.?|провулок|пров\.?|перехід|проспект|просп\.?|пр-т|бульвар|б-р|площа|пл\.?)\s*$/iu,
      ''
    );

    return cleaned.replace(/\s+/g, ' ').trim();
  }

  // Визначаємо тип запиту.

  const explicitMetro =
    /^(станція метро|станция метро|метро)\s*/iu.test(originalQuery) ||
    /(?:^|\s)(?:станція метро|станция метро|метро)\s*$/iu.test(originalQuery);

  let explicitCity =
    /^(місто|м\.|село|селище|смт)\s*/iu.test(originalQuery) ||
    /(?:^|\s)(?:місто|м\.|село|селище|смт)\s*$/iu.test(originalQuery);

  let explicitStreet =
    /^(вулиця|вул\.?|улица|ул\.?|проспект|просп\.?|пр-т|бульвар|б-р|провулок|пров\.?|площа|пл\.?)\s*/iu.test(originalQuery) ||
    /(?:^|\s)(?:вулиця|вул\.?|улица|ул\.?|проспект|просп\.?|пр-т|бульвар|б-р|провулок|пров\.?|площа|пл\.?)\s*$/iu.test(originalQuery);
  const explicitHousingComplex = isHousingComplexSearchText(originalQuery);
  const explicitHealthcare =
    /^(?:клінічна лікарня|медичний центр|поліклініка|лікарня|клініка|госпіталь|медцентр)\s+/iu.test(originalQuery) ||
    /(?:^|\s)(?:клінічна лікарня|медичний центр|поліклініка|лікарня|клініка|госпіталь|медцентр)\s*$/iu.test(originalQuery);

    // Очищуємо запит перед пошуком.
  let query = cleanQuery(originalQuery) || originalQuery;

  // Виправляємо поширені помилки в назвах.
  query = query
    // Вулиця Освіти
    .replace(
      /(^|[\s,])асвіти(?=$|[\s,])/giu,
      '$1Освіти'
    )

    // Дитяча лікарня Охматдит
    .replace(
      /(^|[\s,])(?:ахмадит|охмадит|охадит|охматдитт)(?=$|[\s,])/giu,
      '$1Охматдит'
    );

  // Населений пункт може бути до або після адреси.
  // Без нього адресний пошук обмежується Києвом.
  const localityNames = ['Петропавлівська Борщагівка','Софіївська Борщагівка','Київ','Киев','Kyiv','Боярка','Бортничі','Бориспіль','Ірпінь','Буча','Вишневе','Обухів','Васильків','Фастів','Бровари','Вишгород','Гостомель','Коцюбинське','Чабани','Гатне','Крюківщина'];
  // Населений пункт — лише окреме слово, не частина назви станції.
  const queryTokens = query.split(/\s+/).filter(Boolean);
  const normalizedTokens = queryTokens.map(token => normalize(token).replace(/^[,]+|[,]+$/g, ''));
  let requestedLocality = '';
  for (const locality of localityNames) {
    const localityTokens = normalize(locality).split(' ');
    let foundAt = -1;
    for (let index = 0; index <= normalizedTokens.length - localityTokens.length; index++) {
      if (localityTokens.every((token, offset) => normalizedTokens[index + offset] === token)) {
        foundAt = index;
        break;
      }
    }
    if (foundAt >= 0) {
      const remainingTokens = queryTokens.filter((token, tokenIndex) =>
        tokenIndex < foundAt || tokenIndex >= foundAt + localityTokens.length
      );

      // Самотню назву населеного пункту шукаємо як місто.
      // Назви станцій метро виключені з localityNames, тому метро
      // зберігає пріоритет для самостійного запиту.
      if (remainingTokens.length === 0) {
        explicitCity = true;
        requestedLocality = '';
      } else {
        // Населений пункт у складі адреси — це контекст пошуку,
        // а не запит знайти саме місто.
        requestedLocality = locality;
        explicitCity = false;
        query = remainingTokens.join(' ')
          .replace(/\s+/g, ' ')
          .replace(/^[,\s]+|[,\s]+$/g, '');

        // Після вилучення населеного пункту префікс вулиці може
        // опинитися на початку запиту. Прибираємо його повторно,
        // щоб провайдер шукав назву вулиці, а не буквальний текст "вул.".
        const streetPrefixMatch = query.match(
          /^(вулиця|вул\.?|улица|ул\.?|провулок|пров\.?|перехід|проспект|просп\.?|пр-т|бульвар|б-р|площа|пл\.?)\s*/iu
        );
        if (streetPrefixMatch) {
          explicitStreet = true;
          query = query.slice(streetPrefixMatch[0].length).trim();
        }
      }
      break;
    }
  }

  // Визначаємо, чи введено номер будинку.
  const houseMatch = query.match(
    /(?:^|\s)(\d+[а-яa-z]?(?:\/\d+[а-яa-z]?)?)(?=\s*$)/i
  );

  const requestedHouse = houseMatch
    ? houseMatch[1].toLowerCase()
    : '';

  let placeName = requestedHouse
    ? query.slice(0, houseMatch.index).trim()
    : query;

  // Нормалізуємо відмінки назв районів і вулиць до базової назви.
  // Для вулиць примусово вмикаємо вуличний пошук, щоб POI на цій
  // вулиці (наприклад, магазин «Сенс на Хрещатику») не підміняв саму вулицю.
  const locationFormAliases = {
    'хрещатику': { name: 'Хрещатик', kind: 'street' },
    'хрещатика': { name: 'Хрещатик', kind: 'street' },
    'освіті': { name: 'Освіти', kind: 'street' },
    'освіту': { name: 'Освіти', kind: 'street' },
    'березняках': { name: 'Березняки', kind: 'area' },
    'березняків': { name: 'Березняки', kind: 'area' },
    'троєщині': { name: 'Троєщина', kind: 'area' },
    'троещине': { name: 'Троєщина', kind: 'area' },
    'оболоні': { name: 'Оболонь', kind: 'area' },
    'позняках': { name: 'Позняки', kind: 'area' },
    'осокорках': { name: 'Осокорки', kind: 'area' },
    'дарниці': { name: 'Дарниця', kind: 'area' },
    'нивках': { name: 'Нивки', kind: 'area' },
    'святошині': { name: 'Святошин', kind: 'area' },
    'печерську': { name: 'Печерськ', kind: 'area' },
    'соломянці': { name: 'Солом’янка', kind: 'area' },
    'соломянці': { name: 'Солом’янка', kind: 'area' },
    'виноградарі': { name: 'Виноградар', kind: 'area' },
    'бортничах': { name: 'Бортничі', kind: 'area' },
    'лісовому': { name: 'Лісовий масив', kind: 'area' }
  };
  let areaSearchIntent = false;
  const locationForm = locationFormAliases[normalize(placeName)];
  if (locationForm) {
    placeName = locationForm.name;
    if (locationForm.kind === 'street') {
      explicitStreet = true;
    } else if (locationForm.kind === 'area') {
      areaSearchIntent = true;
      explicitStreet = false;
    }
    sendSearchLog('location_form_normalized', {
      original: query,
      normalized: placeName,
      kind: locationForm.kind
    });
  }

  const mallAliases = {
    'республіка': 'Respublika Park', 'республіка парк': 'Respublika Park',
    'ресубліка': 'Respublika Park', 'respublika': 'Respublika Park',
    'respublika park': 'Respublika Park',
    'ретровіль': 'Ретровіль', 'ретровиль': 'Ретровіль',
    'блокбастер': 'Блокбастер',
    'лавіна': 'Lavina Mall', 'лавина': 'Lavina Mall',
    'гулівер': 'Gulliver',
    'оушен плаза': 'Ocean Plaza', 'океан плаза': 'Ocean Plaza',
    'караван': 'ТРЦ Караван', 'даринок': 'Даринок', 'даррінок': 'Даринок',
    'бесарабка': 'Бессарабський ринок', 'бессарабка': 'Бессарабський ринок',
    'бесарабський ринок': 'Бессарабський ринок',
    'бессарабський ринок': 'Бессарабський ринок',
    'бессарабский рынок': 'Бессарабський ринок',
    'скаймол': 'SkyMall', 'skymall': 'SkyMall',
    'дрім таун': 'Dream Town', 'дрімтаун': 'Dream Town',
    'dream town': 'Dream Town',
    'рівер молл': 'River Mall', 'ривер молл': 'River Mall',
    'river mall': 'River Mall', 'cosmo multimall': 'Cosmo Multimall',
    'арт молл': 'Art Mall', 'цум': 'ЦУМ', 'глобус': 'Глобус',
    'метроград': 'Метроград', 'променада центр': 'Променада Центр',
    'аладдін': 'Аладдін', 'new way': 'New Way'
  };
  const requestedHealthcare = MAP_HEALTHCARE_ALIASES[normalize(placeName)] || '';
  const requestedMall = explicitHousingComplex
    ? ''
    : (mallAliases[normalize(placeName)] || '');
  const isMallQuery = !explicitHousingComplex && (Boolean(requestedMall) ||
    isMallSearchText(originalQuery) || isMallSearchText(placeName));

  if (requestedHealthcare) {
    placeName = requestedHealthcare;
    sendSearchLog('healthcare_alias_resolved', {
      requested: query,
      resolved: requestedHealthcare
    });
  }

  if (requestedMall) {
    placeName = requestedMall;
    sendSearchLog('mall_alias_resolved', { requested: query, resolved: requestedMall });
  }

  if (!placeName) {
    sendSearchLog('invalid_query', { query, reason: 'empty_place_name' });
    setStatus('Введіть назву місця або вулиці.');
    searchButton.disabled = false;
    return;
  }

  sendSearchLog('search_started', {
    query,
    placeName,
    house: requestedHouse,
    locality: requestedLocality || 'Київ'
  });
  
  // --------------------------------------------------
  // 2. ПЕРЕВІРКА КООРДИНАТ
  // --------------------------------------------------

  function validCoordinates(lat, lon) {
    return (
      Number.isFinite(lat) &&
      Number.isFinite(lon) &&
      isInsideRegion(lat, lon)
    );
  }

  // --------------------------------------------------
  // 3. GEOAPIFY ЧЕРЕЗ RAILWAY
  // --------------------------------------------------

  // Пошук координат виконує сама карта у браузері.
  // Бот передає сюди лише текст, розпізнаний в оголошенні.


  // Обмежуємо час відповіді кожного пошукового сервісу.
  // Якщо сервіс зависне, інші джерела все одно зможуть повернути результат.
  async function fetchSearchProvider(url, provider, options) {
    const controller = new AbortController();
    const fetchOptions = { ...(options || {}) };
    const timeoutMs = Number(fetchOptions.timeoutMs) || 3500;
    delete fetchOptions.timeoutMs;
    let timeout = null;

    sendSearchLog('provider_started', { provider, timeoutMs });

    // Обмежуємо весь запит разом із читанням JSON.
    // Навіть якщо fetch або читання відповіді зависне, пошук завершиться тайм-аутом.
    const requestPromise = (async function() {
      const response = await fetch(url, {
        ...fetchOptions,
        signal: controller.signal
      });

      if (!response.ok) {
        throw new Error('HTTP ' + response.status);
      }

      return {
        response,
        data: await response.json()
      };
    })();

    const timeoutPromise = new Promise(function(resolve, reject) {
      timeout = setTimeout(function() {
        controller.abort();
        reject(new Error(provider + ' timeout after ' + timeoutMs + 'ms'));
      }, timeoutMs);
    });

    try {
      const result = await Promise.race([requestPromise, timeoutPromise]);
      const data = result.data;
      const resultCount = Array.isArray(data)
        ? data.length
        : Array.isArray(data.results)
          ? data.results.length
          : Array.isArray(data.features)
            ? data.features.length
            : null;

      sendSearchLog('provider_completed', {
        provider,
        status: result.response.status,
        resultCount
      });

      return data;
    } catch (error) {
      sendSearchLog('provider_failed', {
        provider,
        error: String(error && error.message || error).slice(0, 250),
        timedOut: controller.signal.aborted ||
          String(error && error.message || error).includes('timeout after')
      });
      throw error;
    } finally {
      if (timeout !== null) clearTimeout(timeout);
    }
  }

  // --------------------------------------------------
  // 4. БАЗА БУДИНКІВ КИЄВА (міський GIS-шар)
  // --------------------------------------------------

  // Спочатку перевіряємо будівельний шар Києва.
  // Це серверний шар GIS, а не локально завантажений файл.
  // Він тестовий, тому використовуємо його як додаткове джерело,
  // не видаючи відсутній запис за знайдену адресу.
  async function searchKyivBuildingDatabase(searchText) {
    const withoutCity = String(searchText || '')
      .replace(/,?\s*Київ\s*$/iu, '')
      .trim();

    // Витягуємо номер будинку. Важливо: тут мають бути саме \s і \d,
    // інакше регулярний вираз шукає символи "\s", а не пробіли.
    const match = withoutCity.match(
      /(?:^|\s)(\d+[а-яa-z]?(?:[-/]\d+[а-яa-z]?)?)(?:\s*к\.?\s*\d+)?$/iu
    );
    const house = match ? match[1].toLocaleLowerCase('uk-UA') : '';
    const street = match
      ? withoutCity.slice(0, match.index).trim()
      : withoutCity;

    if (!street) return [];

    const escapeSql = value => String(value).replace(/'/g, "''");
    const streetSql = escapeSql(street);
    const results = [];

    // Для адреси з номером спочатку шукаємо точну адресу в шарі 0.
    // Не запускаємо повільний пошук вулиці паралельно без потреби.
    if (house) {
      const where =
        "ukrnamef = '" + streetSql + "' AND " +
        "addrnumb1 = '" + escapeSql(match[1]) + "'";
      const params = new URLSearchParams({
        where,
        outFields: 'ukrnamef,addrnumb1,full_addr,full_addr_short,district1,addrcond',
        returnGeometry: 'true',
        outSR: '4326',
        resultRecordCount: '20',
        f: 'json'
      });
      const endpoint =
        'https://gisserver-stage.kyivcity.gov.ua/mayno/rest/services/' +
        'KYIV_API/%D0%90%D0%B4%D1%80%D0%B5%D1%81%D0%B8/MapServer/0/query?';

      const data = await fetchSearchProvider(
        endpoint + params.toString(),
        'kyiv_gis_addresses',
        { timeoutMs: 12000 }
      );

      if (!data.error && Array.isArray(data.features)) {
        for (const feature of data.features) {
          const a = feature.attributes || {};
          const returnedStreet = String(a.ukrnamef || '').trim();
          const returnedHouse = String(a.addrnumb1 || '')
            .toLocaleLowerCase('uk-UA').trim();
          const point = feature.geometry;

          if (
            normalize(returnedStreet) !== normalize(street) ||
            returnedHouse !== house ||
            !point || point.x == null || point.y == null
          ) continue;

          const lon = Number(point.x);
          const lat = Number(point.y);
          if (!validCoordinates(lat, lon)) continue;

          results.push({
            lat,
            lon,
            label: String(
              a.full_addr ||
              a.full_addr_short ||
              [returnedStreet, returnedHouse, 'Київ'].join(', ')
            ),
            name: returnedStreet,
            street: returnedStreet,
            housenumber: returnedHouse,
            city: 'Київ',
            suburb: a.district1 || '',
            resultType: 'address',
            source: 'kyiv-gis-exact-address-point'
          });
        }
      }

      // Точний будинок не знайдений — повертаємо порожньо.
      // Не підміняємо його приблизною точкою середини вулиці.
      sendSearchLog('kyiv_gis_results', {
        addressCount: results.length,
        streetCount: 0,
        queryStreet: street,
        requestedHouse: house
      });
      return results;
    }

    // Для запиту лише назви вулиці — шар 1.
    // Фільтруємо тільки за назвою, не скануємо довге поле opysrozt.
    const streetWhere = "ukrnamef = '" + streetSql + "'";
    const streetParams = new URLSearchParams({
      where: streetWhere,
      outFields: 'objectid,ukrnamef,codetype,districts,opysrozt,type_name',
      returnGeometry: 'true',
      outSR: '4326',
      resultRecordCount: '50',
      f: 'json'
    });
    const streetEndpoint =
      'https://gisserver-stage.kyivcity.gov.ua/mayno/rest/services/' +
      'KYIV_API/%D0%90%D0%B4%D1%80%D0%B5%D1%81%D0%B8/MapServer/1/query?';
    const streetData = await fetchSearchProvider(
      streetEndpoint + streetParams.toString(),
      'kyiv_gis_streets',
      { timeoutMs: 12000 }
    );

    if (!streetData.error && Array.isArray(streetData.features)) {
      for (const feature of streetData.features) {
        const a = feature.attributes || {};
        const returnedStreet = String(a.ukrnamef || '').trim();
        if (normalize(returnedStreet) !== normalize(street)) continue;

        const geometry = feature.geometry || {};
        const paths = Array.isArray(geometry.paths) ? geometry.paths : [];
        const points = paths.flat();
        if (!points.length) continue;

        const middle = points[Math.floor(points.length / 2)];
        if (!middle || middle.length < 2) continue;
        const lon = Number(middle[0]);
        const lat = Number(middle[1]);
        if (!validCoordinates(lat, lon)) continue;

        results.push({
          lat,
          lon,
          label: [returnedStreet, a.opysrozt, a.districts, 'Київ']
            .filter(Boolean).join(', '),
          name: returnedStreet,
          street: returnedStreet,
          city: 'Київ',
          suburb: a.districts || '',
          resultType: 'street',
          objectClass: 'highway',
          addressType: 'road',
          source: 'kyiv-gis-street-registry'
        });
      }
    }

    sendSearchLog('kyiv_gis_results', {
      addressCount: 0,
      streetCount: results.length,
      queryStreet: street
    });
    return results;
  }
  // --------------------------------------------------
  // 4. GEOAPIFY — резервний пошук через Railway
  // --------------------------------------------------

  async function searchGeoapify(searchText, structured = null) {
    const response = await fetchSearchProvider(
      MAP_API_URL + '/api/geoapify-search',
      'geoapify',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(structured
          ? { query: searchText, ...structured }
          : { query: searchText }),
        timeoutMs: 9000
      }
    );

    if (response.error) {
      throw new Error(response.error);
    }

    const rows = Array.isArray(response.results)
      ? response.results
      : [];

    return rows.map(function(item) {
      const categories = Array.isArray(item.categories)
        ? item.categories.join(' ')
        : '';

      return {
        lat: Number(item.lat),
        lon: Number(item.lon),
        label: item.formatted || item.address_line1 || item.name || searchText,
        name: item.name || item.street || '',
        street: item.street || '',
        housenumber: String(item.housenumber || '').toLowerCase(),
        city: item.city || item.town || item.village || item.municipality || '',
        state: item.state || '',
        county: item.county || '',
        suburb: item.suburb || item.district || '',
        resultType: item.result_type || '',
        objectClass: categories,
        addressType: item.result_type || '',
        source: 'geoapify'
      };
    }).filter(function(item) {
      return validCoordinates(item.lat, item.lon);
    });
  }

  // --------------------------------------------------
  // 4. NOMINATIM
  // --------------------------------------------------

  async function searchNominatim(searchText) {
    try {
      const params = new URLSearchParams({
        q: searchText + ', Україна',
        format: 'jsonv2',
        addressdetails: '1',
        namedetails: '1',
        extratags: '1',
        limit: '20',
        countrycodes: 'ua',
        bounded: '1',
        viewbox: '29.15,51.85,32.25,49.15',
        'accept-language': 'uk'
      });

      const data = await fetchSearchProvider(
        'https://nominatim.openstreetmap.org/search?' + params.toString(),
        'nominatim'
      );

      return data.map(function(item) {
        const address = item.address || {};
        const extra = item.extratags || {};

        return {
          lat: Number(item.lat),
          lon: Number(item.lon),

          label: item.display_name || searchText,

          name:
            item.name ||
            (item.namedetails && item.namedetails.name) ||
            '',

          street:
            address.road ||
            address.pedestrian ||
            address.residential ||
            address.street ||
            '',

          housenumber: String(
            address.house_number || ''
          ).toLowerCase(),

          city:
            address.city ||
            address.town ||
            address.village ||
            address.municipality ||
            '',

          state: address.state || '',
          county: address.county || '',

          suburb:
            address.suburb ||
            address.city_district ||
            '',

          resultType: item.type || '',
          objectClass: item.class || '',
          addressType: item.addresstype || '',

          extraTags: extra,

          source: 'nominatim'
        };
      }).filter(function(item) {
        return validCoordinates(item.lat, item.lon);
      });

    } catch (error) {
      console.warn('Nominatim search error:', error);
      return [];
    }
  }

  // --------------------------------------------------
  // 5. PHOTON
  // --------------------------------------------------

  async function searchPhoton(searchText) {
    try {
      const params = new URLSearchParams({
        q: searchText,
        lat: '50.4501',
        lon: '30.5234',
        limit: '20',
        lang: 'default',
        countrycode: 'UA',
        bbox: '29.15,49.15,32.25,51.85'
      });

      const data = await fetchSearchProvider(
        'https://photon.komoot.io/api/?' + params.toString(),
        'photon'
      );

      return (data.features || []).map(function(feature) {
        const coordinates = feature.geometry.coordinates;
        const p = feature.properties || {};

        return {
          lat: Number(coordinates[1]),
          lon: Number(coordinates[0]),

          label: [
            p.name,
            p.street,
            p.city,
            p.locality,
            p.district,
            p.country
          ].filter(Boolean).join(', '),

          name: p.name || '',
          street: p.street || '',

          housenumber: String(
            p.housenumber || ''
          ).toLowerCase(),

          city: p.city || p.locality || '',
          state: p.state || '',
          county: p.county || '',
          suburb: p.district || '',

          resultType: p.osm_value || '',
          objectClass: p.osm_key || '',

          source: 'photon'
        };
      }).filter(function(item) {
        return validCoordinates(item.lat, item.lon);
      });

    } catch (error) {
      console.warn('Photon search error:', error);
      return [];
    }
  }

  
  // --------------------------------------------------
  // 6. ШВИДКИЙ ПОШУК У ТРЬОХ ДЖЕРЕЛАХ ОДНОЧАСНО
  // --------------------------------------------------

  // Кеш діє протягом цієї сесії карти.
  // Повторний пошук тієї самої назви не робить
  // три нові мережеві запити.

  // Кешуємо лише знайдені результати. Порожні відповіді
  // не зберігаємо: джерело могло бути тимчасово недоступним.
  // Нова версія очищує старі результати, збережені під час збоїв GIS.
  const CACHE_STORAGE_KEY = 'parttime_map_search_cache_v24';
  const CACHE_TTL = 6 * 60 * 60 * 1000;

  // Окремо скидаємо кеш у пам'яті при зміні версії.
  // Інакше старі порожні відповіді v3 могли залишитися в Map
  // навіть після переходу на новий ключ localStorage v4.
  if (searchAddress.cacheVersion !== CACHE_STORAGE_KEY) {
    searchAddress.cache = new Map();
    searchAddress.cacheLoaded = false;
    searchAddress.cacheVersion = CACHE_STORAGE_KEY;
  }

  const cache = searchAddress.cache;

  if (!searchAddress.cacheLoaded) {
    try {
      const savedCache = JSON.parse(
        localStorage.getItem(CACHE_STORAGE_KEY) || '{}'
      );
      for (const [key, value] of Object.entries(savedCache)) {
        if (
          value &&
          Number.isFinite(value.time) &&
          Date.now() - value.time < CACHE_TTL &&
          Array.isArray(value.results)
        ) {
          cache.set(key, value);
        }
      }
    } catch (error) {
      console.warn('Не вдалося прочитати кеш пошуку:', error);
    }
    searchAddress.cacheLoaded = true;
  }

  async function searchAll(searchText) {
    const cacheKey = normalize(searchText);
    const now = Date.now();
    const cached = cache.get(cacheKey);

    if (cached && now - cached.time < CACHE_TTL && cached.results.length) {
      sendSearchLog('cache_hit', {
        searchText,
        resultCount: cached.results.length
      });
      return cached.results;
    }

    // Станції метро та об'єкти не шукаємо у вуличному шарі GIS.
    // Для них одразу використовуємо Geoapify; для адрес і вулиць
    // спочатку Kyiv GIS, а Geoapify — резервним джерелом.
    const isMetroQuery = !explicitCity && isMetroSearchText(searchText, explicitStreet || Boolean(requestedHouse));
    const isMallRequest = !explicitHousingComplex && (
      Boolean(requestedMall) || isMallSearchText(searchText) || isMallQuery
    );
    const isSettlementRequest = explicitCity;
    const isHealthcareRequest = explicitHealthcare ||
      Boolean(requestedHealthcare) || isKnownHealthcareSearchText(searchText);
    const isHousingComplexRequest = explicitHousingComplex ||
      isHousingComplexSearchText(searchText);
    const isAreaRequest = areaSearchIntent;
    let allResults = [];
    let shouldCacheResults = true;

    if (isMetroQuery || isMallRequest || isSettlementRequest ||
        isHealthcareRequest || isHousingComplexRequest || isAreaRequest) {
      const reason = isMetroQuery ? 'metro_query' :
        isMallRequest ? 'mall_query' :
        isSettlementRequest ? 'settlement_query' :
        isHealthcareRequest ? 'healthcare_query' :
        isHousingComplexRequest ? 'housing_complex_query' : 'area_query';
      sendSearchLog('provider_dispatch', {
        searchText,
        providers: ['geoapify'],
        reason
      });
      try {
        if (isMetroQuery) {
          // Для метро використовуємо структурований пошук за назвою об'єкта.
          // Вільний текст "станція метро X" часто повертає інші станції.
          // Використовуємо вже визначену картою назву станції.
          // Так у структурований запит потрапляє саме назва, без
          // службового префікса та уточнення міста.
          const stationName = String(placeName || '').trim();
          const structuredResults = await searchGeoapify(searchText, {
            name: stationName,
            city: 'Kyiv',
            country: 'Ukraine',
            type: 'amenity'
          });
          allResults.push(...structuredResults);

          // Geoapify іноді повертає непорожній список чужих станцій.
          // Тому резервний текстовий запит запускаємо, якщо серед
          // структурованих результатів НЕ знайдено саме потрібну станцію.
          if (!findMetroStation(allResults)) {
            const textResults = await searchGeoapify(searchText);
            allResults.push(...textResults);
          }
        } else if (isSettlementRequest) {
          // Geoapify type=city повертає міста, селища та села,
          // а не однойменні станції метро чи випадкові об'єкти.
          allResults = await searchGeoapify(placeName + ', Україна', {
            type: 'city'
          });
          sendSearchLog('settlement_provider_results', {
            requested: placeName,
            resultCount: allResults.length,
            candidates: allResults.slice(0, 8).map(function(item) {
              return {
                name: String(item.name || '').slice(0, 100),
                label: String(item.label || '').slice(0, 180),
                type: String(item.resultType || '').slice(0, 80),
                lat: item.lat,
                lon: item.lon
              };
            })
          });
        } else if (isAreaRequest) {
          // Район/масив шукаємо окремо від POI, щоб не прийняти
          // магазин або установу, у назві якої лише згадується район.
          allResults = await searchGeoapify(placeName + ', Київ');
          sendSearchLog('area_provider_results', {
            requested: placeName,
            resultCount: allResults.length,
            candidates: allResults.slice(0, 10).map(function(item) {
              return {
                name: String(item.name || '').slice(0, 100),
                label: String(item.label || '').slice(0, 180),
                type: String(item.resultType || '').slice(0, 80),
                suburb: String(item.suburb || '').slice(0, 80),
                lat: item.lat,
                lon: item.lon
              };
            })
          });
        } else if (isHealthcareRequest) {
          allResults = await searchGeoapify(searchText, {
            name: placeName, city: 'Kyiv', country: 'Ukraine', type: 'amenity'
          });
          sendSearchLog('healthcare_provider_results', {
            requested: placeName,
            resultCount: allResults.length,
            candidates: allResults.slice(0, 8).map(function(item) {
              return {
                name: String(item.name || '').slice(0, 100),
                label: String(item.label || '').slice(0, 180),
                type: String(item.resultType || '').slice(0, 80),
                categories: String(item.objectClass || '').slice(0, 120)
              };
            })
          });
        } else if (isHousingComplexRequest) {
          // Geoapify Geocoding API не підтримує type=building.
          // Будівлі повертаються як result_type=building у звичайному пошуку.
          allResults = await searchGeoapify(searchText, {
            name: placeName, city: 'Kyiv', country: 'Ukraine'
          });
          sendSearchLog('housing_provider_results', {
            requested: placeName,
            resultCount: allResults.length,
            candidates: allResults.slice(0, 8).map(function(item) {
              return {
                name: String(item.name || '').slice(0, 100),
                label: String(item.label || '').slice(0, 180),
                type: String(item.resultType || '').slice(0, 80),
                categories: String(item.objectClass || '').slice(0, 120)
              };
            })
          });
        } else if (requestedMall === 'Даринок' || requestedMall === 'Бессарабський ринок') {
          const isKyivNamedMarket = function(item) {
            const lat = Number(item.lat || 0);
            const lon = Number(item.lon || 0);
            if (!(lat >= 50.20 && lat <= 50.65 && lon >= 30.20 && lon <= 30.90)) return false;
            const candidateText = normalize(String(item.name || '') + ' ' + String(item.label || ''));
            const nameMatch = requestedMall === 'Даринок'
              ? ['даринок', 'даррінок', 'darynok', 'daryn'].some(token => candidateText.includes(token))
              : ['бесараб', 'бессараб', 'bessarab'].some(token => candidateText.includes(token));
            return nameMatch && isPOI(item) && !isMetro(item) && !isSettlement(item) && !isStreet(item);
          };
          const marketQueries = requestedMall === 'Даринок'
            ? ['Даринок, Київ, Україна', 'Darynok Market, Kyiv, Ukraine', 'ринок Даринок Київ']
            : ['Бессарабський ринок, Київ, Україна', 'Bessarabsky Market, Kyiv, Ukraine', 'Бесарабський ринок, Київ'];
          const firstMarketResults = await searchGeoapify(
            requestedMall + ', Київ',
            { name: requestedMall, city: 'Kyiv', country: 'Ukraine', type: 'amenity' }
          );
          allResults.push(...firstMarketResults);
          let marketFound = firstMarketResults.some(isKyivNamedMarket);
          for (const marketQuery of marketQueries) {
            if (marketFound) break;
            const batch = await searchGeoapify(marketQuery);
            allResults.push(...batch);
            marketFound = batch.some(isKyivNamedMarket);
          }
          sendSearchLog('kyiv_market_search', {
            requested: requestedMall,
            foundInKyiv: marketFound,
            candidates: allResults.filter(isKyivNamedMarket).slice(0, 8).map(item => ({
              name: item.name, label: item.label, lat: item.lat, lon: item.lon
            }))
          });
        } else if (requestedMall === 'Respublika Park') {
          // Шукаємо саме ТРЦ, а не довільний об'єкт зі словом Park.
          // Офіційна адреса ТРЦ: Кільцева дорога, 1, Київ.
          // Спочатку просимо Geoapify знайти сам об'єкт за назвою,
          // а не магазини, які розташовані всередині ТРЦ.
          const structuredMallResults = await searchGeoapify(
            'Республіка Парк, Київ',
            {
              name: 'Республіка Парк',
              city: 'Kyiv',
              country: 'Ukraine',
              type: 'amenity'
            }
          );
          allResults.push(...structuredMallResults);

          const isExactRespublikaPark = function(item) {
            const candidateName = normalize(item.name || '')
              .replace(/^(?:трц|тц)\s+/u, '');
            return candidateName === 'республіка парк' ||
              candidateName === 'respublika park';
          };

          let exactMallFound = structuredMallResults.some(isExactRespublikaPark);
          const mallQueries = [
            'ЖК Республіка, Київ',
            'Respublika Park, Кільцева дорога, 1, Київ',
            'ТРЦ Respublika Park, Київ',
            'Respublika Park shopping mall, Kyiv, Ukraine',
            'Республіка Парк, Київ',
            'Respublika Park, Теремки, Київ'
          ];
          for (const mallQuery of mallQueries) {
            if (exactMallFound) break;
            const batch = await searchGeoapify(mallQuery);
            allResults.push(...batch);
            exactMallFound = batch.some(isExactRespublikaPark);
          }
          sendSearchLog('respublika_provider_candidates', {
            foundExactName: exactMallFound,
            queryCount: mallQueries.length,
            candidates: allResults.slice(0, 12).map(function(item) {
              return {
                name: String(item.name || '').slice(0, 100),
                label: String(item.label || '').slice(0, 180),
                type: String(item.resultType || '').slice(0, 80),
                categories: String(item.objectClass || '').slice(0, 120),
                lat: item.lat,
                lon: item.lon
              };
            })
          });
        } else {
          allResults = await searchGeoapify(searchText);
        }
      } catch (error) {
        sendSearchLog('geoapify_fallback_failed', {
          searchText,
          reason,
          message: String(error && error.message || error).slice(0, 250)
        });
      }
    } else {
      // Адреси та вулиці перевіряємо в обох джерелах.
      // Непорожня відповідь Kyiv GIS ще не означає, що потрібну адресу знайдено.
      sendSearchLog('provider_dispatch', {
        searchText,
        providers: ['kyiv_gis', 'geoapify'],
        strategy: 'parallel_merge'
      });

      const russianVariant = russianStreetVariant(placeName);
      const providerQueries = [searchText];
      if (russianVariant && russianVariant !== normalize(placeName)) {
        const houseSuffix = requestedHouse ? ' ' + requestedHouse : '';
        providerQueries.push(russianVariant + houseSuffix + ', Київ');
      }

      const providerResults = await Promise.allSettled(
        providerQueries.flatMap(function(query) {
          return [
            searchKyivBuildingDatabase(query),
            searchGeoapify(query)
          ];
        })
      );

      let kyivGisCount = 0;
      let geoapifyCount = 0;

      if (providerResults[0].status === 'fulfilled') {
        kyivGisCount = providerResults[0].value.length;
        allResults.push(...providerResults[0].value);
      } else {
        sendSearchLog('provider_failed', {
          provider: 'kyiv_gis',
          message: String(providerResults[0].reason && providerResults[0].reason.message || providerResults[0].reason).slice(0, 250)
        });
      }

      if (providerResults[1].status === 'fulfilled') {
        geoapifyCount = providerResults[1].value.length;
        allResults.push(...providerResults[1].value);
      } else {
        sendSearchLog('provider_failed', {
          provider: 'geoapify',
          message: String(providerResults[1].reason && providerResults[1].reason.message || providerResults[1].reason).slice(0, 250)
        });
      }

      sendSearchLog('provider_merge_summary', {
        kyivGisCount,
        geoapifyCount,
        mergedCount: allResults.length,
        strategy: 'parallel_merge'
      });

      // Якщо міський GIS не відповів або не повернув даних,
      // не зберігаємо загальні результати Geoapify як відповідь на адресу.
      // Інакше наступні пошуки повторно отримують застарілі/сторонні місця.
      if (kyivGisCount === 0) {
        shouldCacheResults = false;
      }
    }

    const uniqueResults = [];
    const seen = new Map();

    for (const item of allResults) {
      const key = item.lat.toFixed(5) + ',' + item.lon.toFixed(5);
      if (!seen.has(key)) {
        seen.set(key, uniqueResults.length);
        uniqueResults.push({ ...item });
      } else {
        const existing = uniqueResults[seen.get(key)];
        for (const field of Object.keys(item)) {
          if (
            (existing[field] === undefined || existing[field] === null || existing[field] === '') &&
            item[field] !== undefined && item[field] !== null && item[field] !== ''
          ) {
            existing[field] = item[field];
          }
        }
      }
    }

    // Порожній масив не кешуємо, щоб тимчасовий збій GIS/API
    // не блокував наступні спроби пошуку.
    if (uniqueResults.length && shouldCacheResults) {
      cache.set(cacheKey, { time: Date.now(), results: uniqueResults });

      while (cache.size > 150) {
        cache.delete(cache.keys().next().value);
      }

      try {
        const savedCache = {};
        for (const [key, value] of cache.entries()) {
          savedCache[key] = value;
        }
        localStorage.setItem(CACHE_STORAGE_KEY, JSON.stringify(savedCache));
      } catch (error) {
        console.warn('Не вдалося зберегти кеш пошуку:', error);
      }
    }

    return uniqueResults;
  }

  // --------------------------------------------------
  // 7. ПОРІВНЯННЯ НАЗВ
  // --------------------------------------------------

  function nameMatches(resultName, requestedName) {
  const found = normalize(resultName);
  const wanted = normalize(requestedName);

  if (!found || !wanted) return false;

  const foundRussianVariant = russianStreetVariant(found);
  const wantedRussianVariant = russianStreetVariant(wanted);
  if (
    (foundRussianVariant && foundRussianVariant === wanted) ||
    (wantedRussianVariant && found === wantedRussianVariant) ||
    (foundRussianVariant && wantedRussianVariant && foundRussianVariant === wantedRussianVariant)
  ) return true;
  if (found === wanted) return true;

  // Точний збіг окремого слова або фрази.
  if (
    found.startsWith(wanted + ' ') ||
    found.endsWith(' ' + wanted) ||
    found.includes(' ' + wanted + ' ')
  ) {
    return true;
  }

  // Перевіряємо помилки всередині слова.
  function isCloseWord(a, b) {
    if (a === b) return true;

    // Не порівнюємо зовсім різні за довжиною слова.
    if (Math.abs(a.length - b.length) > 1) return false;

    let differences = 0;
    let i = 0;
    let j = 0;

    while (i < a.length && j < b.length) {
      if (a[i] === b[j]) {
        i++;
        j++;
        continue;
      }

      differences++;

      if (differences > 1) return false;

      if (a.length > b.length) {
        i++;
      } else if (b.length > a.length) {
        j++;
      } else {
        i++;
        j++;
      }
    }

    if (i < a.length || j < b.length) {
      differences++;
    }

    return differences <= 1;
  }

  const foundWords = found.split(' ');
  const wantedWords = wanted.split(' ');

  return wantedWords.every(function(wantedWord) {
    return foundWords.some(function(foundWord) {
      return isCloseWord(foundWord, wantedWord);
    });
  });
}

  // --------------------------------------------------
  // 8. ВИЗНАЧЕННЯ ТИПУ ОБ'ЄКТА
  // --------------------------------------------------

  // Отримуємо назву знайденого місця.
  function getPlaceName(item) {
    return (
      item.name ||
      item.street ||
      item.label ||
      ''
    );
  }

  // Об'єднуємо типи об'єкта з усіх трьох джерел.
  function getItemType(item) {
    return [
      item.resultType,
      item.objectClass,
      item.addressType
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase();
  }

  function isMetro(item) {

  const type = getItemType(item);
  const label = normalize(item.label);
  const name = normalize(item.name);

  // Станція метро повинна бути саме в Києві,
  // а не в іншому місті Київської області.
  const isInKyiv =
    Number(item.lat) >= 50.20 &&
    Number(item.lat) <= 50.65 &&
    Number(item.lon) >= 30.20 &&
    Number(item.lon) <= 30.90;

  if (!isInKyiv) {
    return false;
  }

  // Приймаємо тільки станції, метро або підземку.
  return (
    type.includes('station') ||
    type.includes('subway') ||
    type.includes('metro') ||
    label.includes('станція метро') ||
    label.includes('станция метро') ||
    label.includes('метро') ||
    name.includes('станція метро') ||
    name.includes('станция метро')
  );
}

  function isSettlement(item) {
    const type = getItemType(item);

    return (
      type.includes('city') ||
      type.includes('town') ||
      type.includes('village') ||
      type.includes('municipality') ||
      type.includes('hamlet') ||
      type.includes('locality') ||
      type.includes('administrative') ||
      type.includes('place')
    );
  }

  function isStreet(item) {
    const type = getItemType(item);

    return (
      type.includes('street') ||
      type.includes('road') ||
      type.includes('residential') ||
      type.includes('highway') ||
      type.includes('pedestrian') ||
      type.includes('living_street')
    );
  }

  function isPOI(item) {
    const type = getItemType(item);
    const extra = item.extraTags || {};

    const poiWords = [
      'shop',
      'mall',
      'supermarket',
      'commercial',
      'retail',
      'amenity',
      'hospital',
      'clinic',
      'pharmacy',
      'school',
      'university',
      'college',
      'kindergarten',
      'restaurant',
      'cafe',
      'cinema',
      'theatre',
      'museum',
      'attraction',
      'tourism',
      'leisure',
      'park',
      'sports',
      'stadium',
      'station',
      'bus_station',
      'railway',
      'public_transport',
      'bank',
      'atm',
      'post_office',
      'fuel',
      'marketplace',
      'office',
      'healthcare',
      'building'
    ];

    const typeMatches = poiWords.some(function(word) {
      return type.includes(word);
    });

    const extraMatches = Boolean(
      extra.shop ||
      extra.amenity ||
      extra.tourism ||
      extra.leisure ||
      extra.healthcare ||
      extra.office ||
      extra.brand ||
      extra.operator
    );

    return typeMatches || extraMatches;
  }

  // --------------------------------------------------
  // 9. ОЦІНКА РЕЗУЛЬТАТІВ
  // --------------------------------------------------

  function getNameScore(item, requestedName) {
    const wanted = normalize(requestedName);
    const name = normalize(item.name);
    const label = normalize(item.label);

    let score = 0;

    if (name === wanted) {
      score += 100;
    } else if (nameMatches(name, wanted)) {
      score += 70;
    }

    if (label === wanted) {
      score += 60;
    } else if (nameMatches(label, wanted)) {
      score += 35;
    }

    if (isPOI(item)) {
      score += 10;
    }

    if (isSettlement(item)) {
      score += 10;
    }

    if (isStreet(item)) {
      score += 5;
    }

    return score;
  }

  function bestMatch(results, requestedName, filter) {
    const matches = results.filter(function(item) {
      const nameMatchesQuery =
        nameMatches(getPlaceName(item), requestedName) ||
        nameMatches(item.label, requestedName);

      return (
        nameMatchesQuery &&
        (!filter || filter(item))
      );
    });

    matches.sort(function(a, b) {
      return (
        getNameScore(b, requestedName) -
        getNameScore(a, requestedName)
      );
    });

    return matches[0] || null;
  }

  // --------------------------------------------------
  // 10. ПОШУК МЕТРО
  // --------------------------------------------------

  function findMetroStation(results) {
    const wanted = normalize(placeName);
    const knownStation = MAP_METRO_NAMES.some(function(name) {
      return normalize(name) === wanted;
    });

    const ranked = results.map(function(item) {
      const type = getItemType(item);
      const name = normalize(item.name);
      const label = normalize(item.label);
      const exactName = name === wanted;
      const labelMatch = nameMatches(label, placeName);
      const inKyiv =
        Number(item.lat) >= 50.20 && Number(item.lat) <= 50.65 &&
        Number(item.lon) >= 30.20 && Number(item.lon) <= 30.90;
      const street = isStreet(item);
      const settlement = isSettlement(item);
      const stationType =
        type.includes('station') ||
        type.includes('subway') ||
        type.includes('metro') ||
        type.includes('railway') ||
        type.includes('public_transport') ||
        type.includes('transport');
      const nameMatch = nameMatches(name, placeName) || labelMatch;

      // Geoapify іноді повертає станцію метро як amenity без категорії
      // station/metro. Дозволяємо такий результат лише коли є щонайменше
      // два точні однойменні результати в одному кластері до 600 метрів.
      // Це відсікає однойменні об'єкти в іншій частині Києва.
      const nearbyExactNameCount = results.filter(function(other) {
        if (other === item || normalize(other.name) !== wanted) return false;
        const otherLat = Number(other.lat);
        const otherLon = Number(other.lon);
        const distanceMeters = Math.hypot(
          (Number(item.lat) - otherLat) * 111000,
          (Number(item.lon) - otherLon) * 111000 *
            Math.cos(Number(item.lat) * Math.PI / 180)
        );
        return distanceMeters <= 600;
      }).length + 1;

      const knownStationCluster = knownStation && exactName &&
        nearbyExactNameCount >= 2;
      const accepted = inKyiv && nameMatch && !street && !settlement &&
        (isMetro(item) || stationType || knownStationCluster);

      let reason = 'назва не збігається';
      if (!inKyiv) reason = 'поза межами Києва';
      else if (street) reason = 'визначено як вулицю';
      else if (settlement) reason = 'визначено як населений пункт';
      else if (!nameMatch) reason = 'назва не збігається';
      else if (!isMetro(item) && !stationType && !knownStationCluster) {
        reason = 'немає ознак станції метро';
      } else reason = 'ПРИЙНЯТО';

      return {
        item,
        accepted,
        score: (exactName ? 1000 : 0) +
          (isMetro(item) ? 300 : 0) +
          (stationType ? 200 : 0) +
          (labelMatch ? 50 : 0),
        diagnostic: {
          name: String(item.name || '').slice(0, 100),
          label: String(item.label || '').slice(0, 180),
          type: String(item.resultType || item.addressType || '').slice(0, 100),
          categories: String(item.objectClass || '').slice(0, 140),
          lat: item.lat,
          lon: item.lon,
          exactName,
          labelMatch,
          isMetro: isMetro(item),
          stationType,
          nearbyExactNameCount,
          knownStationCluster,
          isStreet: street,
          isSettlement: settlement,
          accepted,
          reason
        }
      };
    });

    const matches = ranked.filter(entry => entry.accepted)
      .sort((a, b) => b.score - a.score);

    sendSearchLog('search_match_diagnostics', {
      stage: 'metro_station_selection',
      requested: placeName,
      knownStation,
      candidatesTotal: results.length,
      acceptedCount: matches.length,
      rejected: ranked.filter(entry => !entry.accepted).slice(0, 10).map(entry => entry.diagnostic),
      accepted: matches.slice(0, 5).map(entry => entry.diagnostic)
    });

    return matches.length ? matches[0].item : null;
  }

  // --------------------------------------------------
  // 11. ПОШУК НАСЕЛЕНОГО ПУНКТУ
  // --------------------------------------------------

  function findSettlement(results) {
    return bestMatch(
      results,
      placeName,
      isSettlement
    );
  }

  function isAreaResult(item) {
    const type = getItemType(item);
    const wanted = normalize(placeName);
    const name = normalize(item.name || '');
    const labelFirst = normalize(String(item.label || '').split(',')[0]);
    const suburb = normalize(item.suburb || '');
    const areaType = /(?:district|suburb|neighbou?rhood|quarter|borough|city_district|administrative)/iu.test(type);
    const exactName = name === wanted || labelFirst === wanted || suburb === wanted;
    const clearlySettlement = /(?:city|town|village|municipality|hamlet|locality)/iu.test(type);
    return areaType && exactName && !clearlySettlement &&
      !isMetro(item) && !isStreet(item) && !isPOI(item);
  }

  function findArea(results) {
    const matches = results.filter(isAreaResult);
    matches.sort(function(a, b) {
      const score = item =>
        (normalize(item.name) === normalize(placeName) ? 100 : 0) +
        (normalize(String(item.label || '').split(',')[0]) === normalize(placeName) ? 50 : 0);
      return score(b) - score(a);
    });
    return matches[0] || null;
  }

  // --------------------------------------------------
  // 12. ПОШУК ТРЦ, МАГАЗИНІВ ТА ІНШИХ ОБ'ЄКТІВ
  // --------------------------------------------------

  function isHealthcareResult(item) {
    const type = getItemType(item);
    const healthcareCategory =
      /(?:healthcare|hospital|clinic|doctors|dentist|medical|amenity\s*[:.]?\s*(?:hospital|clinic))/iu.test(type);
    const exactKnownName = Boolean(requestedHealthcare) &&
      (nameMatches(item.name, requestedHealthcare) ||
       nameMatches(item.label, requestedHealthcare));
    return healthcareCategory || exactKnownName;
  }

  function isHousingComplexResult(item) {
    const type = getItemType(item);
    const rawName = normalize(item.name || '');
    const rawLabel = normalize(item.label || '');
    const nameMatch = rawName.match(/^(?:жк|житловий комплекс)\s+(.+)$/u);
    const labelMatch = rawLabel.match(/(?:^|\s)(?:жк|житловий комплекс)\s+(.+)$/u);
    const housingName = nameMatch ? nameMatch[1] : '';
    const labelHousingName = labelMatch ? labelMatch[1] : '';
    const hasHousingType = Boolean(nameMatch);
    const hasBuildingCategory = /(?:building|residential|apartments|house)/iu.test(type);
    const exactComplexName =
      nameMatches(housingName, placeName) ||
      nameMatches(labelHousingName, placeName);
    const looksLikeConstruction = /^(?:будівництво|будмайданчик|майданчик)/u.test(rawName);

    // У Geoapify реальні ЖК часто мають result_type=amenity,
    // тому категорія building не є обов'язковою. Але назва самого
    // об'єкта мусить починатися з "ЖК", щоб не взяти ТРЦ, басейн
    // чи сторонній об'єкт із такою самою частиною адреси.
    return hasHousingType && exactComplexName && !looksLikeConstruction &&
      (!isMetro(item) && !isSettlement(item) && !isStreet(item)) &&
      (hasBuildingCategory || type.includes('amenity') || !type);
  }

  function findPOI(results) {
    return bestMatch(
      results,
      placeName,
      function(item) {
        const medicalMatch = (explicitHealthcare || requestedHealthcare)
          ? isHealthcareResult(item)
          : isPOI(item);
        return medicalMatch && !isMetro(item) &&
          !isSettlement(item) && !isStreet(item);
      }
    );
  }

  // --------------------------------------------------
  // 13. ПОШУК ВУЛИЦІ
  // --------------------------------------------------

  function findStreet(results) {
    return bestMatch(
      results,
      placeName,
      isStreet
    );
  }

  // --------------------------------------------------
  // 14. ПОШУК БУДИНКУ
  // --------------------------------------------------



  // Резервний довідник викликається лише після невдачі основного пошуку.
  async function searchKyivDictionaryFallback(street, house) {
    setStatus("Перевіряємо резервний адресний довідник Києва...");
    try {
      const response = await fetch(
        MAP_API_URL + "/api/kyiv-dictionary-search",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            street: String(street || ""),
            house: String(house || "")
          })
        }
      );
      let data = await response.json();
      if (!response.ok || !data.success) {
        sendSearchLog("dictionary_fallback_unavailable", {
          status: response.status,
          error: data.error || ""
        });
        return null;
      }

      // Якщо вулицю ввели російською, повторюємо лише резервний пошук
      // з додатковим українським варіантом. Початковий текст не змінюємо.
      if ((!data.found || !data.result) && russianStreetVariant(street)) {
        const variant = russianStreetVariant(street);
        if (variant && variant !== normalize(street)) {
          const retryResponse = await fetch(
            MAP_API_URL + "/api/kyiv-dictionary-search",
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ street: variant, house: String(house || "") })
            }
          );
          const retryData = await retryResponse.json();
          if (retryResponse.ok && retryData.success && retryData.found && retryData.result) {
            data = retryData;
          }
        }
      }

      if (!data.found || !data.result) {
        sendSearchLog("dictionary_fallback_not_found", {
          street, house, reason: data.reason || ""
        });
        return null;
      }
      data.result.originalStreetQuery = String(street || "");
      data.result.aliasNotice = data.result.renamedFrom
        ? "ℹ️ «" + data.result.renamedFrom + "» — сучасна назва: «" + data.result.street + "»."
        : "";
      sendSearchLog("dictionary_fallback_found", {
        street: data.result.street,
        renamedFrom: data.result.renamedFrom || "",
        house,
        exact: data.result.exact,
        lat: data.result.lat,
        lon: data.result.lon
      });
      return data.result;
    } catch (error) {
      sendSearchLog("dictionary_fallback_error", {
        message: String(error && error.message || error).slice(0, 250)
      });
      return null;
    }
  }


  function findExactHouse(results, houseNumber) {
  const wantedNumber = String(houseNumber)
    .toLowerCase()
    .trim();

  const matches = results.filter(function(item) {
    return (
      String(item.housenumber || '').toLowerCase().trim() === wantedNumber &&
      (
        nameMatches(item.street, placeName) ||
        nameMatches(item.name, placeName) ||
        normalize(item.label).includes(normalize(placeName))
      )
    );
  });

  return matches[0] || null;
}


  // --------------------------------------------------
  // 15. ПОКАЗ ЗНАЙДЕНОГО МІСЦЯ
  // --------------------------------------------------

  function showSelectedPlace(item, message) {
    if (typeof adminModeActive !== 'undefined' && adminModeActive) {
      if (mode === 'admin_marker') {
        choosePlace(item.lat, item.lon, item.label || 'Знайдене місце');
        setStatus('Знайдено місце. Пересуньте мітку за потреби та натисніть зелену галочку.');
      } else {
        selectAdminSearchLocation(item);
      }
      return;
    }

    if (mode === 'view') {
      if (searchAddress.highlight) {
        map.removeLayer(searchAddress.highlight);
        searchAddress.highlight = null;
      }

      // У режимі перегляду лише підсвічуємо місце колом,
      // не створюючи звичайну картографічну мітку.
      searchAddress.highlight = L.circleMarker(
        [item.lat, item.lon],
        {
          radius: 11,
          color: '#ca8a04',
          weight: 3,
          opacity: 1,
          fillColor: '#facc15',
          fillOpacity: 0.28,
          interactive: true
        }
      ).addTo(map);

      searchAddress.highlight.bindPopup(
        String(item.label || 'Знайдене місце')
      );

      map.setView([item.lat, item.lon], 19);

      setStatus(
        (item.aliasNotice ? item.aliasNotice + " " : "") +
        message + " " + item.label
      );
      return;
    }

    choosePlace(item.lat, item.lon, item.label);
    if (selectedPlace && item.aliasNotice) {
      selectedPlace.aliasNotice = item.aliasNotice;
    }

    // Для вакансії карта сама підтверджує знайдений результат
    // тим самим обробником, який викликає зелена галочка.
    // Домашню позначку автоматично не зберігаємо.
    if (mode === 'vacancy') {
      scheduleVacancyAutoSave();
      return;
    }

    setStatus(message);
  }

  // --------------------------------------------------
  // 16. ОСНОВНА ЛОГІКА ПОШУКУ
  // --------------------------------------------------

  try {
    let selectedPlace = null;
    let resultMessage = '';
    // Прапорець оголошений тут, бо використовується і всередині,
    // і після гілки пошуку метро.
    let knownMetro = false;
    // Зберігаємо початкову назву вулиці для резервного словника:
    // результати сторонніх провайдерів не повинні її змінювати.
    const dictionaryStreetName = placeName;

    setStatus('Шукаємо місце...');

    // Спочатку виконуємо один загальний пошук.

  
    const searchLocality = requestedLocality || (explicitCity ? '' : 'Київ');
    const metroIntent = !explicitCity && !explicitStreet && !requestedHouse &&
      (explicitMetro || isMetroSearchText(placeName, false));
    const scopedQuery = explicitCity
      ? placeName + ', Україна'
      : requestedHouse
        ? placeName + ' ' + requestedHouse + ', ' + searchLocality
        : explicitHousingComplex
          ? 'ЖК ' + placeName + ', ' + searchLocality
          : metroIntent
            ? 'станція метро ' + placeName + ', ' + searchLocality
            : placeName + ', ' + searchLocality;

    let results = await searchAll(scopedQuery);

    function belongsToRequestedLocality(item) {
      if (!searchLocality) return true;

      const city = normalize(item.city);
      const suburb = normalize(item.suburb);
      const wanted = normalize(searchLocality);

      // Geoapify іноді повертає назву столиці латиницею,
      // навіть коли запит і мова відповіді українські.
      const kyivNames = ['київ', 'kyiv', 'kiev', 'киев'];
      if (kyivNames.includes(wanted)) {
        if (kyivNames.includes(city) || kyivNames.includes(suburb)) {
          return true;
        }

        // Якщо провайдер не заповнив city, перевіряємо координати
        // в межах міста Києва, а не відкидаємо коректну адресу.
        const lat = Number(item.lat);
        const lon = Number(item.lon);
        return Number.isFinite(lat) && Number.isFinite(lon) &&
          lat >= 50.20 && lat <= 50.65 &&
          lon >= 30.20 && lon <= 30.90;
      }

      // Для інших населених пунктів залишаємо точну перевірку,
      // щоб не приймати сусідні міста Київської області.
      return city === wanted || suburb === wanted;
    }
    results = results.filter(belongsToRequestedLocality);

    // Якщо очищений запит не дав відповідного результату,
    // пробуємо початковий текст.



    
    // ------------------------------------------------
    // А. ПОШУК БУДИНКУ
    // ------------------------------------------------

    if (requestedHouse) {
      setStatus('Шукаємо адресу будинку ' + requestedHouse + '...');

      selectedPlace = findExactHouse(
        results,
        requestedHouse
      );

      if (selectedPlace) {
        resultMessage = '✅ Знайдено точну адресу:';
      } else {
        const dictionaryLocality = normalize(requestedLocality || "Київ");
        const dictionaryAllowed =
          !explicitCity &&
          (!requestedLocality || ["київ", "kyiv", "kiev", "киев"].includes(dictionaryLocality)) &&
          !explicitHousingComplex &&
          !explicitHealthcare &&
          !requestedHealthcare &&
          !requestedMall &&
          !isMallQuery;

        if (dictionaryAllowed) {
          selectedPlace = await searchKyivDictionaryFallback(dictionaryStreetName, requestedHouse);
          if (selectedPlace) {
            resultMessage = selectedPlace.message ||
              "📚 Знайдено адресу в резервній базі:";
          }

          // Якщо база не має координат будинку, пробуємо знайти саму вулицю.
          // Це дозволяє поставити орієнтовну мітку замість повної відмови.
          if (!selectedPlace) {
            selectedPlace = await searchKyivDictionaryFallback(dictionaryStreetName, "");
            if (selectedPlace) {
              resultMessage = "📍 Будинок не знайдено; мітку встановлено за координатами вулиці:";
            }
          }
        }

        if (!selectedPlace) {
          setStatus(
            "❌ Точний будинок №" + requestedHouse +
            " не знайдено в основному пошуку та резервній базі. " +
            "Мітку не збережено. Перевірте номер або назву вулиці."
          );
          return;
        }
      }

    } else {
      
      // ------------------------------------------------
      // Б. ПОШУК НАЗВИ БЕЗ НОМЕРА БУДИНКУ
      // ------------------------------------------------

      
      // Метро шукаємо першим, якщо введено його назву
      // або користувач явно вказав слово "метро".

    
      const metroNames = [
        'Академмістечко',
        'Житомирська',
        'Святошин',
        'Нивки',
        'Берестейська',
        'Шулявська',
        'Політехнічний інститут',
        'Вокзальна',
        'Університет',
        'Театральна',
        'Хрещатик',
        'Арсенальна',
        'Дніпро',
        'Гідропарк',
        'Лівобережна',
        'Дарниця',
        'Чернігівська',
        'Лісова',
        'Сирець',
        'Дорогожичі',
        'Лук’янівська',
        'Лук’янівка',
        'Золоті ворота',
        'Палац спорту',
        'Кловська',
        'Печерська',
        'Звіринецька',
        'Дружби народів',
        'Видубичі',
        'Славутич',
        'Осокорки',
        'Позняки',
        'Харківська',
        'Вирлиця',
        'Бориспільська',
        'Червоний хутір',
        'Теремки',
        'Іподром',
        'Виставковий центр',
        'Васильківська',
        'Голосіївська',
        'Деміївська',
        'Либідська',
        'Палац Україна',
        'Олімпійська',
        'Площа Українських Героїв',
        'Площа Льва Толстого',
        'Майдан Незалежності',
        'Поштова площа',
        'Контрактова площа',
        'Тараса Шевченка',
        'Почайна',
        'Петрівка',
        'Оболонь',
        'Мінська',
        'Героїв Дніпра'
      ];

      // Типові помилки та відмінювання назв станцій.
      const metroAliases = {
        'лукяновку': 'Лук’янівська',
        'лукянівку': 'Лук’янівська',
        'лукьяновку': 'Лук’янівська',
        'лукяновка': 'Лук’янівська',
        'лукьяновка': 'Лук’янівська',
        'лукянівка': 'Лук’янівська',

        'бориспільськку': 'Бориспільська',
        'бориспільську': 'Бориспільська',
        'бориспольскую': 'Бориспільська',

        'лісову': 'Лісова',
        'лісовой': 'Лісова',

        'позняках': 'Позняки',
        'позняків': 'Позняки',

        'осокорках': 'Осокорки',
        'осокорків': 'Осокорки'
      };

      // Відстань між словами за кількістю помилок.
      function spellingDistance(a, b) {
        const matrix = [];

        for (let i = 0; i <= a.length; i++) {
          matrix[i] = [i];
        }

        for (let j = 0; j <= b.length; j++) {
          matrix[0][j] = j;
        }

        for (let i = 1; i <= a.length; i++) {
          for (let j = 1; j <= b.length; j++) {
            const cost = a[i - 1] === b[j - 1] ? 0 : 1;

            matrix[i][j] = Math.min(
              matrix[i - 1][j] + 1,
              matrix[i][j - 1] + 1,
              matrix[i - 1][j - 1] + cost
            );
          }
        }

        return matrix[a.length][b.length];
      }

      // Визначаємо правильну назву станції.
      function resolveMetroName(value) {
        const wanted = normalize(value);

        if (metroAliases[wanted]) {
          return metroAliases[wanted];
        }

        // Спочатку перевіряємо точний збіг.
        const exact = metroNames.find(function(name) {
          return normalize(name) === wanted;
        });

        if (exact) {
          return exact;
        }

        // Дозволяємо одну помилку в короткій назві та до двох
        // помилок у довгих назвах (зайва/пропущена літера).
        // Виправляємо лише тоді, коли збіг рівно один.
        const closeMatches = metroNames.filter(function(name) {
          const candidate = normalize(name);
          const longName = candidate.length >= 10 && wanted.length >= 10;
          const maxDistance = longName ? 2 : 1;

          return (
            candidate.length >= 5 &&
            Math.abs(candidate.length - wanted.length) <= maxDistance &&
            spellingDistance(candidate, wanted) <= maxDistance
          );
        });

        // Якщо знайдено лише один варіант — використовуємо його.
        // Якщо варіантів декілька — нічого не вгадуємо.
        return closeMatches.length === 1
          ? closeMatches[0]
          : null;
      }

      const correctedMetroName = resolveMetroName(placeName);

      if (correctedMetroName) {
        placeName = correctedMetroName;
      }

      knownMetro = Boolean(correctedMetroName);

      if (!explicitCity && !explicitStreet && (explicitMetro || knownMetro)) {
        setStatus('🚇 Шукаємо станцію метро...');

        // Спочатку перевіряємо результати загального пошуку.
        // Додатковий запит до Geoapify — лише якщо станцію не знайдено.
        selectedPlace = findMetroStation(results);

        if (!selectedPlace) {
          const explicitMetroQuery = 'станція метро ' + placeName + ', Київ';
          // Не надсилаємо повторно той самий запит до провайдера.
          if (normalize(scopedQuery) !== normalize(explicitMetroQuery)) {
            const metroResults = await searchAll(explicitMetroQuery);
            selectedPlace = findMetroStation(metroResults);
          }
        }

        if (selectedPlace) {
          resultMessage = '🚇 Знайдено станцію метро:';
        } else {
          setStatus('🚇 Станцію не підтверджено. Перевіряємо інші типи місць...');
        }
      }
      
      // --------------------------------------------------
      // ПОШУК МІСТ І НАСЕЛЕНИХ ПУНКТІВ
      // --------------------------------------------------

      if (!selectedPlace && areaSearchIntent) {
        setStatus('🗺️ Шукаємо район або житловий масив...');
        selectedPlace = findArea(results);
        if (selectedPlace) resultMessage = '🗺️ Знайдено район або масив:';
      }

      if (!selectedPlace && !explicitStreet && !areaSearchIntent) {
        setStatus('🏙️ Шукаємо населений пункт...');

        selectedPlace = findSettlement(results);

        if (selectedPlace) {
          resultMessage = '🏙️ Знайдено населений пункт:';
        }
      }

      // Торгові центри, магазини, лікарні,
      // аптеки, школи, парки та інші об'єкти.

      if (!selectedPlace && explicitHousingComplex) {
        setStatus('🏢 Шукаємо житловий комплекс...');
        selectedPlace = bestMatch(results, placeName, isHousingComplexResult);
        if (selectedPlace) resultMessage = '🏢 Знайдено житловий комплекс:';
      }

      if (!selectedPlace && (explicitHealthcare || requestedHealthcare)) {
        setStatus('🏥 Шукаємо медичний заклад...');
        selectedPlace = findPOI(results);
        if (selectedPlace) resultMessage = '🏥 Знайдено медичний заклад:';
      }

      if (!selectedPlace && !explicitHousingComplex && !explicitStreet && !areaSearchIntent) {
        setStatus(isMallQuery
          ? '🛍️ Шукаємо торговий центр...'
          : 'Шукаємо торгові центри та інші об’єкти...');

        if (requestedMall || isMallSearchText(originalQuery) || isMallSearchText(placeName)) {
          if (requestedMall === 'Даринок' || requestedMall === 'Бессарабський ринок') {
            selectedPlace = results.find(function(item) {
              const lat = Number(item.lat || 0);
              const lon = Number(item.lon || 0);
              if (!(lat >= 50.20 && lat <= 50.65 && lon >= 30.20 && lon <= 30.90)) return false;
              const candidateText = normalize(String(item.name || '') + ' ' + String(item.label || ''));
              const nameMatch = requestedMall === 'Даринок'
                ? ['даринок', 'даррінок', 'darynok', 'daryn'].some(token => candidateText.includes(token))
                : ['бесараб', 'бессараб', 'bessarab'].some(token => candidateText.includes(token));
              return nameMatch && isPOI(item) && !isMetro(item) && !isSettlement(item) && !isStreet(item);
            }) || null;
          } else if (requestedMall === 'Respublika Park') {
            // Для цього ТРЦ Geoapify повертає назву кирилицею,
            // тому звичайний nameMatches з латинським alias не підходить.
            selectedPlace = results.find(function(item) {
              const name = normalize(item.name || '')
                .replace(/^(?:трц|тц)\s+/u, '');
              return (name === 'республіка парк' || name === 'respublika park') &&
                !isMetro(item) && !isSettlement(item) && !isStreet(item);
            }) || null;
          } else {
            selectedPlace = bestMatch(results, placeName, function(item) {
              const type = getItemType(item);
              const name = normalize(item.name || '');
              const label = normalize(item.label || '');
              const matchesName =
                nameMatches(name, placeName) || nameMatches(label, placeName);
              const mallType =
                type.includes('shopping_mall') || type.includes('mall') ||
                type.includes('commercial') || type.includes('retail');
              return matchesName && (mallType || isPOI(item)) &&
                !isMetro(item) && !isSettlement(item) && !isStreet(item);
            });
          }
          if (selectedPlace) resultMessage = '🛍️ Знайдено торговий центр:';
        } else {
          selectedPlace = findPOI(results);
          if (selectedPlace) resultMessage = '🏢 Знайдено об’єкт:';
        }
      }

      // Якщо це вулиця — шукаємо її.

      if (!selectedPlace && !explicitHousingComplex && !areaSearchIntent) {
        setStatus('Шукаємо вулицю...');

        selectedPlace = findStreet(results);

        if (selectedPlace) {
          resultMessage = '🔎 Знайдено вулицю:';
        }
      }

      // Остання перевірка: названий об'єкт,
      // який сервіс повернув без зрозумілої категорії.
      // Не приймаємо за нього вулиці та населені пункти.

      if (!selectedPlace && !explicitHousingComplex && !areaSearchIntent && !explicitStreet) {
        selectedPlace = bestMatch(
          results,
          placeName,
          function(item) {
            return (
              !isMetro(item) &&
              !isSettlement(item) &&
              !isStreet(item)
            );
          }
        );

        if (selectedPlace) {
          resultMessage = '📍 Знайдено місце:';
        }
      }
    }

    // ------------------------------------------------
    // 17. РЕЗУЛЬТАТ
    // ------------------------------------------------

    if (!selectedPlace) {
      const dictionaryLocality = normalize(requestedLocality || "Київ");
      const dictionaryAllowed =
        !explicitCity &&
        (!requestedLocality || ["київ", "kyiv", "kiev", "киев"].includes(dictionaryLocality)) &&
        !explicitMetro &&
        !knownMetro &&
        !explicitHousingComplex &&
        !explicitHealthcare &&
        !requestedHealthcare &&
        !requestedMall &&
        !isMallQuery;

      if (dictionaryAllowed) {
        selectedPlace = await searchKyivDictionaryFallback(dictionaryStreetName, "");
        if (selectedPlace) {
          resultMessage = selectedPlace.message ||
            "📚 Знайдено вулицю в резервній базі:";
        }
      }
    }

    if (!selectedPlace) {
      sendSearchLog('search_not_found', {
        scopedQuery,
        resultCount: results.length,
        candidates: results.slice(0, 8).map(function(item) {
          return {
            name: String(item.name || '').slice(0, 100),
            label: String(item.label || '').slice(0, 160),
            street: String(item.street || '').slice(0, 100),
            city: String(item.city || '').slice(0, 80),
            suburb: String(item.suburb || '').slice(0, 80),
            type: String(item.resultType || item.addressType || '').slice(0, 80),
            categories: String(item.objectClass || '').slice(0, 120),
            lat: item.lat,
            lon: item.lon,
            source: String(item.source || '').slice(0, 40)
          };
        })
      });
      setStatus(
        'Місце не знайдено. Спробуйте коротшу назву або інше написання.'
      );
      return;
    }

    if (!validCoordinates(
      selectedPlace.lat,
      selectedPlace.lon
    )) {
      setStatus(
        'Знайдене місце за межами Києва та області.'
      );
      return;
    }

    sendSearchLog('search_selected', {
      name: String(selectedPlace.name || '').slice(0, 120),
      street: String(selectedPlace.street || '').slice(0, 120),
      label: String(selectedPlace.label || '').slice(0, 250),
      lat: selectedPlace.lat,
      lon: selectedPlace.lon,
      source: selectedPlace.source || '',
      type: selectedPlace.resultType || selectedPlace.addressType || '',
      resultMessage,
      mode,
      action: mode === 'view' ? 'map_set_view' : mode === 'vacancy' ? 'choose_place_and_save' : 'choose_place'
    });
    showSelectedPlace(selectedPlace, resultMessage);
    sendSearchLog('map_action_completed', {
      mode,
      lat: selectedPlace.lat,
      lon: selectedPlace.lon,
      action: mode === 'view' ? 'map_set_view_called' : mode === 'vacancy' ? 'vacancy_place_selected_auto_save_scheduled' : 'choose_place_called'
    });

    resultsBox.style.display = 'none';
    resultsBox.innerHTML = '';

  } catch (error) {
    sendSearchLog('search_error', {
      message: String(error && error.message || error).slice(0, 300)
    });
    console.error('ADDRESS SEARCH ERROR:', error);

    setStatus(
      'Помилка пошуку. Спробуйте ще раз.'
    );

  } finally {
    searchButton.disabled = false;
    mapSearchInProgress = false;
  }
}


// ==================================================
// ЗАПУСК ПОШУКУ
// ==================================================

searchButton.addEventListener('click', searchAddress);

addressInput.addEventListener('keydown', function(event) {
  if (event.key === 'Enter') {
    event.preventDefault();
    searchAddress();
  }
});
}
