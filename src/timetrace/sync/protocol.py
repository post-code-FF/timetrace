"""TimeTrace LAN protocol v1. All frames except discovery travel inside TLS."""
import json
import re
import socket
import struct
import time
from hashlib import sha256

from timetrace.sync.storage import TABLES, valid_id, valid_number

PORT = 47421
DISCOVER = b"TIMETRACE-DISCOVER-1"
ANNOUNCE = "TIMETRACE-HUB-1"
VERSION = 1
MAX_FRAME = 1024 * 1024
MAX_DEVICES = 128
TIMEOUT = 6


def fingerprint_digits(fingerprint: str) -> str:
    return f"{int(fingerprint, 16) % (10 ** 18):018d}"


def fingerprint(cert: bytes) -> str:
    return sha256(cert).hexdigest()


def normalize_code(value: str) -> str:
    code = re.sub(r"[ -]", "", value)
    if not re.fullmatch(r"[0-9]{24}", code):
        raise ValueError("Введите 24 цифры из кода подключения.")
    return code


def validate_cursors(cursors, *, by_device=False):
    if not isinstance(cursors, dict):
        raise ValueError("Invalid cursors")
    if by_device:
        if len(cursors) > MAX_DEVICES or not all(map(valid_id, cursors)):
            raise ValueError("Invalid cursor owners")
        for value in cursors.values():
            validate_cursors(value)
    elif any(key not in TABLES or not valid_number(value) for key, value in cursors.items()):
        raise ValueError("Invalid stream cursor")
    return cursors


class Frames:
    def __init__(self, sock: socket.socket):
        self.socket = sock

    def send(self, message: dict) -> None:
        raw = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode()
        if len(raw) > MAX_FRAME:
            raise ValueError("Frame too large")
        self.socket.settimeout(TIMEOUT)
        self.socket.sendall(struct.pack("!I", len(raw)) + raw)

    def receive(self) -> dict:
        deadline = time.monotonic() + TIMEOUT
        length = struct.unpack("!I", self._read(4, deadline))[0]
        if not 0 < length <= MAX_FRAME:
            raise ValueError("Invalid frame length")
        data = json.loads(self._read(length, deadline))
        if not isinstance(data, dict):
            raise ValueError("Expected object")
        return data

    def _read(self, size: int, deadline: float) -> bytes:
        result = bytearray()
        while len(result) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Frame timed out")
            self.socket.settimeout(remaining)
            block = self.socket.recv(size - len(result))
            if not block:
                raise EOFError("Connection closed")
            result.extend(block)
        return bytes(result)
