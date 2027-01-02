# SB16remote 2027.01.02 · Studio Green

[Русский](#русский) · [English](#english)

## Русский

2 января 2027 · Windows 10 или 11 (x64) · русский и английский

Для новых функций, включая спектр и панель I²S, нужна **прошивка SB16 0.5.0**.

> **Важно. При обновлении с любой версии ниже 0.5.0 настройки и пресеты на модуле стираются.** Перед прошивкой запиши нужные значения или сделай снимки экранов.

[Прошивка SB16](https://github.com/Witaliy76/SB16/releases/latest) · [Установить через браузер](https://witaliy76.github.io/SB16/)

Пульт больше не входит в архивы прошивки. [Скачай SB16remote для Windows x64 отдельно](https://github.com/Witaliy76/SB16remote/releases/latest/download/SB16remote-Windows-x64.zip).

- **Пресеты в модуле.** Выбирай, сохраняй, переименовывай и удаляй настройки в верхней строке. Оранжевая точка означает, что есть изменения. Перед отключением питания дождись сообщения «Сохранено».
- **Стерео+** регулирует ширину стереопанорамы. **Bass Punch** подчёркивает басовые удары.
- **Adaptive EQ** плавно корректирует баланс пяти диапазонов при смене станции. Настрой силу коррекции и желаемый тембр.
- **Пики / Лимитер.** Пред-лимитер отдельно смягчает пики низких и высоких частот. Клиппер в режиме «Плотность» срезает короткие пики. Финальный лимитер работает во всех трёх режимах.
- **Спектр** показывает распределение сигнала по частотам за кривой EQ. **I²S** открывает диагностику тактов, проверку проводов и управление исправлением щелчков.

### Проверки и ограничения

- Владелец проверил пульт из PR #24 с модулем SB16 на прошивке 0.5.0 при **44,1 кГц**. Реальный источник **48 кГц** не проверяли.
- Польза исправления щелчков на слух пока не подтверждена. После перезапуска модуля исправление выключено.
- В этой сборке обновили номер в окне «О программе». Исправлены завершение работы WebView2, нагрузка в демо и подсказки на двух языках по сравнению с предыдущим публичным выпуском.

Распакуй `SB16remote-Windows-x64.zip` и запусти `SB16remote.exe`. Нужен Microsoft Edge WebView2 Runtime. У EXE нет цифровой подписи, поэтому Windows может показать предупреждение SmartScreen.

## English

2 January 2027 · Windows 10 or 11 (x64) · Russian and English

The new features, including the spectrum and I²S panel, require **SB16 firmware 0.5.0**.

> **Important. Updating from any version earlier than 0.5.0 erases the settings and presets on the module.** Write down your settings or take screenshots before flashing.

[SB16 firmware](https://github.com/Witaliy76/SB16/releases/latest) · [Install in your browser](https://witaliy76.github.io/SB16/)

Firmware archives no longer include the controller. [Download SB16remote for Windows x64 separately](https://github.com/Witaliy76/SB16remote/releases/latest/download/SB16remote-Windows-x64.zip).

- **Device presets.** Select, save, rename or delete presets in the header. An orange dot marks unsaved changes. Wait for “Saved” before disconnecting power.
- **Stereo+** adjusts the width of the stereo image. **Bass Punch** adds impact to bass hits.
- **Adaptive EQ** gradually balances five frequency bands when stations change. Set the correction strength and preferred tone.
- **Peaks / Limiter.** The pre-limiter controls low and high peaks separately. Density mode uses a clipper to trim short peaks. The final limiter stays active in all three modes.
- **Spectrum** shows signal levels by frequency behind the EQ curve. Open **I²S** to check clocks and wiring or switch click repair on or off.

### Checks and limitations

- The owner tested the controller from PR #24 with SB16 firmware 0.5.0 at **44.1 kHz**. A real **48 kHz** source has not been tested.
- The audible benefit of click repair has not been confirmed. Click repair is off after the module restarts.
- This build updates the version in About. Changes since the previous public release include a WebView2 shutdown fix, lower demo CPU usage and revised help in both languages.

Extract `SB16remote-Windows-x64.zip` and run `SB16remote.exe`. Microsoft Edge WebView2 Runtime is required. The executable is unsigned, so Windows SmartScreen may display a warning.
