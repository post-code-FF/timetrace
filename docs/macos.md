# TimeTrace для macOS

## Установка

Готовый DMG предназначен для Mac с Apple Silicon и macOS 12 или новее. [Скачать TimeTrace 0.1.9](https://github.com/post-code-FF/timetrace/releases/download/v0.1.9/TimeTrace-0.1.9-macOS-arm64.dmg)

1. Откройте DMG и перетащите TimeTrace в папку «Программы».
2. Запустите TimeTrace из папки «Программы».

Сборка подписана ad hoc, без нотариального заверения Apple. Если Gatekeeper заблокирует первый запуск, после попытки открытия перейдите в «Системные настройки» → «Конфиденциальность и безопасность» и выберите «Всё равно открыть». [Инструкция Apple](https://support.apple.com/ru-ru/102445)

## Работа с приложением

TimeTrace записывает время активного приложения, простой и переходы в сон. В строке меню отображается монохромный значок, цвет которого macOS подбирает под фон. При закрытии окна учёт продолжается. Чтобы завершить работу, выберите «Выход» в меню значка.

В настройках можно включить автозагрузку, выбрать тему и задать порог простоя. Для синхронизации с другими компьютерами откройте «Синхронизация». Центром может быть этот Mac или другое устройство в локальной сети, включая телефон с Android. Если macOS запросит доступ TimeTrace к локальной сети, разрешите его. [Подключение к центру на Android](../README.md#телефон-с-android-как-центр)

## Хранение данных

По умолчанию настройки хранятся в `~/Library/Application Support/TimeTrace/config.toml`, а история — в `~/Library/Application Support/TimeTrace/data.db`.

## Сборка DMG из исходников

Нужны Mac с Apple Silicon и Python 3.11–3.13 для arm64. Выполните команды в корне репозитория.

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt -e .
PYTHON=.venv/bin/python bash packaging/build_macos.sh
```

Установщик появится в `dist/TimeTrace-0.1.9-macOS-arm64.dmg`.
