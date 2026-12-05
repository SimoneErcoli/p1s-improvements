import json
import logging
import ssl
import time
import uuid

import paho.mqtt.client as mqtt

logger = logging.getLogger(__name__)


class PrinterTLSContext(ssl.SSLContext):
    """Use the printer serial for SNI/hostname validation while connecting to its IP."""
    serial: str

    def wrap_socket(self, *args, **kwargs):
        kwargs["server_hostname"] = self.serial
        return super().wrap_socket(*args, **kwargs)


def tls_context(settings):
    context = PrinterTLSContext(ssl.PROTOCOL_TLS_CLIENT)
    context.serial = settings.serial
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cafile=settings.ca_file)
    # Bambu's older CA omits Key Usage; retain chain and serial validation.
    context.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    return context


class PrinterConnection:
    def __init__(self, settings, telemetry):
        self.settings, self.telemetry = settings, telemetry
        self.stopping = False
        self.last_push = 0
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=f"p1s-companion-{uuid.uuid4().hex[:12]}")
        self.client.username_pw_set("bblp", settings.access_code)
        self.client.tls_set_context(tls_context(settings))
        self.client.reconnect_delay_set(min_delay=2, max_delay=60)
        self.client.connect_timeout = 8
        self.client.on_connect = self.on_connect
        self.client.on_subscribe = self.on_subscribe
        self.client.on_disconnect = self.on_disconnect
        self.client.on_connect_fail = self.on_connect_fail
        self.client.on_message = self.on_message

    def start(self):
        self.stopping = False
        self.client.connect_async(self.settings.host, 8883, keepalive=30)
        self.client.loop_start()

    def stop(self):
        self.stopping = True
        self.client.disconnect()
        self.client.loop_stop()

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            self.telemetry.connection(False, "Accesso MQTT rifiutato: controllare il codice LAN e le impostazioni della stampante.")
            return
        # Wait for SUBACK before requesting the full snapshot.
        client.subscribe(f"device/{self.settings.serial}/report", qos=0)

    def on_subscribe(self, client, userdata, mid, reason_codes, properties):
        if any(code.is_failure for code in reason_codes):
            self.telemetry.connection(False, "Sottoscrizione MQTT rifiutata: controllare il numero di serie.")
            return
        self.telemetry.connection(True)
        # Initial synchronization only; never poll pushall faster than five minutes.
        if time.monotonic() - self.last_push >= 300 or not self.last_push:
            client.publish(f"device/{self.settings.serial}/request", json.dumps({
                "pushing": {"sequence_id": "1", "command": "pushall", "version": 1, "push_target": 1}
            }))
            self.last_push = time.monotonic()

    def on_connect_fail(self, client, userdata):
        self.telemetry.connection(False, "Connessione non riuscita: verificare IP, rete LAN e certificato CA. Nuovo tentativo automatico.")

    def on_disconnect(self, client, userdata, flags, reason_code, properties):
        if self.stopping:
            self.telemetry.connection(False, notify=False)
        else:
            self.telemetry.connection(False, self.telemetry.error or "Stampante disconnessa. Riconnessione automatica in corso.")

    def on_message(self, client, userdata, message):
        if message.topic != f"device/{self.settings.serial}/report" or message.retain:
            return
        try:
            self.telemetry.ingest(json.loads(message.payload))
        except (ValueError, TypeError, UnicodeDecodeError):
            logger.warning("Messaggio MQTT non valido ignorato")
        except Exception:
            # Do not log payloads/credentials; keep the network thread alive.
            logger.exception("Errore durante la memorizzazione della telemetria")
            self.telemetry.error = "Errore di memorizzazione della telemetria; controllare spazio disco e log."
