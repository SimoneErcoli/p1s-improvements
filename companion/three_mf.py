"""Bounded, in-memory handling of sliced Bambu/Orca 3MF packages.

No extraction to disk and no XML evaluation. Only a selected plate's G-code
and its existing MD5 sidecar may change; all other member contents are copied.
"""
import copy
import hashlib
import io
import re
import stat
import zipfile
import zlib
from contextlib import contextmanager

MAX_ARCHIVE = 32 * 1024 * 1024
MAX_GCODE = 8 * 1024 * 1024
MAX_MEMBER = 64 * 1024 * 1024
MAX_EXPANDED = 128 * 1024 * 1024
MAX_OUTPUT = 64 * 1024 * 1024
MAX_ENTRIES = 2000
PLATE = re.compile(r"^Metadata/plate_([1-9]\d*)\.gcode$", re.I)


class ThreeMFError(ValueError):
    pass


def md5(data):
    return hashlib.md5(data, usedforsecurity=False).hexdigest().upper()


def decode_gcode(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ThreeMFError("Il G-code del piatto non è testo UTF-8/ASCII; il G-code binario non è supportato") from None
    if b"\0" in data or data.startswith(b"PK"):
        raise ThreeMFError("Il piatto non contiene G-code testuale supportato")
    return text


class BoundedOutput(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_OUTPUT:
            raise ThreeMFError("L'archivio risultante supera il limite di 64 MiB")
        return super().write(data)


@contextmanager
def open_3mf(raw):
    if len(raw) > MAX_ARCHIVE:
        raise ThreeMFError("Il file .3mf supera il limite di 32 MiB")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            infos = archive.infolist()
            if not infos or len(infos) > MAX_ENTRIES:
                raise ThreeMFError("Archivio vuoto o con più di 2000 elementi")
            total, seen, by_name, plates = 0, set(), {}, {}
            for info in infos:
                name = info.filename
                parts = name.rstrip("/").split("/")
                if (not name or name.startswith("/") or "\\" in name or ":" in name or
                    "\0" in info.orig_filename or any(ord(c) < 32 for c in name) or len(name) > 512 or
                    any(p in {"", ".", ".."} for p in parts)):
                    raise ThreeMFError("L'archivio contiene percorsi non validi")
                normalized = name.rstrip("/").casefold()
                if normalized in seen:
                    raise ThreeMFError("L'archivio contiene nomi duplicati o ambigui")
                seen.add(normalized)
                by_name[name.casefold()] = info
                if info.flag_bits & 1:
                    raise ThreeMFError("Gli archivi cifrati non sono supportati")
                if any(p.casefold() in {"_xmlsignatures", "_signatures"} for p in parts) or name.lower().endswith((".sig", ".p7s")):
                    raise ThreeMFError("L'archivio contiene firme digitali: la modifica non è supportata")
                file_type = stat.S_IFMT(info.external_attr >> 16)
                if file_type not in {0, stat.S_IFREG, stat.S_IFDIR}:
                    raise ThreeMFError("Gli archivi con collegamenti o file speciali non sono supportati")
                if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                    raise ThreeMFError("Metodo di compressione .3mf non supportato")
                total += info.file_size
                if info.file_size > MAX_MEMBER or total > MAX_EXPANDED:
                    raise ThreeMFError("Archivio troppo grande dopo la decompressione (massimo 64 MiB per elemento e 128 MiB totali)")
                match = PLATE.fullmatch(name)
                if match and not info.is_dir():
                    number = int(match[1])
                    if number in plates:
                        raise ThreeMFError("Piatti con numerazione ambigua")
                    if info.file_size > MAX_GCODE:
                        raise ThreeMFError(f"Il G-code del piatto {number} supera il limite di 8 MiB")
                    plates[number] = info
            if "[content_types].xml" not in by_name:
                raise ThreeMFError("Il file ZIP non è un contenitore .3mf riconosciuto")
            if not plates:
                raise ThreeMFError("Questo .3mf non contiene G-code di piatti già affettati. Esegui lo slicing in Bambu Studio/OrcaSlicer ed esporta un file .gcode.3mf")
            yield archive, by_name, plates
    except ThreeMFError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError, zlib.error, EOFError, OSError):
        raise ThreeMFError("Archivio .3mf danneggiato o non leggibile (ZIP/CRC non valido)") from None


def read_member(archive, info, limit):
    if info.file_size > limit:
        raise ThreeMFError("Un elemento supera il limite previsto")
    with archive.open(info) as stream:
        data = stream.read(limit+1)
    if len(data) > limit or len(data) != info.file_size:
        raise ThreeMFError("Dimensione di un elemento non valida")
    return data


def plate_data(archive, by_name, info):
    data = read_member(archive, info, MAX_GCODE)
    checksum_info = by_name.get((info.filename+".md5").casefold())
    checksum = None
    if checksum_info:
        checksum = read_member(archive, checksum_info, 1024)
        if not re.fullmatch(rb"\s*[0-9A-Fa-f]{32}\s*", checksum):
            raise ThreeMFError(f"Checksum MD5 non valido per {info.filename}")
        if checksum.strip().upper() != md5(data).encode("ascii"):
            raise ThreeMFError(f"Il checksum MD5 non corrisponde al G-code di {info.filename}")
    decode_gcode(data)
    return data, checksum_info, checksum


def inspect_3mf(raw):
    with open_3mf(raw) as (archive, by_name, plates):
        result = []
        for number, info in sorted(plates.items()):
            data, checksum_info, _ = plate_data(archive, by_name, info)
            result.append({"id":number, "path":info.filename, "gcode_bytes":len(data),
                           "gcode_sha256":hashlib.sha256(data).hexdigest(), "md5_present":checksum_info is not None})
        return {"format":"3mf", "archive_bytes":len(raw), "entry_count":len(archive.infolist()), "plates":result}


def extract_plate(raw, plate_id=None):
    with open_3mf(raw) as (archive, by_name, plates):
        if plate_id is None:
            if len(plates) != 1:
                raise ThreeMFError("Questo .3mf contiene più piatti: seleziona il piatto da ottimizzare")
            plate_id = next(iter(plates))
        if plate_id not in plates:
            raise ThreeMFError("Il piatto selezionato non è presente nell'archivio")
        info = plates[plate_id]
        data, checksum_info, _ = plate_data(archive, by_name, info)
        return data, {"plate_id":plate_id, "gcode_path":info.filename, "plate_count":len(plates),
                      "entry_count":len(archive.infolist()), "md5_present":checksum_info is not None,
                      "gcode_input_sha256":hashlib.sha256(data).hexdigest()}


def replace_plate(raw, plate_id, replacement):
    if len(replacement) > MAX_GCODE*2:
        raise ThreeMFError("Il G-code risultante supera il limite di 16 MiB")
    with open_3mf(raw) as (archive, by_name, plates):
        if plate_id not in plates:
            raise ThreeMFError("Piatto non presente nell'archivio")
        info = plates[plate_id]
        original, checksum_info, checksum = plate_data(archive, by_name, info)
        if original == replacement:
            # Validate every CRC even for a no-op, then retain the exact container bytes.
            for member in archive.infolist():
                with archive.open(member) as stream:
                    while stream.read(65536):
                        pass
            return bytes(raw), []
        changes = {info.filename:replacement}
        if checksum_info:
            match = re.fullmatch(rb"(\s*)[0-9A-Fa-f]{32}(\s*)", checksum)
            changes[checksum_info.filename] = match[1]+md5(replacement).encode("ascii")+match[2]
        result = BoundedOutput()
        with zipfile.ZipFile(result, "w") as target:
            target.comment = archive.comment
            for member in archive.infolist():
                # Copy ZipInfo to retain timestamps, attributes, extras, comments and order.
                metadata = copy.copy(member)
                with archive.open(member) as source, target.open(metadata, "w") as sink:
                    if member.filename in changes:
                        # Drain the input as well so corrupt source CRCs are never silently repaired.
                        while source.read(65536):
                            pass
                        sink.write(changes[member.filename])
                    else:
                        while chunk := source.read(65536):
                            sink.write(chunk)
        return result.getvalue(), list(changes)
