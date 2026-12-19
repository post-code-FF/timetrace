$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$python = (Get-Command python).Source
$version = & $python -c "from timetrace import __version__; print(__version__)"
New-Item -ItemType Directory -Force build/native | Out-Null
& $python -m PyInstaller --clean --noconfirm --onedir --console --name timetrace-core --paths src --specpath build/native --collect-data timetrace.assets --collect-data tzdata --collect-submodules winrt --hidden-import timetrace.backends.window_windows --hidden-import timetrace.backends.idle_windows --hidden-import timetrace.backends.sleep_windows --hidden-import timetrace.backends.playback_windows --hidden-import timetrace.windows_apps packaging/desktop/core_entry.py
Copy-Item src-tauri/target/release/timetrace.exe dist/timetrace-core/TimeTrace.exe
$probe = Start-Process .\dist\timetrace-core\TimeTrace.exe -ArgumentList '--check-webview' -Wait -PassThru
if ($probe.ExitCode -ne 0) { throw 'WebView2 probe failed' }
@"
[Setup]
AppId=org.timetrace.app
AppName=TimeTrace
AppVersion=$version
DefaultDirName={localappdata}\Programs\TimeTrace
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\..\src-tauri\icons\icon.ico
UninstallDisplayIcon={app}\TimeTrace.exe
OutputDir=..\..\dist
OutputBaseFilename=TimeTrace-$version-Windows-x64-Setup
Compression=lzma2
SolidCompression=yes
[Files]
Source: "..\..\dist\timetrace-core\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
[Icons]
Name: "{userprograms}\TimeTrace"; Filename: "{app}\TimeTrace.exe"
"@ | Set-Content -Encoding utf8BOM build/native/TimeTrace.iss
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" build/native/TimeTrace.iss
$file = Get-Item "dist/TimeTrace-$version-Windows-x64-Setup.exe"
$hash = (Get-FileHash $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
"$hash  $($file.Name)" | Set-Content -Encoding ascii "$($file.FullName).sha256"
