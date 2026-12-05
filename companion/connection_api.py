import ipaddress

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

router = APIRouter()


class ConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    host: str = Field(min_length=1, max_length=64)
    serial: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9]+$")
    access_code: str = Field(default="", max_length=128, repr=False)

    @field_validator("host")
    @classmethod
    def lan_ip(cls, value):
        try:
            address = ipaddress.ip_address(value.strip())
        except ValueError:
            raise ValueError("Inserire un indirizzo IP LAN valido") from None
        if not address.is_private or address.is_loopback or address.is_unspecified or address.is_multicast:
            raise ValueError("Inserire l'IP privato della stampante nella rete locale")
        return str(address)

    @field_validator("access_code")
    @classmethod
    def valid_code(cls, value):
        if value and (len(value) < 8 or not value.isascii() or not value.isalnum()):
            raise ValueError("Il codice LAN deve contenere almeno 8 caratteri alfanumerici")
        return value


def same_origin(request):
    origin = request.headers.get("origin")
    if request.headers.get("sec-fetch-site") == "cross-site" or (
        origin and origin != f"{request.url.scheme}://{request.headers.get('host', '')}"
    ):
        raise HTTPException(403, "Richiesta da un'origine diversa non consentita")


@router.get("/api/connection")
def get_connection(request: Request):
    runtime = request.app.state.runtime
    with runtime.lock:
        return runtime.public_config()


@router.post("/api/connection")
def connect_printer(payload: ConnectionInput, request: Request):
    same_origin(request)
    runtime = request.app.state.runtime
    with runtime.lock:
        previous = runtime.saved_printer
        code = payload.access_code
        if not code and payload.serial == previous["serial"]:
            code = previous["access_code"]
        if not code:
            raise HTTPException(422, "Inserire il codice di accesso LAN della stampante")
        printer = {"host": payload.host, "serial": payload.serial, "access_code": code}
        try:
            runtime.switch("live", printer)
        except (OSError, ValueError):
            # Never include payloads or exception text that may contain credentials.
            raise HTTPException(503, "Impossibile salvare o avviare la connessione. Controllare disco e certificato CA.") from None
        return {"message": "Configurazione salvata. Collegamento alla P1S in corso.", **runtime.public_config()}


@router.post("/api/connection/demo")
def switch_to_demo(request: Request):
    same_origin(request)
    runtime = request.app.state.runtime
    with runtime.lock:
        try:
            if runtime.settings.mode != "demo":
                runtime.switch("demo")
        except (OSError, ValueError):
            raise HTTPException(503, "Impossibile attivare la demo. Controllare l'archivio locale.") from None
        return {"message": "Demo attiva. Le impostazioni della P1S restano salvate.", **runtime.public_config()}
