"""P1S TLS/JPEG preview. One shared connection, one frame kept in memory."""
import socket
import ssl
import struct
import threading
import time
from collections import deque
from pathlib import Path

from .mqtt import tls_context

MAX_FRAME = 8 * 1024 * 1024


def auth_packet(code):
    password = code.encode("ascii")
    if len(password) > 32:
        raise ValueError("Il codice LAN della telecamera deve avere al massimo 32 caratteri")
    return struct.pack("<IIII32s32s", 0x40, 0x3000, 0, 0, b"bblp", password)


def read_exact(sock, size):
    result = bytearray()
    while len(result) < size:
        chunk = sock.recv(min(size - len(result), 65536))
        if not chunk:
            raise ConnectionError("Camera stream closed")
        result.extend(chunk)
    return bytes(result)


def read_frame(sock):
    length, _, _, _ = struct.unpack("<IIII", read_exact(sock, 16))
    if length < 4 or length > MAX_FRAME:
        raise ValueError("Invalid camera frame length")
    frame = read_exact(sock, length)
    if not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9"):
        raise ValueError("Invalid JPEG frame")
    return frame


class CameraPreview:
    def __init__(self, settings):
        self.settings = settings
        self.lock = threading.RLock()
        self.condition = threading.Condition(self.lock)
        self.sequence = 0
        self.session = 0
        self.frame_times = deque(maxlen=30)
        self.stop_event = threading.Event()
        self.thread = None
        self.sock = None
        self.enabled = False
        self.jpeg = None
        self.last_frame = None
        self.error = None
        self.connected = False

    def start(self):
        with self.lock:
            if self.enabled:
                return
            if self.thread and self.thread.is_alive():
                raise ValueError("La telecamera si sta arrestando. Riprova tra pochi secondi.")
            self.enabled, self.error = True, None
            self.session += 1
            self.frame_times.clear()
            self.stop_event.clear()
            if self.settings.mode == "demo":
                return
            self.thread = threading.Thread(target=self.run, name="p1s-camera", daemon=True)
            self.thread.start()

    def stop(self):
        with self.lock:
            self.enabled = False
            self.session += 1
            self.stop_event.set()
            self.condition.notify_all()
            sock, thread = self.sock, self.thread
            self.jpeg = None
            self.connected = False
            if sock:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()
        if thread:
            thread.join(timeout=6)

    def run(self):
        delay = 3
        while not self.stop_event.is_set():
            current = None
            try:
                context = tls_context(self.settings)
                packet = auth_packet(self.settings.access_code)
                current = socket.create_connection((self.settings.host, 6000), timeout=5)
                with self.lock:
                    if self.stop_event.is_set():
                        current.close()
                        return
                    self.sock = current
                current = context.wrap_socket(current, server_hostname=self.settings.serial)
                with self.lock:
                    self.sock = current
                current.settimeout(15)
                current.sendall(packet)
                while not self.stop_event.is_set():
                    frame = read_frame(current)
                    with self.lock:
                        if self.stop_event.is_set():
                            break
                        self.publish_frame(frame)
                    delay = 3
            except ssl.SSLCertVerificationError:
                with self.lock:
                    self.error = "Certificato telecamera non verificato. Controlla numero di serie e CA Bambu."
            except (OSError, ValueError):
                with self.lock:
                    self.error = "Telecamera non disponibile. Controlla accesso LAN, codice e porta 6000; nuovo tentativo automatico."
            finally:
                if current:
                    current.close()
                with self.lock:
                    self.sock, self.connected = None, False
                    self.jpeg = None
            self.stop_event.wait(delay)
            delay = min(delay * 2, 30)

    def status(self):
        with self.lock:
            demo = self.settings.mode == "demo"
            last = time.time() if demo and self.enabled else self.last_frame
            fps = None
            if not demo and self.enabled and self.connected and last and time.time() - last <= 20 and len(self.frame_times) >= 2:
                interval = self.frame_times[-1] - self.frame_times[0]
                fps = round((len(self.frame_times) - 1) / interval, 2) if interval > 0 else None
            return {"enabled": self.enabled, "mode": self.settings.mode, "session": self.session,
                    "received_fps": fps, "frames_received": self.sequence,
                    "connected": self.enabled and (demo or self.connected), "last_frame": last,
                    "stale": last is None or time.time() - last > 20, "error": self.error}

    def publish_frame(self, frame):
        with self.condition:
            self.jpeg, self.last_frame = frame, time.time()
            self.connected, self.error = True, None
            self.sequence += 1
            self.frame_times.append(time.monotonic())
            self.condition.notify_all()

    def next_frame(self, after, session, timeout=1):
        with self.condition:
            self.condition.wait_for(lambda: (self.jpeg is not None and self.sequence > after and self.last_frame is not None and time.time() - self.last_frame <= 20)
                                    or not self.enabled or self.session != session, timeout)
            if not self.enabled or self.session != session or self.sequence <= after or not self.jpeg:
                return None
            if not self.last_frame or time.time() - self.last_frame > 20:
                return None
            return self.sequence, self.jpeg

    def frame(self):
        with self.lock:
            if not self.enabled:
                return None
            if self.settings.mode == "demo":
                return (Path(__file__).parent / "static" / "demo-camera.svg").read_bytes(), "image/svg+xml"
            if self.jpeg and self.last_frame and time.time() - self.last_frame <= 20:
                return self.jpeg, "image/jpeg"
            return None


def mjpeg_frames(camera):
    """Push each new JPEG; a slow viewer skips old frames instead of accumulating latency."""
    session = camera.status()["session"]
    sequence = -1
    while True:
        status = camera.status()
        if not status["enabled"] or status["session"] != session:
            break
        latest = camera.next_frame(sequence, session)
        if latest is not None:
            sequence, frame = latest
            yield (b"--p1sframe\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                   str(len(frame)).encode("ascii") + b"\r\n\r\n" + frame + b"\r\n")
    yield b"--p1sframe--\r\n"
