import json
import os
import tempfile
import threading
from dataclasses import replace

from .config import BUNDLED_CA
from .camera import CameraPreview
from .demo import DemoConnection
from .mqtt import PrinterConnection, tls_context
from .store import Store
from .telemetry import Telemetry


class Runtime:
    """One collector at a time; switches are serialized with API reads."""

    def __init__(self, settings, connection_factory=None):
        self.lock = threading.RLock()
        self.base = settings
        self.factory = connection_factory
        self.config_path = settings.database.with_name("connection.json")
        self.saved_printer = {"host": settings.host, "serial": settings.serial, "access_code": settings.access_code}
        self.settings = settings
        if self.config_path.exists():
            try:
                saved = json.loads(self.config_path.read_text())
                self.saved_printer = {k: saved["printer"][k] for k in ("host", "serial", "access_code")}
                if not all(isinstance(value, str) for value in self.saved_printer.values()):
                    raise ValueError()
                self.settings = self.make_settings(saved["mode"])
            except (ValueError, KeyError, TypeError):
                raise ValueError("Configurazione locale non valida: controllare data/connection.json") from None
        self._activate(self.settings)

    def make_settings(self, mode, printer=None):
        ca = self.base.ca_file
        if not ca or not os.path.isfile(ca):
            ca = str(BUNDLED_CA)
        return replace(self.base, mode=mode, **(printer or self.saved_printer), ca_file=ca)

    def _activate(self, settings):
        store = Store(settings.database, settings.scope)
        telemetry = Telemetry(store, settings.sample_seconds, settings.retention_days)
        if self.factory:
            connection = self.factory(telemetry)
        elif settings.mode == "demo":
            connection = DemoConnection(telemetry)
        else:
            connection = PrinterConnection(settings, telemetry)
        try:
            connection.start()
        except Exception:
            connection.stop()
            raise
        self.settings, self.store, self.telemetry, self.connection = settings, store, telemetry, connection
        self.camera = CameraPreview(settings)

    def _persist(self, mode, printer):
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        # mkstemp creates a 0600 file; replace commits the entire configuration atomically.
        fd, temporary = tempfile.mkstemp(prefix=".connection-", dir=self.config_path.parent)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump({"version": 1, "mode": mode, "printer": printer}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.config_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def switch(self, mode, printer=None):
        with self.lock:
            saved_printer = printer or self.saved_printer
            target = self.make_settings(mode, saved_printer)
            if mode == "live":
                tls_context(target)  # Reject a bad CA before interrupting the existing collector.
            old_settings, old_printer = self.settings, self.saved_printer
            self._persist(mode, saved_printer)  # Disk errors leave the current connection intact.
            self.camera.stop()
            self.connection.stop()
            try:
                self._activate(target)
            except Exception:
                self._persist(old_settings.mode, old_printer)
                self._activate(old_settings)
                raise
            self.saved_printer = saved_printer

    def public_config(self):
        return {"mode": self.settings.mode, "host": self.saved_printer["host"],
                "serial": self.saved_printer["serial"], "has_access_code": bool(self.saved_printer["access_code"])}

    def stop(self):
        with self.lock:
            self.camera.stop()
            self.connection.stop()
