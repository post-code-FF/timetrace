# Сборка TimeTrace 1.0.0 для macOS и Windows

## Задание для ИИ

Собери на текущем компьютере версию из тега `v1.0.0` репозитория `post-code-FF/timetrace`. На Mac нужен DMG для Apple Silicon, на Windows — установщик EXE для x64. Работай только с текущей ОС. Сохрани версию 1.0.0, оригинальный значок и интерфейс из тега. Проверь готовый пакет и выдай путь к файлу, SHA-256, результаты проверок и сведения о подписи. Публикацией займётся владелец.

Используй отдельный чистый каталог. Если репозиторий уже есть, можно создать отдельное рабочее дерево командой `git worktree add --detach ../timetrace-1.0.0 v1.0.0` после `git fetch origin --tags`. Для новой копии выполни следующие команды.

```sh
git clone --branch v1.0.0 --single-branch https://github.com/post-code-FF/timetrace.git timetrace-1.0.0
cd timetrace-1.0.0
git describe --tags --exact-match
git status --short
```

## Из чего состоит приложение

- `npm --prefix web run build` создаёт интерфейс React в `web/dist`. После этого Cargo встраивает его в оболочку Tauri. Сборка использует `src-tauri/tauri.conf.json` и идентификатор `org.timetrace.app`. Очисти переменную окружения `TAURI_CONFIG`, если она задана.
- Оболочка в режиме release запускает соседний файл `timetrace-core` или `timetrace-core.exe`. Его точка входа — `packaging/desktop/core_entry.py`. Оставь консольный режим PyInstaller для службы. Через stdin и stdout идут сообщения JSON в UTF-8. Окно консоли на Windows скрывает сама оболочка.
- Бандлер Tauri отключён. Старые `packaging/build_macos.sh`, `packaging/build_windows.ps1`, Qt-спецификации и Windows workflow собирают прежнее окно. Их можно использовать как справочник по ресурсам. Запуск `python -m timetrace` также открывает прежнюю версию интерфейса.

### Проверка системных событий до упаковки

В `src/timetrace/backends/macos.py` опрос приложений и простоя использует `QTimer`. В `backends/win32_messages.py` системное окно ожидает обработки сообщений Windows. Проверь работу этих механизмов именно в процессе службы. В теге `run_service` читает очередь Python, а отдельного цикла Qt в нём нет. Открытие окна само по себе не подтверждает запись времени.

Если события не поступают, подготовь минимальную платформенную правку в локальной копии. В `src/timetrace/service.py` перед созданием `Core` в `run_service` инициализируй диспетчер в основном потоке службы.

```python
qt = None
if not headless and sys.platform in ("darwin", "win32"):
    from PySide6.QtCore import QCoreApplication
    qt = QCoreApplication.instance() or QCoreApplication(["timetrace-core"])
```

В начале каждой итерации основного `while True` внутри `with Core(...)` вызывай `qt.processEvents()`, если `qt is not None`. Сохрани обработку очереди, закрытие базы по EOF и протокол. Пересобери службу, проверь переключение приложений, простой и сон. Если понадобились изменения, сохрани `git diff` рядом с результатом и сообщи владельцу о расхождении с тегом до публикации.

## macOS на Apple Silicon

Используй нативные Xcode Command Line Tools, Rust stable для aarch64-apple-darwin, Node.js 22.12+ и Python 3.12 arm64. Команды рассчитаны на Bash в корне чистой копии. Учитывай минимальную версию macOS всех встроенных библиотек.

```bash
set -euo pipefail
unset TAURI_CONFIG
export MACOSX_DEPLOYMENT_TARGET=12.0
python3.12 -m venv .venv
source .venv/bin/activate
python -c 'import platform; assert platform.machine() == "arm64"'
python -m pip install -e ".[dev]" pyinstaller tzdata
npm --prefix web ci
npm --prefix web test -- --run
npm --prefix web run build
cargo test --locked --manifest-path src-tauri/Cargo.toml
cargo build --locked --release --manifest-path src-tauri/Cargo.toml
python -m pytest -q tests/test_macos.py tests/test_migrations.py
mkdir -p build/native dist
python -m PyInstaller --clean --noconfirm --onefile --console --name timetrace-core \
  --specpath build/native --paths src --collect-data timetrace.assets --collect-data tzdata \
  --hidden-import timetrace.backends.macos --hidden-import AppKit --hidden-import Quartz \
  packaging/desktop/core_entry.py
app=build/native/image/TimeTrace.app
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources" build/native/TimeTrace.iconset
install -m755 src-tauri/target/release/timetrace "$app/Contents/MacOS/TimeTrace"
install -m755 dist/timetrace-core "$app/Contents/MacOS/timetrace-core"
for n in 16 32 128 256 512; do
  for scale in 1 2; do
    size=$((n * scale))
    suffix=""
    if [ "$scale" = 2 ]; then suffix="@2x"; fi
    sips -z "$size" "$size" src/timetrace/assets/macos-icon.png \
      --out "build/native/TimeTrace.iconset/icon_${n}x${n}${suffix}.png" >/dev/null
  done
done
iconutil -c icns build/native/TimeTrace.iconset -o "$app/Contents/Resources/TimeTrace.icns"
python - "$app" <<'PY'
import plistlib, sys
from pathlib import Path
info = dict(CFBundleExecutable="TimeTrace", CFBundleName="TimeTrace",
            CFBundleIdentifier="org.timetrace.app", CFBundleIconFile="TimeTrace.icns",
            CFBundlePackageType="APPL", CFBundleVersion="1.0.0",
            CFBundleShortVersionString="1.0.0", LSMinimumSystemVersion="12.0",
            NSHighResolutionCapable=True,
            NSLocalNetworkUsageDescription="TimeTrace синхронизирует историю устройств в локальной сети.")
(Path(sys.argv[1]) / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
PY
plutil -lint "$app/Contents/Info.plist"
file "$app/Contents/MacOS/"*
codesign --force --sign - "$app/Contents/MacOS/timetrace-core"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
"$app/Contents/MacOS/TimeTrace" --check-webview
ln -s /Applications build/native/image/Applications
dmg=dist/TimeTrace-1.0.0-macOS-arm64.dmg
hdiutil create -format UDZO -volname "TimeTrace 1.0.0" -srcfolder build/native/image "$dmg"
hdiutil verify "$dmg"
shasum -a 256 "$dmg" > "$dmg.sha256"
```

Подпись выше локальная (ad hoc). Для распространения с Developer ID используй только настроенные владельцем сертификаты и профиль нотариализации. Подпиши вложенные библиотеки при сборке PyInstaller, затем службу, приложение и образ. После нотариализации и прикрепления билета заново проверь образ и пересчитай хеш. Если учётных данных нет, укажи статус подписи в отчёте. Проверь запуск копии приложения из установленного DMG на отдельном тестовом профиле.

## Windows 10/11 x64

Нужны Visual Studio Build Tools с C++ и Windows SDK, Rust stable x86_64-pc-windows-msvc, WebView2 Runtime, Node.js 22.12+, Python 3.12 x64 и Inno Setup 6. Открой PowerShell 7.3+ в корне чистой копии. Сохрани всю папку службы вместе с `_internal`. Файл `TimeTrace.exe` внутри установщика зависит от соседнего исполняемого файла и библиотек.

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Remove-Item Env:TAURI_CONFIG -ErrorAction SilentlyContinue
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -c "import struct; assert struct.calcsize('P') == 8"
& $python -m pip install -e ".[dev]" pyinstaller tzdata
npm.cmd --prefix web ci
npm.cmd --prefix web test -- --run
npm.cmd --prefix web run build
cargo test --locked --manifest-path src-tauri/Cargo.toml
cargo build --release --locked --manifest-path src-tauri/Cargo.toml
& $python -m pytest -q tests/test_idle_windows.py tests/test_window_windows.py tests/test_migrations.py
New-Item -ItemType Directory -Force build/native | Out-Null
& $python -m PyInstaller --clean --noconfirm --onedir --console --name timetrace-core --paths src --specpath build/native --collect-data timetrace.assets --collect-data tzdata --collect-submodules winrt --hidden-import timetrace.backends.window_windows --hidden-import timetrace.backends.idle_windows --hidden-import timetrace.backends.sleep_windows --hidden-import timetrace.backends.playback_windows --hidden-import timetrace.windows_apps packaging/desktop/core_entry.py
Copy-Item src-tauri/target/release/timetrace.exe dist/timetrace-core/TimeTrace.exe
$probe = Start-Process .\dist\timetrace-core\TimeTrace.exe -ArgumentList '--check-webview' -Wait -PassThru
if ($probe.ExitCode -ne 0) { throw 'WebView2 probe failed' }
@'
[Setup]
AppId=org.timetrace.app
AppName=TimeTrace
AppVersion=1.0.0
DefaultDirName={localappdata}\Programs\TimeTrace
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\..\src-tauri\icons\icon.ico
UninstallDisplayIcon={app}\TimeTrace.exe
OutputDir=..\..\dist
OutputBaseFilename=TimeTrace-1.0.0-Windows-x64-Setup
Compression=lzma2
SolidCompression=yes
[Files]
Source: "..\..\dist\timetrace-core\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
[Icons]
Name: "{userprograms}\TimeTrace"; Filename: "{app}\TimeTrace.exe"
'@ | Set-Content -Encoding utf8BOM build/native/TimeTrace.iss
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" build/native/TimeTrace.iss
$file = Get-Item dist/TimeTrace-1.0.0-Windows-x64-Setup.exe
$hash = (Get-FileHash $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
"$hash  $($file.Name)" | Set-Content -Encoding ascii "$($file.FullName).sha256"
```

При другом пути к Inno Setup найди `ISCC.exe` через `Get-Command`. Используй Inno Setup 6.3 или новее для `x64compatible`. Укажи зависимость от WebView2 в отчёте. Если настроена подпись, подпиши оба бинарника до создания установщика и сам установщик перед подсчётом хеша.

## Проверка перед передачей владельцу

1. Установи полученный пакет в отдельном тестовом профиле. Убедись, что без среды разработки доступны таймлайн, статистика, игры, синхронизация и настройки. Проверь иконку и размер флажка автозапуска.
2. Дважды переключись между двумя приложениями. Проверь, что появляются новые интервалы для обоих, меняется активное приложение, фиксируются простой и пробуждение. Закрой окно, открой снова через трей и убедись, что запись продолжалась. Проверь запуск с `--minimized` и единственный экземпляр оболочки.
3. Проверь итог за день в локальном часовом поясе. Проверь перенос истории на копии старой базы и завершение службы при выходе. Не включай в архив базу, настройки, токены или сертификаты.
4. Передай владельцу установщик, контрольную сумму и краткий отчёт. Для добавления к [существующему релизу](https://github.com/post-code-FF/timetrace/releases/tag/v1.0.0) владелец может выполнить соответствующую команду после проверки. Они сохраняют Linux-пакеты и их `SHA256SUMS`.

```bash
gh release upload v1.0.0 dist/TimeTrace-1.0.0-macOS-arm64.dmg dist/TimeTrace-1.0.0-macOS-arm64.dmg.sha256 --repo post-code-FF/timetrace
```

```powershell
gh release upload v1.0.0 dist/TimeTrace-1.0.0-Windows-x64-Setup.exe dist/TimeTrace-1.0.0-Windows-x64-Setup.exe.sha256 --repo post-code-FF/timetrace
```
