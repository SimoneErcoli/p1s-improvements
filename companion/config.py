import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BUNDLED_CA = Path(__file__).parent / "certs" / "bambu-ca.pem"

@dataclass(frozen=True)
class Settings:
    mode: str = "demo"
    database: Path = Path("data/companion.sqlite3")
    host: str = ""
    serial: str = ""
    access_code: str = field(default="", repr=False)
    ca_file: str = str(BUNDLED_CA)
    sample_seconds: int = 10
    retention_days: int = 30
    gcode_max_upload_mib: int = 0

    def __post_init__(self):
        if self.mode not in {"demo", "live"}:
            raise ValueError("COMPANION_MODE deve essere demo o live")
        if self.sample_seconds < 1 or self.retention_days < 1:
            raise ValueError("Intervallo campioni e conservazione devono essere positivi")
        if self.gcode_max_upload_mib < 0:
            raise ValueError("GCODE_MAX_UPLOAD_MIB deve essere zero (nessun limite) o positivo")
        if self.mode == "live":
            if not self.host or not re.fullmatch(r"[A-Za-z0-9]+", self.serial) or not self.access_code:
                raise ValueError("In modalità live impostare P1S_HOST, P1S_SERIAL e P1S_ACCESS_CODE")
            if not self.ca_file or not Path(self.ca_file).is_file():
                raise ValueError("Impostare P1S_CA_FILE con il certificato CA Bambu Lab (vedi README)")

    @property
    def scope(self):
        return "demo" if self.mode == "demo" else f"p1s:{self.serial}"

    @classmethod
    def from_env(cls):
        load_dotenv()
        return cls(
            mode=os.getenv("COMPANION_MODE", "demo"),
            database=Path(os.getenv("COMPANION_DB", "data/companion.sqlite3")),
            host=os.getenv("P1S_HOST", "").strip(),
            serial=os.getenv("P1S_SERIAL", "").strip(),
            access_code=os.getenv("P1S_ACCESS_CODE", ""),
            ca_file=os.getenv("P1S_CA_FILE", "") or str(BUNDLED_CA),
            sample_seconds=int(os.getenv("SAMPLE_SECONDS", "10")),
            retention_days=int(os.getenv("RETENTION_DAYS", "30")),
            gcode_max_upload_mib=int(os.getenv("GCODE_MAX_UPLOAD_MIB", "0")),
        )
