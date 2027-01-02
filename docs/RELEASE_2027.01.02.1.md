# SB16remote 2027.01.02.1 · Studio Green

[Русский](#русский) · [English](#english)

## Русский

Windows 10 или 11 (x64) · русский и английский · нужна **прошивка SB16 0.5.0**

Пресеты теперь можно хранить на компьютере. Прошивку модуля обновлять не нужно, если у тебя уже стоит 0.5.0.

- **Сохранить на компьютер…** записывает пресет модуля в файл JSON.
- **Загрузить с компьютера…** записывает пресет из файла в выбранную ячейку модуля.
- **Загрузить 3 пресета SB16…** заменяет все три ячейки: Радио, Малая колонка, Drunken scream.
- Пять готовых пресетов лежат в папке `SB16-presets` в архиве: Витрина, Мягкий фон, Радио, Малая колонка, Drunken scream.

После записи пульт читает пресет обратно и сверяет его. Звук меняется, только когда ты выберешь пресет в списке.

> **Drunken scream намного громче остальных.** Убавь громкость перед включением. Слабый динамик можно сжечь.

Запись в ячейку стирает прежний пресет. Сначала сохрани нужный в файл. Перед записью останови музыку на 3 секунды или включи Mute.

### Проверки и ограничения

- На модуле SB16 с прошивкой 0.5.0 при 44,1 кГц код пульта записал три пресета. После отключения питания они остались на месте и совпали с файлами.
- Радио и Малая колонка проверены на слух на модуле. Остальные три пресета проверены только расчётом на ПК.
- Реальный источник 48 кГц не проверяли.

[Что было в 2027.01.02](https://github.com/Witaliy76/SB16remote/releases/tag/studio-2027.01.02) · [Описание всех блоков](https://github.com/Witaliy76/SB16remote/blob/main/README.md) · [Прошивка SB16](https://github.com/Witaliy76/SB16/releases/latest)

Распакуй `SB16remote-Windows-x64.zip` и запусти `SB16remote.exe`. Нужен Microsoft Edge WebView2 Runtime. У EXE нет цифровой подписи, поэтому Windows может показать предупреждение SmartScreen.

## English

Windows 10 or 11 (x64) · Russian and English · requires **SB16 firmware 0.5.0**

You can now keep presets on your computer. If the module already runs 0.5.0, no firmware update is needed.

- **Save to computer…** writes a module preset to a JSON file.
- **Load from computer…** writes a preset from a file to the slot you choose.
- **Load 3 SB16 presets…** replaces all three slots with Радио (Radio), Малая колонка (Small speaker) and Drunken scream.
- The `SB16-presets` folder in the archive holds five ready-made presets: Витрина (Showcase), Мягкий фон (Soft background), Радио, Малая колонка and Drunken scream.

After writing, the controller reads the preset back and compares it. The sound changes only when you select the preset in the list.

> **Drunken scream is much louder than the others.** Turn the volume down before applying it. It can burn out a weak speaker.

Writing to a slot erases the preset stored there. Save it to a file first if you need it. Stop playback for 3 seconds or mute before writing.

### Checks and limitations

- On an SB16 module with firmware 0.5.0 at 44.1 kHz, the controller code wrote three presets. They survived a power cycle and matched the files.
- Радио and Малая колонка were checked by ear on the module. The other three presets were only evaluated on a PC.
- A real 48 kHz source has not been tested.

[What was new in 2027.01.02](https://github.com/Witaliy76/SB16remote/releases/tag/studio-2027.01.02) · [All blocks explained](https://github.com/Witaliy76/SB16remote/blob/main/README.en.md) · [SB16 firmware](https://github.com/Witaliy76/SB16/releases/latest)

Extract `SB16remote-Windows-x64.zip` and run `SB16remote.exe`. Microsoft Edge WebView2 Runtime is required. The executable is unsigned, so Windows SmartScreen may display a warning.
