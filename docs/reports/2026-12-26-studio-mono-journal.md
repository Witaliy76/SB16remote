# Studio Green · Mono и журнал

Кандидат для проверки владельцем в `feature/studio-mono-journal`. База `feature/journal-filters` на fff4214. [Задание](../ui-lab/2026-12-26-mono-journal-brief.md) · [До](../ui-lab/before/) · [После](../ui-lab/after/)

![Сумматор](../ui-lab/after/sum-ru.png)
![Обзор](../ui-lab/after/mono-dashboard-1424-ru.png)
![Журнал](../ui-lab/after/mono-journal-1424-ru.png)

## Что проверять

Запуск из отдельной копии с зависимостями проекта — `python demo_mono.py`. Без Mono — `python app.py --demo --v1 --volume-on-subscribe`. Для возврата к предыдущему пульту закрой демо и запусти прежнюю копию.

- Переключи Stereo, Mono, Mono L и Mono R. Нажатая кнопка и схема отражают подтверждённое значение. В режиме Mono оба входа идут в круглый сумматор, затем на два выхода. Индикатор R зависит от mono.flipped, а не от выбора Auto.
- История показывает последние 10 секунд показаний пульта с разрывами при отсутствии данных. Bridge может возвращать последнее измерение до истечения срока актуальности. Шкала потерь насыщается при 12 дБ, число показывает фактическое значение. [Гониометр](../ui-lab/follow-ups.md) отложен до подтверждения формата CORE. Запросов SCOPE нет.
- Открой журнал, измени его высоту. Карточки прокручиваются отдельно. История правок и фильтр действий разделены. Отбор строк и транспорт не менялись.

## Демо-проверки

Linux, Python 3.12, Chromium. Доступ к последовательным портам заблокирован. Плата, COM, EXE, Windows и WebView2 не проверялись.

- `tests/studio_mono.py` с Playwright и переменной LAYOUTS для снимков прошёл. Обе модели, все варианты обоих списков, запись и подтверждение, четыре маршрута, остановка и возврат метров, контроль адресации EQ, AGC2, Multiband и Limiter.
- 30 состояний RU/EN при 1424×860, 1058×641 и 806×493. Проверены ширина EQ, отсутствие горизонтального переполнения карточек, границы журнала, положение кнопок и доступное место для строк. При 1424 ширина EQ 702 px с Mono и 938 px без него. На 806×493 редактор Mono прокручивается по вертикали. Дополнительно снят сумматор на обоих языках.
- Сценарии studio_demo, studio_dashboard, studio_agc, studio_mb и studio_meters прошли в Chromium через временный адаптер окна и захвата экрана с реальным демомостом и локалью ru-RU. Для studio_demo при повторе использована задержка 45 мс перед вызовами JS, при мгновенных вызовах проверка перетаскивания была нестабильна. Штатный запуск этих пяти сценариев в WebView2 остаётся за Windows.
- В обеих копиях стандартная загрузка test_model_session в Python 3.12 упирается в аннотацию Harness до определения класса. Для сравнения модуль загружен с отложенным вычислением аннотаций в памяти. По 914 тестов, 24 пропуска, одинаковые 12 сбоев с учётом имён подслучаев. Новых сбоев нет.

## Изменённые файлы

ui/app.js, ui/index.html, ui/studio.css, ui/i18n.js, ui/locales/ru.json, ui/locales/en.json, tests/studio_mono.py, этот отчёт и восемь PNG в docs/ui-lab/after/.

### Совпавшие сбои

```
FAIL: test_real_app_creates_and_updates_block_toggles (test_pult4_fix3.TestBlockUiDom.test_real_app_creates_and_updates_block_toggles)
FAIL: test_real_dom_bypass_clicks (test_pult_d152_fix.TestBypassUiDom.test_real_dom_bypass_clicks)
FAIL: test_real_app_keeps_widget_meters_on_live_nodes (test_pult_d164_meter_display.TestMeterDisplayDom.test_real_app_keeps_widget_meters_on_live_nodes)
FAIL: test_param_unchanged_clears_stale_confirmed_text (test_pult_hw_fix1.TestHwFix1Bridge.test_param_unchanged_clears_stale_confirmed_text)
FAIL: test_d164_meters_still_pass (test_pult_hw_fix2_multiband_gr.TestHwFix2MultibandGrDom.test_d164_meters_still_pass)
FAIL: test_hw_fix3_probe (test_pult_hw_fix3.TestHwFix3Webview.test_hw_fix3_probe)
FAIL: test_fix2_dom_apply_state_path (test_pult_param_fix2.TestParamFix2Dom.test_fix2_dom_apply_state_path)
FAIL: test_legacy_param_dom_scripts (test_pult_param_fix2.TestParamFix2Dom.test_legacy_param_dom_scripts) (script='pult_param_pending_dom.js')
FAIL: test_legacy_param_dom_scripts (test_pult_param_fix2.TestParamFix2Dom.test_legacy_param_dom_scripts) (script='pult_param_bool_dom.js')
FAIL: test_legacy_param_dom_scripts (test_pult_param_fix2.TestParamFix2Dom.test_legacy_param_dom_scripts) (script='pult_param_scale_dom.js')
FAIL: test_fix2_dom_still_green (test_pult_param_fix3.TestFix3RegressionBundle.test_fix2_dom_still_green)
FAIL: test_stale_live_green_on_head (test_pult_param_fix3.TestFix3StaleLiveDom.test_stale_live_green_on_head)
```
