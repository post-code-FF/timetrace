"""Non-exclusive Linux joystick input. Only an activity flag leaves the backend."""
import os
import struct
import time
from pathlib import Path

_EVENT = struct.Struct("@llHHi")


class PadState:
    def __init__(self, axes):
        self.axes = axes

    def feed(self, kind, code, value):
        if kind == 1:  # EV_KEY, gamepad / joystick and D-pad buttons only
            return value in (0, 1) and (0x120 <= code < 0x140 or 0x220 <= code <= 0x223)
        if kind == 3 and code in self.axes:
            low, high, last = self.axes[code]
            if abs(value - last) >= max(1, (high - low) // 12):
                self.axes[code] = low, high, value
                return True
        return False


def _state(fd):
    from fcntl import ioctl
    axes = {}
    for code in (*range(11), *range(16, 24)):
        try:
            # EVIOCGABS on Linux. Start from the current position, including resting triggers.
            raw = ioctl(fd, 0x80184540 + code, bytes(24))
            value, low, high, *_ = struct.unpack("6i", raw)
            if high > low:
                axes[code] = low, high, value
        except OSError:
            continue
    return PadState(axes)


class LinuxGamepads:
    def __init__(self):
        self.devices = {}
        self.scan_at = 0

    def _scan(self):
        for path in Path("/dev/input").glob("event[0-9]*"):
            if path in self.devices:
                continue
            try:
                dev = path.stat().st_rdev
                info = Path(f"/run/udev/data/c{os.major(dev)}:{os.minor(dev)}")
                if "E:ID_INPUT_JOYSTICK=1" not in info.read_text(errors="replace").splitlines():
                    continue
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                if os.fstat(fd).st_rdev != dev:
                    os.close(fd)
                    continue
                self.devices[path] = fd, _state(fd)
            except OSError:
                continue

    def poll(self):
        if time.monotonic() >= self.scan_at:
            self.scan_at = time.monotonic() + 3
            self._scan()
        active = False
        for path, (fd, state) in list(self.devices.items()):
            try:
                for _ in range(8):
                    raw = os.read(fd, 256 * _EVENT.size)
                    if not raw:
                        raise OSError("Disconnected")
                    for _, _, kind, code, value in _EVENT.iter_unpack(raw):
                        active |= state.feed(kind, code, value)
            except BlockingIOError:
                pass
            except OSError:
                os.close(fd)
                del self.devices[path]
        return active

    def close(self):
        for fd, _ in self.devices.values():
            os.close(fd)
        self.devices.clear()
