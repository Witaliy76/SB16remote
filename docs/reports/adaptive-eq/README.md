# Адаптивный EQ · демо SB16remote

Ветка `feature/adaptive-eq-demo` от `feature/studio-mono-journal` 316397912fc13f763884dc7f51acb0fc8797d89b. Это демонстрация интерфейса с синтетическими показаниями, без звука и аппаратной приёмки. ID и значения предварительные.

## Запуск

В окружении пульта с установленными зависимостями и WebView2:

```
python app.py --demo --v1 --volume-on-subscribe --demo-adaptive-eq
python app.py --demo --v1 --volume-on-subscribe --demo-adaptive-eq --demo-no-mono
```

Убери `--demo-adaptive-eq` для штатной модели. С Mono это 6 блоков, 136 параметров, layout_fp 0x4AA5483D. Новый блок добавляет 11 настроек и 10 показаний. Включение блока идёт отдельно. Изменения не затрагивают прошивку, COM, транспорт, сериализацию и обработчики записи.

## Проверка глазами

[Обзор](11-dashboard-1424-ru.png) · [Параметры](11-editor-1424-ru.png) · [Нижняя часть настроек на узком экране](11-editor-806-en-controls.png)

Столбики показывают текущую правку без окраски. Под ними частоты и числа. Бирюзовая линия соединяет медианы значений за последние пять минут в пределах жизни карточки. Пульт берёт до пяти проб в секунду, пропускает нечисловые значения, сохраняет историю при смене сцены. Серые сегменты идут от верхнего края при held ≤ −0,5 дБ. В сцене глухой станции при заводских настройках возможны +2 дБ усиления и −1 дБ защиты. При отсутствии данных отображается прочерк.

Цикл из четырёх сцен по 12 секунд и паузы 4 секунды. В паузе и при нажатии «Тишина» защита сразу показывает 0, а коррекция сохраняется 3 секунды, затем возвращается к нулю со скоростью 1 дБ/с. При выключении блока, обходе или потере связи показания недоступны. Время приближения к новому балансу примерно 10 или 2 секунды. Порог защиты влияет на верхнюю полосу во второй сцене. Это условная зависимость для проверки индикации. Модель не рассчитывает звук. На узком экране сетка и окно настроек прокручиваются независимо. Для ручного ввода нажми число между кнопками, Enter применяет, Esc отменяет. Двойной щелчок по подписи возвращает значение из модели.

## Проверки

```
python -m unittest discover -s tests -p test_adaptive_eq.py
python -m unittest discover -s tests
python tests/studio_adaptive_eq.py
python tests/studio_mono.py
```

Браузерные проверки требуют Playwright с Chromium. CHROMIUM задаёт путь к исполняемому файлу, LAYOUTS задаёт папку для снимков нового сценария.

- Linux, Chromium 131, настоящий PultBridge с имитацией v1. Проверены 24 варианта обзора и 12 вариантов редактора, RU/EN, 1424×860, 1058×641, 806×493. Проверены ширина EQ, переполнение карточек, граница журнала и доступ к нижнему ряду. Это не попиксельная проверка каждого элемента.
- С Mono и без него получено подтверждение для всех 11 параметров, выключения и включения блока. Проверены ввод числа, возврат к заводскому значению, тишина, восстановление показаний и отключение демомодуля.
- Модульные тесты покрывают составы, направления и пределы коррекции, защиту, скорость, нулевую силу, независимость от окраски, удержание и спад в паузе, NaN при обходе и отключении.
- studio_mono прошёл на базе и в ветке. На обеих версиях studio_about, studio_agc, studio_dashboard, studio_demo, studio_mb и studio_meters требуют Windows для захвата. studio_i18n не запускается без графической сессии, studio_late_reply.js падает при инициализации languages. Перед выпуском повторить на Windows с WebView2. Плату и порты не использовали.
- Открытые вопросы к разработчику блока — подтвердить финальные ID, единицы, шаги, знак held и заводские значения до переноса в устройство. Вместимость реестра прошивки проверяется отдельно.

## Файлы

- app.py, bridge.py — ключ запуска, передача опции и показаний в UI.
- demo_chain.py, demo_module.py, demo_signal.py — модель, состав, сигнал.
- labels.py, meters.py, ui_model.py — порядок слотов, описание показаний и заводское значение.
- ui/app.js, ui/studio.css, ui/locales/ru.json, ui/locales/en.json — карточка, редактор, график и подсказки.
- tests/studio_adaptive_eq.py, tests/test_adaptive_eq.py — проверки. В этой папке отчёт и три снимка.

## Сравнение полного прогона до уточнения тишины (e3f6a4e)

База 846 тестов, ветка 849. На каждой стороне 15 падений, 1 ошибка импорта test_model_session (Harness), 11 пропусков. По именам и подслучаям новых сбоев нет.

```text
ERROR: test_model_session (unittest.loader._FailedTest.test_model_session)
FAIL: test_d164_meters_still_pass (test_pult_hw_fix2_multiband_gr.TestHwFix2MultibandGrDom.test_d164_meters_still_pass)
FAIL: test_fix2_dom_apply_state_path (test_pult_param_fix2.TestParamFix2Dom.test_fix2_dom_apply_state_path)
FAIL: test_fix2_dom_still_green (test_pult_param_fix3.TestFix3RegressionBundle.test_fix2_dom_still_green)
FAIL: test_generation_red_on_b99a479_e2e (test_pult_param_fix3.TestFix3GenerationRed.test_generation_red_on_b99a479_e2e)
FAIL: test_hw_fix3_probe (test_pult_hw_fix3.TestHwFix3Webview.test_hw_fix3_probe)
FAIL: test_legacy_param_dom_scripts (test_pult_param_fix2.TestParamFix2Dom.test_legacy_param_dom_scripts) (script='pult_param_bool_dom.js')
FAIL: test_legacy_param_dom_scripts (test_pult_param_fix2.TestParamFix2Dom.test_legacy_param_dom_scripts) (script='pult_param_pending_dom.js')
FAIL: test_legacy_param_dom_scripts (test_pult_param_fix2.TestParamFix2Dom.test_legacy_param_dom_scripts) (script='pult_param_scale_dom.js')
FAIL: test_param_unchanged_clears_stale_confirmed_text (test_pult_hw_fix1.TestHwFix1Bridge.test_param_unchanged_clears_stale_confirmed_text)
FAIL: test_real_app_creates_and_updates_block_toggles (test_pult4_fix3.TestBlockUiDom.test_real_app_creates_and_updates_block_toggles)
FAIL: test_real_app_keeps_widget_meters_on_live_nodes (test_pult_d164_meter_display.TestMeterDisplayDom.test_real_app_keeps_widget_meters_on_live_nodes)
FAIL: test_real_dom_bypass_clicks (test_pult_d152_fix.TestBypassUiDom.test_real_dom_bypass_clicks)
FAIL: test_red_probe_fails_on_d921_base (test_pult_param_fix2.TestParamFix2Dom.test_red_probe_fails_on_d921_base)
FAIL: test_stale_live_green_on_head (test_pult_param_fix3.TestFix3StaleLiveDom.test_stale_live_green_on_head)
FAIL: test_stale_live_red_on_b99a479 (test_pult_param_fix3.TestFix3StaleLiveDom.test_stale_live_red_on_b99a479)
```

## Уточнение тишины после e3f6a4e

Проверено в Linux без оборудования. Пройдены 5 тестов test_adaptive_eq, 41 тест test_demo* и studio_adaptive_eq в Chromium. Проверены обе подсказки, кнопка «Тишина», автоматическая пауза, переход между ними, спад положительной и отрицательной коррекции и отключение связи. Полный набор заново не запускался. Windows и WebView2 отложены до отдельной команды.

[Параметры 1424×860](11-editor-1424-ru.png) · [806×493](11-editor-806-ru.png) · [806×493 после прокрутки](11-editor-806-ru-controls.png)

## Цели под графиком

Все пять регуляторов находятся в одном ряду непосредственно под своими полосами. В Chromium проверяются видимость без начальной прокрутки, совпадение центров с показометрами и расположение кнопок ± на одной линии с числом. В маленьком окне для остальных настроек прокрути содержимое вниз. Демо-сигнал и запись параметров не менялись.
