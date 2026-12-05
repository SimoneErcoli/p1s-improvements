"""Conservative linear G-code analysis and feedrate post-processing.

Coordinates, extrusion, order, thermal commands and opaque firmware commands are
preserved. Unknown state is a barrier, never a guess about printer position.
"""
import hashlib
import math
import re
from decimal import Decimal

NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
COMMAND = re.compile(r"^\s*([GMT]\d+(?:\.\d+)?)(?=\s|[A-Z]|$)", re.I)
ARGUMENT = re.compile(r"\s*([A-Z])\s*(" + NUMBER + r")", re.I)
NON_MOTION = {"M104", "M109", "M140", "M190", "M106", "M107", "M400", "M73", "M204", "M205", "M201", "M900", "G4"}


def parse_line(code):
    match = COMMAND.match(code)
    if not match or len(code) > 2048:
        return None
    command = match[1].upper()
    params, spans = {}, {}
    end = match.end()
    while code[end:].strip():
        arg = ARGUMENT.match(code, end)
        if not arg or arg[1].upper() in params:
            return None
        key, value = arg[1].upper(), float(arg[2])
        if not math.isfinite(value) or abs(value) > 1e9:
            return None
        params[key], spans[key] = value, (arg.start(1), arg.end(2))
        end = arg.end()
    return command, params, spans


def format_feed(value):
    text = format(Decimal(str(value)), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def optimize_gcode(text, *, travel_speed=None, max_flow=None, filament_diameter=1.75, cleanup=True, profile=None):
    lines = text.splitlines(keepends=True)
    if not lines or not any(COMMAND.match(line.partition(";")[0]) for line in lines):
        raise ValueError("Il file non contiene comandi G-code riconoscibili")
    codes = [line.partition(";")[0].strip().upper() for line in lines]
    blocked = any(re.match(r"N\d+(?=\s|[GMT])", code) or re.search(r"\*\d+\s*$", code) or any(c in code for c in "{}") for code in codes)
    blockers = sorted({match[1].upper() for code in codes if (match := COMMAND.match(code)) and
                       match[1].upper() in {"G20", "G2", "G3", "G5", "G53", "M200", "M486"}})
    performance = not blocked and not blockers
    metric_units_supported = not any(c in blockers for c in {"G20", "M200"})
    warnings = []
    if blocked:
        warnings.append("File numerato/con checksum o con variabili non risolte: esportazione disabilitata. Usa un G-code già generato dallo slicer, senza checksum di trasporto.")
    if blockers:
        warnings.append("Modifiche alle velocità disabilitate per comandi non supportati: " + ", ".join(blockers))
    output, changes = [], []
    change_count = 0
    stats = {"linear_moves": 0, "analyzed_moves": 0, "skipped_moves": 0, "travel_changes": 0,
             "flow_caps": 0, "redundant_feedrates": 0, "feed_restorations": 0,
             "distance_mm": 0.0, "motion_seconds_before": 0.0, "motion_seconds_after": 0.0,
             "peak_flow_before": 0.0, "peak_flow_after": 0.0}
    xyz = dict.fromkeys("XYZ")
    e_position = None
    absolute, e_absolute = None, None
    feed, output_feed = None, None
    speed_factor, flow_factor = 1.0, 1.0
    speed_known, flow_known = True, True
    axis_limit = {"X": 500.0, "Y": 500.0}
    conditional = 0
    last_motion = "G1"
    opaque = set()
    nozzle_targets = []

    def changed(index, before, after, reason):
        nonlocal change_count
        change_count += 1
        if len(changes) < 200:
            changes.append({"line": index, "before": before[:300], "after": after[:300], "reason": reason})

    def restore(index):
        nonlocal output_feed
        if feed is not None and output_feed is not None and abs(output_feed-feed) > 1e-6:
            line = f"{last_motion} F{format_feed(feed)}"
            if output and not output[-1].endswith(("\n", "\r")):
                output[-1] += "\n"
            output.append(line + "\n")
            changed(index, "", line, "Ripristino del feedrate originale prima di una barriera")
            stats["feed_restorations"] += 1
            output_feed = feed

    def invalidate():
        nonlocal xyz, e_position, feed, output_feed, absolute, e_absolute
        xyz, e_position, feed, output_feed = dict.fromkeys("XYZ"), None, None, None
        absolute, e_absolute = None, None

    for index, original in enumerate(lines, 1):
        content = original.rstrip("\r\n")
        ending = original[len(content):]
        code, separator, comment = content.partition(";")
        if not code.strip():
            output.append(original)
            continue
        parsed = parse_line(code)
        command = parsed[0] if parsed else (COMMAND.match(code)[1].upper() if COMMAND.match(code) else "non riconosciuto")
        if command in {"M622", "M623"}:
            restore(index)
            conditional += 1 if command == "M622" else -1
            if conditional < 0:
                blocked = True
                conditional = 0
            invalidate()
            output.append(original)
            continue
        if conditional:
            output.append(original)
            if command in {"G0", "G1"}:
                stats["linear_moves"] += 1
                stats["skipped_moves"] += 1
            continue
        if not parsed:
            restore(index)
            invalidate()
            opaque.add(command)
            if command in {"M220", "M221"}:
                performance = False
                if command == "M220":
                    speed_known = False
                else:
                    flow_known = False
                warnings.append("Moltiplicatore di velocità/flusso non interpretabile: modifiche alle velocità disabilitate da questo punto.")
            output.append(original)
            continue
        command, params, spans = parsed
        if command in {"G90", "G91"} and not params:
            restore(index)
            absolute = e_absolute = command == "G90"
        elif command in {"M82", "M83"} and not params:
            e_absolute = command == "M82"
        elif command == "G21" and not params:
            pass
        elif command == "G92" and set(params) <= set("XYZE"):
            for axis in "XYZ":
                if axis in params:
                    xyz[axis] = params[axis]
            if "E" in params:
                e_position = params["E"]
        elif command == "M220" and set(params) == {"S"}:
            restore(index)
            speed_factor = params["S"]/100
            speed_known = True
        elif command == "M221" and "S" in params and set(params) <= {"S", "T"}:
            flow_factor = params["S"]/100
            flow_known = True
        elif command == "M203" and set(params) <= set("XYZE"):
            for axis in "XY":
                if axis in params:
                    axis_limit[axis] = min(500, max(0, params[axis]))
        elif command in {"G0", "G1"} and set(params) <= set("XYZEF"):
            stats["linear_moves"] += 1
            last_motion = command
            if "F" in params:
                feed = params["F"] if params["F"] > 0 else None
            next_xyz = dict(xyz)
            for axis in "XYZ":
                if axis in params:
                    next_xyz[axis] = params[axis] if absolute is True else (xyz[axis]+params[axis] if absolute is False and xyz[axis] is not None else None)
            delta_e = 0.0 if "E" not in params else None
            if "E" in params:
                if e_absolute is False:
                    delta_e = params["E"]
                elif e_absolute is True and e_position is not None:
                    delta_e = params["E"]-e_position
                e_position = params["E"] if e_absolute is True else (e_position+params["E"] if e_position is not None else None)
            known = absolute is not None and all(xyz[a] is not None and next_xyz[a] is not None for a in "XYZ")
            distance = math.sqrt(sum((next_xyz[a]-xyz[a])**2 for a in "XYZ")) if known else 0
            xy_move = known and (next_xyz["X"] != xyz["X"] or next_xyz["Y"] != xyz["Y"])
            target = feed
            reasons = []
            volume = max(0, delta_e or 0)*math.pi*(filament_diameter/2)**2*max(0,flow_factor)
            if metric_units_supported and speed_known and known and distance > 0 and feed and speed_factor > 0:
                stats["analyzed_moves"] += 1
                stats["distance_mm"] += distance
                stats["motion_seconds_before"] += distance/(feed/60*speed_factor)
                if performance and travel_speed and xy_move and next_xyz["Z"] == xyz["Z"] and delta_e == 0:
                    target = math.floor(min(travel_speed, axis_limit["X"], axis_limit["Y"])/speed_factor*60000)/1000
                    if target > 0 and abs(target-feed) > 1e-6:
                        reasons.append("Velocità spostamento XY richiesta")
                        stats["travel_changes"] += 1
                    elif target <= 0:
                        target = feed
                if flow_known and delta_e is not None and delta_e > 0 and xy_move:
                    flow = volume*feed/60*speed_factor/distance
                    stats["peak_flow_before"] = max(stats["peak_flow_before"], flow)
                    if performance and max_flow and flow > max_flow:
                        candidate = math.floor(max_flow*distance/volume/speed_factor*60000)/1000
                        if candidate > 0:
                            target = candidate
                            reasons.append("Limite di portata del profilo filamento")
                            stats["flow_caps"] += 1
                        elif "Portata non limitabile alla risoluzione di feedrate supportata." not in warnings:
                            warnings.append("Portata non limitabile alla risoluzione di feedrate supportata.")
                    stats["peak_flow_after"] = max(stats["peak_flow_after"], volume*(target or feed)/60*speed_factor/distance)
                stats["motion_seconds_after"] += distance/((target or feed)/60*speed_factor)
            else:
                stats["skipped_moves"] += 1
            rewritten = code
            has_motion = bool(set(params) & set("XYZE"))
            if not blocked and target is not None and has_motion:
                if cleanup and "F" in spans and output_feed is not None and abs(output_feed-target) < 1e-6:
                    a,b = spans["F"]
                    rewritten = code[:a] + code[b:]
                    reasons.append("Feedrate modale duplicato rimosso")
                    stats["redundant_feedrates"] += 1
                elif output_feed is None or abs(output_feed-target) > 1e-6:
                    if "F" in spans:
                        a,b = spans["F"]
                        rewritten = code[:a] + "F" + format_feed(target) + code[b:] if reasons else code
                    elif reasons or (output_feed is not None and feed is not None and abs(output_feed-feed) > 1e-6):
                        rewritten = code.rstrip() + " F" + format_feed(target)
                        if not reasons:
                            reasons.append("Ripristino del feedrate originale sul movimento successivo")
                            stats["feed_restorations"] += 1
                output_feed = target
            elif "F" in params:
                output_feed = feed
            if rewritten != code:
                changed(index, content, rewritten + separator + comment, "; ".join(reasons))
            output.append(rewritten + separator + comment + ending)
            xyz = next_xyz
            continue
        elif command in NON_MOTION:
            if command in {"M104", "M109"} and params.get("S", 0) > 0:
                nozzle_targets.append(params["S"])
        else:
            restore(index)
            invalidate()
            opaque.add(command)
            if command == "M220":
                performance = False
                speed_known = False
                warnings.append("M220 non semplice: modifiche alle velocità disabilitate da questo punto.")
            if command == "M221":
                # Bambu axis-only M221 is not an extrusion multiplier.
                if not set(params) <= set("XYZ"):
                    performance = False
                    flow_known = False
                    warnings.append("M221 non supportato: modifiche alle velocità disabilitate da questo punto.")
        output.append(original)
    restore(len(lines)+1)
    if conditional:
        blocked = True
        warnings.append("Blocco condizionale Bambu non chiuso: esportazione disabilitata.")
    if opaque:
        warnings.append("Comandi opachi conservati; lo stato viene invalidato e i movimenti non interpretabili sono esclusi dalle stime: " + ", ".join(sorted(opaque)[:20]))
    if profile and nozzle_targets and (min(nozzle_targets)<profile["temperature_min"] or max(nozzle_targets)>profile["temperature_max"]):
        warnings.append("Il file richiede temperature fuori dal range del filamento selezionato. Nessuna temperatura è stata modificata.")
    if stats["travel_changes"] or stats["flow_caps"]:
        warnings.append("I tempi e gli avanzamenti precompilati nei commenti/M73 dello slicer restano quelli originali; non vengono ricalcolati dopo le modifiche.")
    warnings.append("Le durate sono stime cinematiche dei soli movimenti lineari analizzati: non simulano accelerazioni, jerk, attese, limiti firmware o cambi filamento. Verifica una stampa di prova; nessun risparmio reale è garantito.")
    result = "".join(output)
    for key in ("distance_mm", "motion_seconds_before", "motion_seconds_after", "peak_flow_before", "peak_flow_after"):
        stats[key] = round(stats[key], 4)
    report = {"input_sha256":hashlib.sha256(text.encode()).hexdigest(), "input_bytes":len(text.encode()),
              "output_bytes":len(result.encode()), "input_lines":len(lines), "output_lines":len(result.splitlines()),
              "change_count":change_count, "changes":changes, "warnings":warnings, "metrics":stats,
              "download_available":not blocked, "performance_edits_enabled":performance,
              "options":{"travel_speed_mm_s":travel_speed,"max_volumetric_speed":max_flow,"cleanup_feedrates":cleanup},
              "profile": {k:profile[k] for k in ("id","name","revision","nozzle_diameter","filament_diameter")} if profile else None}
    return report, result if not blocked else None
