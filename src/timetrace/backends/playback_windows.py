"""Read the Windows media session belonging to the fullscreen foreground app."""
import ctypes
from ctypes import wintypes
from pathlib import PureWindowsPath
from uuid import UUID

# Chromium uses the SMTC Music category for browser video as well as audio.
_BROWSER_IDS = {
    "chrome": ("chrome", "google chrome"),
    "msedge": ("msedge", "microsoft.microsoftedge.stable"),
    "firefox": ("firefox", "mozilla.firefox"),
    "brave": ("brave", "bravesoftware.brave"),
    "vivaldi": ("vivaldi",),
    "opera": ("opera", "opera stable"),
    "browser": ("yandex.browser", "yandexbrowser"),
}


def _matches_app(source: str, executable: str, app_id: str | None) -> bool:
    private_suffix = ";privatebrowsingaumid"
    if source == executable or (app_id and source.removesuffix(private_suffix) == app_id.removesuffix(private_suffix)):
        return True
    if PureWindowsPath(source).is_absolute():
        return False
    name = PureWindowsPath(executable).stem
    if source in (name, f"{name}.exe"):
        return True
    return any(source == alias or source.startswith((alias + ".", alias + "-"))
               for alias in _BROWSER_IDS.get(name, ()))


class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", wintypes.DWORD)]


class _PropVariant(ctypes.Structure):
    _fields_ = [("type", wintypes.USHORT), ("reserved", wintypes.USHORT * 3),
                ("value", ctypes.c_void_p * 2)]


def _window_app_id(hwnd) -> str:
    # Unpackaged desktop apps such as Firefox can assign an ID to the HWND
    # independently of the process/package identity.
    get_store = ctypes.windll.shell32.SHGetPropertyStoreForWindow
    get_store.argtypes = [wintypes.HWND, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
    iid = _GUID.from_buffer_copy(UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99").bytes_le)
    store = ctypes.c_void_p()
    if get_store(hwnd, ctypes.byref(iid), ctypes.byref(store)) < 0 or not store:
        return ""

    vtable = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    release = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtable[2])
    get_value = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_PropertyKey), ctypes.POINTER(_PropVariant),
    )(vtable[5])
    key = _PropertyKey(_GUID.from_buffer_copy(UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le), 5)
    prop = _PropVariant()
    try:
        if get_value(store, ctypes.byref(key), ctypes.byref(prop)) >= 0:
            if prop.type == 31 and prop.value[0]:  # VT_LPWSTR
                return ctypes.wstring_at(prop.value[0]).casefold()
        return ""
    finally:
        ctypes.windll.ole32.PropVariantClear(ctypes.byref(prop))
        release(store)


def _firefox_install_app_id(executable: str) -> str:
    import winreg

    program_dir = str(PureWindowsPath(executable).parent)
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(root, r"Software\Mozilla\Firefox\TaskBarIDs", 0,
                                    winreg.KEY_QUERY_VALUE | view) as key:
                    value, _ = winreg.QueryValueEx(key, program_dir)
                    if isinstance(value, str) and value:
                        return value.casefold()
            except OSError:
                continue
    return ""


def _foreground_app_id(executable: str) -> str | None:
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.GetApplicationUserModelId.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR,
    ]
    pid = wintypes.DWORD()
    hwnd = user32.GetForegroundWindow()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        path = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(path))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            return None
        if path.value.casefold() != executable:
            return None
        window_id = _window_app_id(hwnd)
        if window_id:
            return window_id
        app_id = ctypes.create_unicode_buffer(512)
        length = wintypes.UINT(len(app_id))
        if kernel32.GetApplicationUserModelId(handle, ctypes.byref(length), app_id) == 0:
            return app_id.value.casefold()
        if PureWindowsPath(executable).stem == "firefox":
            return _firefox_install_app_id(executable)
        return ""  # Verified an unpackaged foreground executable.
    finally:
        kernel32.CloseHandle(handle)


class WindowsFullscreenPlayback:
    def __init__(self):
        self._request = self._manager = None
        try:
            self._start_request()
        except (ImportError, OSError, RuntimeError):
            pass

    def _start_request(self):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager
        self._request = GlobalSystemMediaTransportControlsSessionManager.request_async()

    def __call__(self, resource_class: str, fullscreen: bool) -> bool:
        if not fullscreen:
            return False
        try:
            from winrt.windows.foundation import AsyncStatus
            from winrt.windows.media import MediaPlaybackType
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus

            if self._manager is None:
                if self._request is None:
                    self._start_request()
                if self._request.status == AsyncStatus.STARTED:
                    return False
                self._manager = self._request.get_results()
                self._request = None
            executable = resource_class.casefold()
            app_id = _foreground_app_id(executable)
            if app_id is None:
                return False
            browser = PureWindowsPath(executable).stem in _BROWSER_IDS
            for session in self._manager.get_sessions():
                if not _matches_app(session.source_app_user_model_id.casefold(), executable, app_id):
                    continue
                info = session.get_playback_info()
                if info.playback_status == GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING:
                    if info.playback_type == MediaPlaybackType.VIDEO or (
                        browser and info.playback_type in (None, MediaPlaybackType.MUSIC)
                    ):
                        return True
        except (ImportError, OSError, RuntimeError):
            # The API is absent on older Windows 10 builds and the session may
            # also disappear while it is being read.
            self._request = self._manager = None
        return False
