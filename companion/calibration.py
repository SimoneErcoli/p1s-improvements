import json
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FilamentProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    brand: str = Field(default="", max_length=80)
    material: Literal["PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC", "Altro"] = "PLA"
    color: str = Field(default="", max_length=40)
    nozzle_diameter: Literal[0.2, 0.4, 0.6, 0.8] = 0.4
    filament_diameter: float = Field(default=1.75, ge=1.6, le=1.9)
    temperature_min: float = Field(ge=150, le=300)
    temperature_max: float = Field(ge=150, le=300)
    nozzle_temperature: float = Field(ge=150, le=300)
    bed_temperature: float = Field(default=55, ge=0, le=100)
    flow_ratio: float = Field(default=1, ge=0.5, le=1.5)
    pressure_advance: float | None = Field(default=None, ge=0, le=0.2)
    max_volumetric_speed: float | None = Field(default=None, gt=0, le=50)
    plate: Literal["textured_pei", "smooth_pei", "engineering", "other"] = "textured_pei"
    notes: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def temperature_range(self):
        if not self.temperature_min <= self.nozzle_temperature <= self.temperature_max:
            raise ValueError("La temperatura ugello deve rientrare nel range del produttore")
        return self


class ProfileUpdate(FilamentProfile):
    revision: int = Field(ge=1)


class CalibrationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    kind: Literal["temperature", "flow", "pressure_advance", "volumetric"]
    method: Literal["yolo", "pass1", "pass2"] = "yolo"
    start: float | None = None
    end: float | None = None
    step: float | None = Field(default=None, gt=0)
    margin_percent: float = Field(default=10, ge=5, le=30)
    conditions: str = Field(default="", max_length=1000)


class CalibrationResult(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    outcome: Literal["passed", "failed"]
    selected_value: float | None = None
    notes: str = Field(default="", max_length=2000)
    job_id: int | None = Field(default=None, ge=1)


def build_plan(profile, request):
    kind = request.kind
    if kind == "temperature":
        low, high, step = profile["temperature_min"], profile["temperature_max"], 5
        field, unit = "nozzle_temperature", "°C"
        instructions = ["In OrcaSlicer apri Calibrazione → Temperatura e usa solo il range indicato dal produttore.",
                        "Genera e stampa la torre con il profilo ugello e piatto qui registrato.",
                        "Confronta adesione tra layer, ponti e stringing; seleziona la temperatura con il miglior compromesso."]
        source = "https://github.com/OrcaSlicer/OrcaSlicer/wiki/temp_calib"
    elif kind == "flow":
        field, unit = "flow_ratio", "modificatore"
        low, high, step = {"yolo": (-0.05, 0.05, 0.01), "pass1": (-20, 20, 5), "pass2": (-9, 0, 1)}[request.method]
        instructions = [f"In OrcaSlicer seleziona la calibrazione Flow Ratio: {request.method.upper()}. Usa come valore iniziale {profile['flow_ratio']}.",
                        "Stampa i campioni e scegli la superficie superiore più uniforme, senza vuoti né accumuli.",
                        "Registra il modificatore scritto sul campione. YOLO somma il modificatore; Pass 1/2 applicano la formula percentuale."]
        source = "https://github.com/OrcaSlicer/OrcaSlicer/wiki/flow_ratio_calib"
    elif kind == "pressure_advance":
        field, unit = "pressure_advance", "K"
        low, high, step = 0, 0.08, 0.005
        instructions = ["In OrcaSlicer apri Calibrazione → Pressure Advance e scegli un test supportato per Bambu P1S.",
                        "Inserisci in Orca gli stessi valori iniziale, finale e passo del piano.",
                        "Scegli il tratto con larghezza uniforme e angoli regolari; registra il K osservato.",
                        "Trasferisci K nel controllo flow dynamics/pressure advance previsto dal tuo slicer: il Companion non lo invia alla stampante."]
        source = "https://github.com/OrcaSlicer/OrcaSlicer/wiki/pressure_advance_calib"
    else:
        field, unit = "max_volumetric_speed", "mm³/s"
        low, high, step = 5, 20, 1
        instructions = ["Calibra prima temperatura e rapporto di flusso. In OrcaSlicer apri Calibrazione → Max Volumetric Speed.",
                        "Usa in Orca il range e il passo del piano, mantenendo i limiti del profilo P1S.",
                        "Individua la prima portata con difetti o sottoestrusione e registra quel valore.",
                        f"Il Companion applicherà un margine del {request.margin_percent:g}% sotto il limite osservato. Se tutto il test riesce, estendi il piano e ripeti."]
        source = "https://github.com/OrcaSlicer/OrcaSlicer/wiki/volumetric_speed_calib"
    if kind != "flow":
        low = request.start if request.start is not None else low
        high = request.end if request.end is not None else high
        step = request.step if request.step is not None else step
    bounds = {"temperature": (profile["temperature_min"], profile["temperature_max"]),
              "flow": (-20, 20), "pressure_advance": (0, 0.2), "volumetric": (0.5, 50)}[kind]
    if not bounds[0] <= low <= high <= bounds[1] or step <= 0 or (high-low)/step > 100:
        raise ValueError("Range non valido o più di 101 campioni: controlla limiti e passo")
    candidates = [round(low + i*step, 6) for i in range(int((high-low)/step + 1e-7)+1)]
    return {"kind": kind, "method": request.method if kind == "flow" else kind,
            "field": field, "unit": unit, "start": low, "end": high, "step": step,
            "candidates": candidates, "margin_percent": request.margin_percent,
            "conditions": request.conditions, "instructions": instructions, "source": source,
            "baseline_revision": profile["revision"]}


def calculate_result(baseline, plan, selected):
    if selected is None or not any(abs(selected-v) < 1e-6 for v in plan["candidates"]):
        raise ValueError("Seleziona un valore presente nel piano di prova")
    value = selected
    formula = "Valore scelto dopo l'osservazione della stampa"
    if plan["kind"] == "flow":
        old = baseline["flow_ratio"]
        value = old + selected if plan["method"] == "yolo" else old*(100+selected)/100
        formula = f"{old:g} + ({selected:g})" if plan["method"] == "yolo" else f"{old:g} × (100 + ({selected:g})) / 100"
    elif plan["kind"] == "volumetric":
        value = selected*(1-plan["margin_percent"]/100)
        formula = f"{selected:g} × (1 − {plan['margin_percent']:g}/100)"
    value = round(value, 6)
    data = {k:v for k,v in baseline.items() if k in FilamentProfile.model_fields}
    FilamentProfile(**{**data, plan["field"]:value})
    return {"field": plan["field"], "value": value, "formula": formula}


class CalibrationStore:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def profile_row(row):
        return {**json.loads(row["data"]), "id": row["id"], "revision": row["revision"],
                "created_at": row["created_at"], "updated_at": row["updated_at"]}

    @staticmethod
    def run_row(row):
        return {k: json.loads(row[k]) if k in {"baseline", "plan", "result"} and row[k] else row[k]
                for k in row.keys() if k != "scope"}

    def profiles(self):
        with self.store.connect() as db:
            return [self.profile_row(r) for r in db.execute("SELECT * FROM filament_profiles WHERE scope=? ORDER BY id DESC", (self.store.scope,))]

    def get(self, profile_id):
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM filament_profiles WHERE scope=? AND id=?", (self.store.scope, profile_id)).fetchone()
            return self.profile_row(row) if row else None

    def create(self, data):
        now = time.time()
        with self.store.connect() as db:
            key = db.execute("INSERT INTO filament_profiles(scope,created_at,updated_at,data) VALUES(?,?,?,?)",
                             (self.store.scope, now, now, json.dumps(data))).lastrowid
        return self.get(key)

    def update(self, profile_id, revision, data):
        with self.store.connect() as db:
            updated = db.execute("UPDATE filament_profiles SET data=?,revision=revision+1,updated_at=? WHERE scope=? AND id=? AND revision=?",
                                 (json.dumps(data), time.time(), self.store.scope, profile_id, revision)).rowcount
            if not updated:
                raise ValueError("Profilo modificato in un'altra finestra: ricarica i dati")
        return self.get(profile_id)

    def runs(self, profile_id):
        with self.store.connect() as db:
            return [self.run_row(r) for r in db.execute("SELECT * FROM calibration_runs WHERE scope=? AND profile_id=? ORDER BY id DESC LIMIT 100", (self.store.scope, profile_id))]

    def run(self, run_id):
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM calibration_runs WHERE scope=? AND id=?", (self.store.scope, run_id)).fetchone()
            return self.run_row(row) if row else None

    def create_run(self, profile, plan):
        with self.store.connect() as db:
            key = db.execute("INSERT INTO calibration_runs(scope,profile_id,created_at,kind,baseline,plan) VALUES(?,?,?,?,?,?)",
                             (self.store.scope, profile["id"], time.time(), plan["kind"], json.dumps(profile), json.dumps(plan))).lastrowid
        return self.run(key)

    def complete(self, run, outcome):
        if outcome.job_id and not self.store.job_detail(outcome.job_id):
            raise ValueError("La stampa associata non appartiene alla sorgente attiva")
        result = outcome.model_dump()
        if outcome.outcome == "passed":
            result["recommendation"] = calculate_result(run["baseline"], run["plan"], outcome.selected_value)
        with self.store.connect() as db:
            updated = db.execute("UPDATE calibration_runs SET result=?,status=?,completed_at=? WHERE scope=? AND id=? AND status='planned'",
                                 (json.dumps(result), outcome.outcome, time.time(), self.store.scope, run["id"])).rowcount
            if not updated:
                raise ValueError("Questa sessione ha già un risultato registrato")
        return self.run(run["id"])

    def apply(self, run):
        if run["status"] != "passed" or run["applied_at"] is not None:
            raise ValueError("Il risultato non è applicabile o è già stato applicato")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM filament_profiles WHERE scope=? AND id=?", (self.store.scope, run["profile_id"])).fetchone()
            if not row or row["revision"] != run["baseline"]["revision"]:
                raise ValueError("Il profilo è cambiato dopo l'inizio del test. Crea una nuova sessione sul profilo aggiornato")
            profile = json.loads(row["data"])
            recommendation = run["result"]["recommendation"]
            profile[recommendation["field"]] = recommendation["value"]
            FilamentProfile(**profile)
            updated = db.execute("UPDATE calibration_runs SET applied_at=? WHERE scope=? AND id=? AND applied_at IS NULL", (time.time(), self.store.scope, run["id"])).rowcount
            if not updated:
                raise ValueError("Risultato già applicato")
            db.execute("UPDATE filament_profiles SET data=?,revision=revision+1,updated_at=? WHERE id=? AND scope=?",
                       (json.dumps(profile), time.time(), run["profile_id"], self.store.scope))
        return self.get(run["profile_id"])
