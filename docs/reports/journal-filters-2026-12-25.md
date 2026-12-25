# Отчёт: журнал пульта — категории и фильтр консоли

Дата: 2026-12-25. Ветка: `feature/journal-filters`. Worktree: `C:\work\SB16-journal`. База: `e006e201` (`C:\work\SB16-mono`, `feature/d165-mono`).

## Коммит

`cc18556` — Journal log categories, console filter, and UI filters for demo pult.

## Изменённые файлы

| Файл | Суть |
|------|------|
| `console_filter.py` | Классификация UART (`kind`), разбор `fps=`, накопление производных событий, строка «Сейчас». |
| `bridge.py` | Поле `cat`, отдельный буфер консоли (2000), общий `seq`, записи действий/связи/звука/модуля, разбор UART, отложенные действия (700 мс), сброс счётчиков звука при BOOTED. |
| `ui_settings.py` | `log_cats`, `log_console_mode` (совместимость со старыми JSON). |
| `ui/index.html`, `ui/app.js`, `ui/studio.css` | Переключатели категорий, «Важное/Всё», «скрыто: N», строка «Сейчас», цвета WARN/ERROR, свёрнутый preview без status/periodic. |
| `ui/locales/ru.json`, `en.json` | Подписи новых элементов. |
| `demo_module.py` | Демо-консоль: все виды строк из задания. |
| `tests/test_journal_filters.py` | Новые тесты по пакету. |
| `tests/test_logs_settings.py` | Текст FORMAT → «Частота…», фильтры с категориями. |
| `tests/test_volume_bridge.py` | Ожидание «Модуль перезагрузился» вместо `BOOTED`. |
| `tests/test_console_ui.py` | Фильтр по категории «Консоль» вместо `#logSource`. |
| `tests/journal_shots.py` | Снимки демо (~700 px). |
| `docs/reports/tests-before.txt`, `tests-after.txt` | Полный прогон unittest. |

## Тесты

**До правок** (`tests-before.txt`): 891 тест, **12 падений** (ожидаемые старые DOM/скриншотные):

1. `test_pult4_fix3.TestBlockUiDom.test_real_app_creates_and_updates_block_toggles`
2. `test_pult_d152_fix.TestBypassUiDom.test_real_dom_bypass_clicks`
3. `test_pult_d164_meter_display.TestMeterDisplayDom.test_real_app_keeps_widget_meters_on_live_nodes`
4. `test_pult_hw_fix1.TestHwFix1Bridge.test_param_unchanged_clears_stale_confirmed_text`
5. `test_pult_hw_fix2_multiband_gr.TestHwFix2MultibandGrDom.test_d164_meters_still_pass`
6. `test_pult_param_fix2.TestParamFix2Dom.test_fix2_dom_apply_state_path`
7. `test_pult_param_fix2.TestParamFix2Dom.test_legacy_param_dom_scripts` (×3 подтеста)
8. `test_pult_param_fix3.TestFix3RegressionBundle.test_fix2_dom_still_green`
9. `test_pult_param_fix3.TestFix3StaleLiveDom.test_stale_live_green_on_head`
10. `test_shot_consistency.TestMinimumSizeShotMatchesMeasurements.test_minimum_size_geometry_and_shot_agree`

**После правок** (`tests-after.txt`): 902 теста, **12 падений** — тот же список. Новых падений нет.

Дополнительно: `tests/test_journal_filters.py` — 11 тестов, OK.

## Демо и скриншоты

Проверка только в демо (`python tests/journal_shots.py …`), COM не открывался.

| Снимок |
|--------|
| `C:\work\SB16-journal\docs\reports\screenshots\journal-open-700px.png` |
| `C:\work\SB16-journal\docs\reports\screenshots\journal-collapsed-700px.png` |

Копии для Project store:

- `C:\Users\plaks\AppData\Local\Cursor\AgentStores\cursor_agent_stores\bc-48ec48ed-9930-48de-9285-8e3a21aa36ea\files\media\journal-filters-2026-12-25\journal-open-700px.png`
- `…\journal-collapsed-700px.png`

## Что не проверялось

- Живой модуль, COM/UART, прошивка, звук в эфире.
- Push, PR, merge (по ограничению пакета).
- Полный ручной прогон всех подписей «Эквалайзер: включён» для каждого тона — реализованы общий шаблон подтверждения параметра и спецслучаи (моно, обход DSP, громкость/баланс/mute).

## Отступления от пакета

1. **CSS журнала** — стили списка логов остаются в `ui/styles.css`; новые правила (категории, WARN/ERROR) добавлены в `ui/studio.css` (подключается после `styles.css`), как в п.4 пакета.
2. **Сообщения DFE/модели** на английском в части старых строк — пакет требовал русский только для *новых* записей журнала; технические строки загрузки модели не переводились.
3. **`tests/journal_shots.py`** — вспомогательный скрипт снимков, не входил в явный список файлов, но нужен для п.6.

## Push

Не выполнялся (локальный коммит `cc18556` на `feature/journal-filters`).

## Проверка S04 (Perplexity), 2026-12-25

Просмотрен код коммитов `cc18556` и `2f66211`. Тесты Cursor были зелёными, но часть задания не выполнялась. Исправлено:

- **Моно:** журнал знал 2 режима из 4 и подставлял выдуманное старое значение. Теперь имена берутся из модели модуля, запись вида «было → стало, подтверждено».
- **Параметры:** в записи есть название блока, старое и новое значение, единица.
- **Не записывались:** включение и выключение блоков, отказы блоков и обхода, закрытие порта, снятие Mute, баланс в центр. Одинаковые отказы подряд сворачиваются (2 с).
- **Частота:** 44,1 кГц показывалась как 44.
- **Консоль:** строки E/W со словами загрузки скрывались как обычная загрузка. Brownout, assert и переполнение стека теперь считаются проблемами. Оборванная строка состояния могла вызвать исключение в `get_state`.
- **Счётчики:** терялись последний прирост защиты и перегрузок и часть `glitch`/`rxovf`; после отключения отсчёт начинается заново.
- **Массовые внешние изменения:** не больше одной строки в секунду.
- **«Очистить»:** сбрасывает строку предпросмотра и счётчик скрытых, состояние консоли сохраняет.
- **Вид:** строка «Сейчас» растягивалась и отнимала место у журнала.
- **Демо:** строка состояния повторяется, как на настоящем модуле, поэтому «Сейчас» не устаревает.

Добавлено 10 тестов в `tests/test_journal_filters.py` (всего 21).

Полный прогон на окончательном коде: 912 тестов, 13 падений (`tests-review.txt`). 12 падений те же, что до работы Cursor. Тринадцатое, `test_generation_red_on_b99a479_e2e`, вызвано кодировкой: скрипт теста печатает тире в кодировке Windows, а тест читает вывод как UTF-8. На `2f66211` без правок S04 его скрипт завершается с той же ошибкой, а с `PYTHONUTF8=1` тест проходит. Новых падений из-за правок S04 не найдено.

На живом модуле журнал не проверялся. Посмотреть там: в демо строка «Срабатывания защиты: +N» появляется каждые 2–3 с и вытесняет остальное из свёрнутого вида.
