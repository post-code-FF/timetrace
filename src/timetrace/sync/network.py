"""Desktop client and optional desktop hub for the same protocol as the APK."""
import ipaddress
import json
import logging
import re
import secrets
import select
import socket
import sqlite3
import ssl
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory

from timetrace.sync import extensions
from timetrace.sync.protocol import (
    ANNOUNCE, DISCOVER, MAX_DEVICES, PORT, TIMEOUT, VERSION, Frames, fingerprint,
    fingerprint_digits, normalize_code, validate_cursors,
)
from timetrace.sync.storage import BATCH_SIZE, BATCHES_PER_STREAM, SyncStore, validate_device

LOG = logging.getLogger(__name__)
NETWORK_ERRORS = (OSError, EOFError, ValueError, RecursionError, sqlite3.Error)
END = {"type": "end"}
SYNC_SECONDS = 12
CATCHUP_ROUNDS = 8


class IdentityMismatch(ValueError):
    pass


class PairRequired(ValueError):
    pass


class UploadInterrupted(Exception):
    pass


def shutdown(sock) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


def token_hash(token) -> str | None:
    if isinstance(token, str) and re.fullmatch(r"[0-9a-f]{64}", token):
        return sha256(token.encode("ascii")).hexdigest()
    return None


def local_ipv4_addresses() -> list[str]:
    from PySide6.QtNetwork import QNetworkInterface

    addresses = set()
    for interface in QNetworkInterface.allInterfaces():
        if not interface.flags() & QNetworkInterface.IsUp:
            continue
        if interface.flags() & QNetworkInterface.IsLoopBack:
            continue
        for address in interface.addressEntries():
            if ipv4 := address.ip().toIPv4Address():
                addresses.add(str(ipaddress.IPv4Address(ipv4)))
    return sorted(addresses)


def broadcast_addresses() -> list[str]:
    from PySide6.QtNetwork import QNetworkInterface

    addresses = {"255.255.255.255"}
    for interface in QNetworkInterface.allInterfaces():
        if not interface.flags() & QNetworkInterface.IsUp:
            continue
        for address in interface.addressEntries():
            if ipv4 := address.broadcast().toIPv4Address():
                addresses.add(str(ipaddress.IPv4Address(ipv4)))
    return sorted(addresses)


def discover(expected: str, port: int, *, exact: bool) -> list[tuple[str, int]]:
    found = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for address in broadcast_addresses():
            try:
                udp.sendto(DISCOVER, (address, port))
            except OSError:
                continue
        deadline = time.monotonic() + 1.5
        while (remaining := deadline - time.monotonic()) > 0:
            udp.settimeout(remaining)
            try:
                raw, sender = udp.recvfrom(256)
            except TimeoutError:
                break
            except ConnectionResetError:
                continue
            parts = raw.decode("ascii", errors="ignore").split()
            if len(parts) != 3 or parts[0] != ANNOUNCE:
                continue
            _, digest, raw_port = parts
            if not re.fullmatch(r"[0-9a-f]{64}", digest) or not re.fullmatch(r"[0-9]{1,5}", raw_port):
                continue
            tcp_port = int(raw_port)
            match = digest == expected if exact else fingerprint_digits(digest) == expected
            if match and 0 < tcp_port <= 65535:
                found.add((sender[0], tcp_port))
                if len(found) >= 8:
                    break
    return sorted(found)


@contextmanager
def dial(address, expected: str, *, exact: bool):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # The out-of-band pin is checked before any application bytes.
    with socket.create_connection(address, timeout=TIMEOUT) as raw:
        with ctx.wrap_socket(raw) as tls:
            digest = fingerprint(tls.getpeercert(binary_form=True))
            identity = digest if exact else fingerprint_digits(digest)
            if not secrets.compare_digest(identity, expected):
                raise IdentityMismatch("Сертификат центра не соответствует коду подключения.")
            yield Frames(tls), digest


def hub_identity(store: SyncStore):
    # A single immutable identity survives hub restarts and IP changes.
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    saved = store.setting("tls_identity")
    if saved is not None:
        return json.loads(saved)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TimeTrace LAN")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=3650))
            .sign(key, hashes.SHA256()))
    identity = {
        "certificate": cert.public_bytes(serialization.Encoding.PEM).decode(),
        "private_key": key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()).decode(),
    }
    store.set_setting("tls_identity", json.dumps(identity))
    return identity


class Hub:
    def __init__(self, store: SyncStore, port: int = PORT, *, host: str = "0.0.0.0"):
        self.store = store
        identity = hub_identity(store)
        self.digest = fingerprint(ssl.PEM_cert_to_DER_cert(identity["certificate"]))
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._context.minimum_version = ssl.TLSVersion.TLSv1_2
        with TemporaryDirectory() as directory:
            cert, key = Path(directory) / "cert.pem", Path(directory) / "key.pem"
            cert.write_text(identity["certificate"], encoding="ascii")
            key.write_text(identity["private_key"], encoding="ascii")
            self._context.load_cert_chain(cert, key)

        self._tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self._tcp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                self._udp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                self._tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._tcp.bind((host, port))
            self.port = self._tcp.getsockname()[1]
            self._udp.bind((host, self.port))
            self._tcp.listen(8)
        except OSError:
            self._udp.close()
            self._tcp.close()
            raise
        self._closed = threading.Event()
        self._lock = threading.Lock()
        self._syncing = set()
        self._connections = set()
        self._pin = ""
        self._expires = 0.0
        self._attempts = 0
        self._slots = threading.BoundedSemaphore(8)
        self._workers = ThreadPoolExecutor(max_workers=8, thread_name_prefix="timetrace-peer")
        self._thread = threading.Thread(target=self._serve, name="timetrace-hub", daemon=True)
        self._thread.start()

    def invite(self) -> str:
        with self._lock:
            self._pin = f"{secrets.randbelow(1_000_000):06d}"
            self._expires = time.monotonic() + 300
            self._attempts = 0
            return fingerprint_digits(self.digest) + self._pin

    def close(self) -> None:
        self._closed.set()
        self._thread.join()
        self._tcp.close()
        self._udp.close()
        with self._lock:
            for conn in self._connections:
                shutdown(conn)
        self._workers.shutdown()

    def _serve(self) -> None:
        broadcast = f"{ANNOUNCE} {self.digest} {self.port}".encode()
        while not self._closed.is_set():
            ready, _, _ = select.select([self._tcp, self._udp], [], [], 0.25)
            if self._udp in ready:
                try:
                    data, peer = self._udp.recvfrom(256)
                    if data == DISCOVER:
                        self._udp.sendto(broadcast, peer)
                except OSError:
                    pass
            if self._tcp in ready:
                conn, _ = self._tcp.accept()
                if self._slots.acquire(blocking=False):
                    with self._lock:
                        self._connections.add(conn)
                    self._workers.submit(self._handle, conn)
                else:
                    conn.close()

    def _handle(self, raw) -> None:
        conn = raw
        try:
            with closing(raw):
                raw.settimeout(TIMEOUT)
                with self._context.wrap_socket(raw, server_side=True, do_handshake_on_connect=False) as tls:
                    with self._lock:
                        self._connections.discard(raw)
                        if self._closed.is_set():
                            return
                        self._connections.add(tls)
                        conn = tls
                    tls.do_handshake()
                    frames = Frames(tls)
                    message = frames.receive()
                    if message.get("v") != VERSION:
                        raise ValueError("Incompatible protocol")
                    status = message.get("device")
                    validate_device(status)
                    device = status["id"]
                    secret = token_hash(message.get("token"))
                    if secret is None or device == self.store.local.id:
                        raise ValueError("Invalid identity")
                    if message.get("type") == "pair":
                        self._pair(frames, message.get("pin"), status, secret)
                    elif message.get("type") == "sync":
                        expected = self.store.device_token(device)
                        if expected is None or not secrets.compare_digest(expected, secret):
                            frames.send({"type": "error", "reason": "unpaired"})
                            return
                        with self._lock:
                            if device in self._syncing:
                                return
                            self._syncing.add(device)
                        try:
                            self._sync(frames, message, status)
                        finally:
                            with self._lock:
                                self._syncing.remove(device)
                    # The client closes first so a Windows hub can bind the
                    # listening port again after an ordinary shutdown.
                    tls.settimeout(TIMEOUT)
                    tls.recv(1)
        except NETWORK_ERRORS as exc:
            LOG.debug("TimeTrace hub connection ended: %s", exc)
        finally:
            with self._lock:
                self._connections.discard(conn)
            self._slots.release()

    def _pair(self, frames, pin, status, secret) -> None:
        accepted = False
        with self._lock:
            if (not self._closed.is_set() and self._pin
                    and time.monotonic() < self._expires and self._attempts < 6):
                self._attempts += 1
                accepted = (isinstance(pin, str) and pin.isascii()
                            and secrets.compare_digest(pin, self._pin))
                if accepted:
                    if (not self.store.device_token(status["id"])
                            and len(self.store.paired_statuses()) >= MAX_DEVICES):
                        accepted = False
                    else:
                        self.store.save_device(status, secret)
                        self._pin = ""
        frames.send({"type": "ok"} if accepted else {"type": "error", "reason": "pin"})

    def _sync(self, frames, message, status) -> None:
        device = status["id"]
        cursors = validate_cursors(message.get("cursors"), by_device=True)
        icon_cursors = message.get("icon_cursors")
        if not isinstance(icon_cursors, dict):
            icon_cursors = None
        new_icons = status.get("icon_revision")
        wants_icons = bool(
            isinstance(new_icons, str) and re.fullmatch(r"[0-9a-f]{64}", new_icons)
            and new_icons != self.store.icon_revision(device) and icon_cursors is not None
        )
        first = self.store.cursors(device=device).get(device, {})
        features = extensions.negotiate(extensions.FEATURES, message.get("features"))
        ready = {"type": "ready", "cursors": first, "send_icons": wants_icons}
        if features:
            with self.store._connect() as conn:
                known = extensions.cursors(conn, self.digest)
            ready.update(features=sorted(features), extensions={
                k:v for k,v in known.items() if k.startswith(device+"/")})
        frames.send(ready)
        batch = frames.receive()
        if wants_icons and batch.get("type") == "icons":
            status["icons"] = batch.get("icons")
            batch = frames.receive()
        for _ in range(2 * BATCHES_PER_STREAM + 1):
            if batch.get("type") == "end":
                break
            if batch.get("type") != "batch":
                raise ValueError("Invalid upload")
            if self._closed.is_set():
                return
            self.store.apply_batch(device, batch.get("kind"), batch.get("rows"))
            batch = frames.receive()
        else:
            raise ValueError("Too many batches")
        self.store.save_device(status)

        local = self.store.device_status()
        for source in [local, *self.store.paired_statuses()]:
            if self._closed.is_set():
                return
            owner = source["id"]
            if owner == device:
                continue
            if owner == self.store.local.id:
                # The local status snapshot already contains its icon revision.
                if icon_cursors is None or icon_cursors.get(owner) == source["icon_revision"]:
                    source.pop("icons")
            elif icon_cursors is not None:
                if self.store.icon_revision(owner) != icon_cursors.get(owner):
                    source["icons"] = self.store.icons(owner)
            frames.send({"type": "device", "device": source})
            cursor = cursors.get(owner, {})
            batches = (self.store.local_batches(cursor) if owner == self.store.local.id
                       else self.store.remote_batches(owner, cursor))
            for batch in batches:
                frames.send({"type": "batch", "id": owner, **batch})
        frames.send(END)
        if features:
            extensions.receive_streams(self.store, frames, self.digest, features, device)
            extensions.send_streams(self.store, frames, self.digest, features,
                                    message.get("extensions", {}), relay=True, skip=device)


class DesktopSync:
    def __init__(self, store: SyncStore):
        self.store = store
        self.status = ""
        self._stop = threading.Event()
        self._requests = Queue()
        self._connection_lock = threading.Lock()
        self._connection = None
        self._thread = None
        self.hub = None
        if store.setting("host") == "1":
            try:
                self.host()
            except (OSError, ValueError):
                self.status = "Не удалось запустить центр синхронизации."
        elif store.setting("link"):
            self._start()

    def _start(self) -> None:
        if not self._thread:
            self._thread = threading.Thread(target=self._run, name="timetrace-sync", daemon=True)
            self._thread.start()

    def host(self) -> Hub:
        if self.store.setting("link"):
            raise ValueError("Сначала отключитесь от текущего центра.")
        if self.hub is None:
            self.hub = Hub(self.store)
            self.store.set_setting("host", "1")
        self.status = "Этот компьютер — центр синхронизации."
        return self.hub

    def disconnect(self) -> None:
        # Keep the received history. This only revokes the local connection.
        if self.hub:
            self.hub.close()
            self.hub = None
        self.store.set_setting("host", None)
        with self._connection_lock:
            self.store.set_setting("link", None)
            if self._connection:
                shutdown(self._connection)
            self.status = ""

    def pair(self, code: str, address: str = "") -> None:
        if self.hub:
            raise ValueError("Сначала остановите центр на этом компьютере.")
        if self.status == "Подключение…":
            return
        code = normalize_code(code)
        if address:
            try:
                address = str(ipaddress.IPv4Address(address))
            except ValueError as exc:
                raise ValueError("Введите IPv4-адрес центра.") from exc
        self.status = "Подключение…"
        self._requests.put((code, address))
        self._start()

    def close(self) -> None:
        self._stop.set()
        self._requests.put(None)
        with self._connection_lock:
            if self._connection:
                shutdown(self._connection)
        if self.hub:
            self.hub.close()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                request = self._requests.get(timeout=SYNC_SECONDS)
            except Empty:
                request = None
            if self._stop.is_set():
                return
            if request:
                try:
                    self._pair(*request)
                except NETWORK_ERRORS as exc:
                    LOG.debug("TimeTrace could not pair: %s", exc)
                    self.status = str(exc) if isinstance(exc, ValueError) else (
                        "Центр недоступен. Проверьте Wi-Fi или укажите IPv4-адрес."
                    )
                    continue
            raw = self.store.setting("link")
            if not raw:
                continue
            try:
                self._sync(json.loads(raw))
                self._update_link_status("История синхронизируется.")
            except PairRequired as exc:
                self._update_link_status(str(exc))
            except NETWORK_ERRORS as exc:
                LOG.debug("TimeTrace synchronization deferred: %s", exc)
                self._update_link_status("Центр недоступен. История сохраняется на этом устройстве.")

    def _update_link_status(self, text: str) -> None:
        with self._connection_lock:
            if self.store.setting("link"):
                self.status = text

    def _pair(self, code: str, address: str) -> None:
        selector, pin = code[:18], code[18:]
        candidates = [(address, PORT)] if address else discover(selector, PORT, exact=False)
        if not candidates:
            raise ValueError("Центр не найден. Проверьте Wi-Fi или укажите IPv4-адрес.")
        token = secrets.token_hex(32)
        last_error = None
        for endpoint in candidates:
            try:
                with dial(endpoint, selector, exact=False) as (frames, digest):
                    status = self.store.device_status()
                    status.pop("icons")
                    frames.send({"type": "pair", "v": VERSION, "pin": pin, "token": token,
                                 "device": status})
                    if frames.receive().get("type") != "ok":
                        raise ValueError("Код не принят. Получите новый код на центре.")
                    with self._connection_lock:
                        if not self._stop.is_set():
                            self.store.set_setting("link", json.dumps(
                                {"address": endpoint, "fingerprint": digest, "token": token}
                            ))
                    return
            except NETWORK_ERRORS as exc:
                last_error = exc
        raise last_error

    def _sync(self, link: dict) -> None:
        # A first sync may start years before the day shown in the window.
        # Continue from the committed cursors without waiting for the next timer.
        for _ in range(CATCHUP_ROUNDS):
            if self._stop.is_set() or not self._sync_round(link):
                return
            self._stop.wait(0.15)

    def _sync_round(self, link: dict) -> bool:
        digest, token = link["fingerprint"], link["token"]
        endpoint = tuple(link["address"])
        try:
            return self._sync_endpoint(endpoint, digest, token)
        except (OSError, EOFError, IdentityMismatch):
            previous = json.dumps(link)
            for address in discover(digest, PORT, exact=True):
                if address != endpoint:
                    try:
                        more = self._sync_endpoint(address, digest, token)
                    except (OSError, EOFError, IdentityMismatch):
                        continue
                    link["address"] = address
                    self.store.replace_setting("link", previous, json.dumps(link))
                    return more
            raise

    def _sync_endpoint(self, endpoint, digest, token) -> bool:
        try:
            return self.exchange(endpoint, digest, token)
        except UploadInterrupted as exc:
            LOG.debug("TimeTrace upload interrupted; downloading available history: %s", exc)
            return self.exchange(endpoint, digest, token, upload=False)

    def exchange(self, endpoint, digest, token, *, upload: bool = True) -> bool:
        with dial(endpoint, digest, exact=True) as (frames, _):
            with self._connection_lock:
                raw = self.store.setting("link")
                if not raw or self._stop.is_set() or json.loads(raw)["token"] != token:
                    return False
                self._connection = frames.socket
            try:
                return self._exchange(frames, digest, token, upload)
            finally:
                with self._connection_lock:
                    self._connection = None

    def _exchange(self, frames, digest, token, upload: bool) -> bool:
        status = self.store.device_status()
        icons = status.pop("icons")
        with self.store._connect() as conn:
            known = extensions.cursors(conn, digest)
        frames.send({"type": "sync", "v": VERSION, "token": token, "device": status,
                     "features": list(extensions.FEATURES), "extensions": known,
                     "cursors": self.store.cursors(hub=digest),
                     "icon_cursors": self.store.icon_revisions(hub=digest)})
        reply = frames.receive()
        if reply.get("type") == "error" and reply.get("reason") == "unpaired":
            raise PairRequired("Отключите синхронизацию и подключите это устройство заново.")
        if reply.get("type") != "ready":
            raise ValueError("Invalid response")
        cursors = validate_cursors(reply.get("cursors"))
        outgoing = Counter()
        try:
            if upload and icons and reply.get("send_icons") is True:
                frames.send({"type": "icons", "icons": icons})
            for batch in self.store.local_batches(cursors) if upload else ():
                if self._stop.is_set():
                    return False
                outgoing[batch["kind"]] += len(batch["rows"])
                frames.send({"type": "batch", **batch})
            frames.send(END)
            part = frames.receive()
        except (OSError, EOFError) as exc:
            if outgoing and not self._stop.is_set():
                raise UploadInterrupted(str(exc)) from exc
            raise
        owner = None
        incoming = Counter()
        for _ in range((MAX_DEVICES + 1) * (2 * BATCHES_PER_STREAM + 1) + 1):
            if self._stop.is_set():
                return False
            kind = part.get("type")
            if kind == "end":
                features = extensions.negotiate(extensions.FEATURES, reply.get("features"))
                if features:
                    extensions.send_streams(self.store, frames, digest, features,
                                            reply.get("extensions", {}), upload=upload)
                    extensions.receive_streams(self.store, frames, digest, features)
                limit = BATCH_SIZE * BATCHES_PER_STREAM
                return any(count >= limit for count in (*outgoing.values(), *incoming.values()))
            if kind == "device":
                status = part.get("device")
                self.store.save_device(status, hub=digest)
                owner = status["id"]
            elif kind == "batch" and owner and owner == part.get("id"):
                stream, rows = part.get("kind"), part.get("rows")
                self.store.apply_batch(owner, stream, rows)
                incoming[owner, stream] += len(rows)
            else:
                raise ValueError("Invalid download")
            part = frames.receive()
        raise ValueError("Too many history batches")
