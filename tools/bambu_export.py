#!/usr/bin/env python3
"""
bambu_export.py - Post-processing script voor Bambu Studio.

Leest na het slicen de G-code uit en schrijft per slice een JSON-bestand met:
  - printtijd (model + totaal, in seconden en als tekst)
  - totaal filamentverbruik (gram, meter, cm3)
  - per filament: slot, type, kleur, profielnaam, merk, gram en meter

De G-code zelf wordt NIET aangepast. Bij een fout wordt alleen een logregel
geschreven, het slicen gaat altijd gewoon door.

Instellen in Bambu Studio: Process -> Others -> Post-processing scripts:
  "C:\\pad\\naar\\python.exe" "C:\\pad\\naar\\bambu_export.py";

Optioneel een andere uitvoermap:
  "C:\\pad\\naar\\python.exe" "C:\\pad\\naar\\bambu_export.py" --out "D:\\PrintLog";

Standaard uitvoermap: C:\\Users\\S_eem\\Documents\\Own custom software\\Bambulab\\PrintLog
(aan te passen via DEFAULT_OUT hieronder)

Per slice komt er een eigen map:
  PrintLog\\<datum_tijd> - <project> - <process-profiel>\\slice.json
Plus in PrintLog zelf het verzamelbestand prints.jsonl (alle slices onder elkaar).
"""

import json
import math
import os
import re
import sys
import traceback
import urllib.request
from datetime import datetime
from pathlib import Path

DEFAULT_OUT = Path(r"C:\Users\S_eem\Documents\Own custom software\Bambulab\PrintLog")

# Adres van de Printkosten-app op je TrueNAS-server (leeg = niet versturen).
# Voorbeeld: "http://192.168.1.50:8095"
SERVER_URL = ""


# ---------------------------------------------------------------- helpers

def parse_duration(text):
    """'1d 2h 5m 41s' -> seconden (int)."""
    if not text:
        return None
    total = 0
    found = False
    for value, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([dhms])", text):
        found = True
        total += float(value) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
    return int(round(total)) if found else None


def split_list(value):
    """Lijst uit de config: 'PLA;PETG' of '"a";"b"' of '1.24,1.24'."""
    if value is None:
        return []
    sep = ";" if ";" in value else ","
    return [v.strip().strip('"').strip() for v in value.split(sep)]


def to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- parser

def parse_gcode(path):
    header = {}
    config = {}
    in_header = False
    in_config = False

    # Voor eigen berekening van verbruik per filament (fallback)
    extruded_mm = {}          # tool -> mm filament
    tool = None
    relative_e = True         # Bambu gebruikt standaard M83 (relatief)
    last_e = 0.0

    re_kv_colon = re.compile(r"^;\s*([^:=]+?)\s*:\s*(.*)$")
    re_kv_eq = re.compile(r"^;\s*([^=]+?)\s*=\s*(.*)$")
    re_tool = re.compile(r"^T(\d+)\s*(?:;.*)?$")
    re_e = re.compile(r"\bE(-?\d*\.?\d+)")

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue

            if line.startswith(";"):
                if "HEADER_BLOCK_START" in line:
                    in_header = True
                    continue
                if "HEADER_BLOCK_END" in line:
                    in_header = False
                    continue
                if "CONFIG_BLOCK_START" in line:
                    in_config = True
                    continue
                if "CONFIG_BLOCK_END" in line:
                    in_config = False
                    continue

                if in_header:
                    if re.match(r"^;\s*(BambuStudio|OrcaSlicer)\b", line):
                        header["_slicer"] = line.lstrip("; ").strip()
                        continue
                    # 'model printing time: 1h 5m; total estimated time: 1h 12m'
                    for part in line.lstrip(";").split(";"):
                        m = re_kv_colon.match(";" + part.strip())
                        if m:
                            header[m.group(1).strip().lower()] = m.group(2).strip()
                    continue

                m = re_kv_eq.match(line)
                if m and (in_config or m.group(1).strip().startswith(("filament", "total", "estimated"))):
                    config[m.group(1).strip().lower()] = m.group(2).strip()
                continue

            # ---- G-code regels: verbruik per tool bijhouden
            if line.startswith("M83"):
                relative_e = True
                continue
            if line.startswith("M82"):
                relative_e = False
                continue
            mt = re_tool.match(line)
            if mt:
                n = int(mt.group(1))
                if n < 64:            # T255/T1000 enz. zijn speciale macro's
                    tool = n
                continue
            if line.startswith("G92"):
                me = re_e.search(line)
                if me:
                    last_e = float(me.group(1))
                continue
            if line.startswith(("G1 ", "G0 ", "G2 ", "G3 ")):
                me = re_e.search(line.split(";")[0])
                if me:
                    e = float(me.group(1))
                    delta = e if relative_e else e - last_e
                    if not relative_e:
                        last_e = e
                    if delta > 0 and tool is not None:
                        extruded_mm[tool] = extruded_mm.get(tool, 0.0) + delta

    return header, config, extruded_mm


def _bambu_window_title():
    """Windows: titel van het Bambu Studio-venster, bijv. 'Slayer helm - Bambu Studio'."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        titles = []

        def exe_of(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            h = kernel32.OpenProcess(0x1000, False, pid.value)   # QUERY_LIMITED_INFORMATION
            if not h:
                return ""
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return buf.value
                return ""
            finally:
                kernel32.CloseHandle(h)

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                n = user32.GetWindowTextLengthW(hwnd)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    if "bambu" in exe_of(hwnd).lower():
                        titles.append(buf.value)
            return True

        user32.EnumWindows(cb, 0)
        for t in titles:
            if "Bambu Studio" in t:
                return t
        return titles[0] if titles else None
    except Exception:
        return None


def _clean_title(title):
    t = (title or "").strip()
    for part in (" - Bambu Studio", "Bambu Studio - ", "Bambu Studio"):
        t = t.replace(part, "")
    t = t.strip(" *-")
    for ext in (".gcode.3mf", ".3mf"):
        if t.lower().endswith(ext):
            t = t[: -len(ext)]
    return t.strip() or None


def project_name(gcode_path):
    """Projectnaam. Bambu Studio geeft het script alleen een tijdelijke naam
    (bijv. '.40520.2.gcode'), dus we lezen de titel van het Bambu Studio-venster."""
    name = _clean_title(_bambu_window_title())
    if name and name.lower() not in ("untitled", "naamloos"):
        return name
    # Terugval: naam van het G-code-bestand, als dat geen tijdelijke naam is
    raw = Path((os.environ.get("SLIC3R_PP_OUTPUT_NAME") or "").replace("\\", "/")).name
    for ext in (".gcode.3mf", ".3mf", ".gcode"):
        if raw.lower().endswith(ext):
            raw = raw[: -len(ext)]
            break
    if not raw or raw.startswith(".") or re.fullmatch(r"[\d.]+", raw) or raw.lower().startswith("plate_"):
        return name or None
    return raw


def safe(text, maxlen=60):
    """Maak tekst geschikt voor een Windows-bestandsnaam."""
    text = re.sub(r'[<>:"/\\|?*@]+', " ", text or "")
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text[:maxlen].strip() or "onbekend"


def build_record(gcode_path, header, config, extruded_mm):
    def h(*keys):
        for k in keys:
            if k in header:
                return header[k]
        return None

    model_time_txt = h("model printing time")
    total_time_txt = h("total estimated time") or config.get("estimated printing time (normal mode)")

    types = split_list(config.get("filament_type"))
    colours = split_list(config.get("filament_colour"))
    profiles = split_list(config.get("filament_settings_id"))
    vendors = split_list(config.get("filament_vendor"))
    densities = [to_float(x) for x in split_list(config.get("filament_density") or h("filament_density"))]
    diameters = [to_float(x) for x in split_list(config.get("filament_diameter") or h("filament_diameter"))]
    costs = [to_float(x) for x in split_list(config.get("filament_cost"))]

    # Verbruik per filament zoals de slicer het rapporteert (indien aanwezig)
    used_g = [to_float(x) for x in split_list(config.get("filament used [g]"))]
    used_mm = [to_float(x) for x in split_list(config.get("filament used [mm]"))]

    # Welke slots worden echt gebruikt ('; filament: 1,3' in de header, 1-based)
    used_slots = []
    if h("filament"):
        used_slots = [int(x) - 1 for x in split_list(h("filament")) if x.isdigit()]
    if not used_slots:
        used_slots = sorted(extruded_mm) or sorted(i for i, g in enumerate(used_g) if g)

    def at(lst, i):
        return lst[i] if i < len(lst) else None

    filaments = []
    for i in sorted(set(used_slots) | set(extruded_mm)):
        dens = at(densities, i) or 1.24
        diam = at(diameters, i) or 1.75
        mm = at(used_mm, i) or extruded_mm.get(i)
        g = at(used_g, i)
        source = "slicer"
        if g is None and mm is not None:
            area_cm2 = math.pi * (diam / 20.0) ** 2          # mm -> cm
            g = (mm / 10.0) * area_cm2 * dens
            source = "berekend uit G-code"
        filaments.append({
            "slot": i + 1,
            "type": at(types, i),
            "kleur": at(colours, i),
            "profiel": at(profiles, i),
            "merk": at(vendors, i),
            "gram": round(g, 2) if g is not None else None,
            "meter": round(mm / 1000.0, 3) if mm is not None else None,
            "prijs_per_kg": at(costs, i),
            "bron_verbruik": source,
        })

    total_g = to_float(h("total filament weight [g]"))
    if total_g is None and filaments:
        total_g = round(sum(f["gram"] or 0 for f in filaments), 2)

    total_len = to_float(h("total filament length [mm]"))

    return {
        "geexporteerd_op": datetime.now().isoformat(timespec="seconds"),
        "gcode_bestand": str(gcode_path),
        "project": project_name(gcode_path),
        "uitvoernaam": os.environ.get("SLIC3R_PP_OUTPUT_NAME"),
        "process_profiel": config.get("print_settings_id", "").strip('"') or None,
        "slicer": header.get("_slicer"),
        "printer": config.get("printer_settings_id", "").strip('"') or None,
        "printtijd_model_s": parse_duration(model_time_txt),
        "printtijd_totaal_s": parse_duration(total_time_txt),
        "printtijd_model": model_time_txt,
        "printtijd_totaal": total_time_txt,
        "lagen": int(h("total layer number")) if (h("total layer number") or "").isdigit() else None,
        "totaal_gram": total_g,
        "totaal_meter": round(total_len / 1000.0, 3) if total_len else None,
        "totaal_cm3": to_float(h("total filament volume [cm^3]")),
        "filamenten": filaments,
    }


# ---------------------------------------------------------------- server

def _post(record):
    req = urllib.request.Request(
        SERVER_URL.rstrip("/") + "/api/slices",
        data=json.dumps(record).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=4) as r:
        return r.status == 200


def send_to_server(record, out_dir, name):
    """Stuur de slice naar de server. Lukt dat niet (server uit), dan komt hij
    in de wachtrij en wordt hij bij de volgende slice alsnog verstuurd."""
    if not SERVER_URL:
        return
    queue = out_dir / "_wachtrij"
    queue.mkdir(exist_ok=True)
    (queue / f"{name}.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    for item in sorted(queue.glob("*.json")):
        try:
            if _post(json.loads(item.read_text(encoding="utf-8"))):
                item.unlink()
        except Exception as e:
            with open(out_dir / "export_errors.log", "a", encoding="utf-8") as f:
                f.write(f"--- {datetime.now().isoformat()} server niet bereikbaar ({SERVER_URL}): {e}\n")
            break


# ---------------------------------------------------------------- main

def main(argv):
    args = list(argv[1:])
    out_dir = DEFAULT_OUT
    if "--out" in args:
        i = args.index("--out")
        out_dir = Path(args[i + 1])
        del args[i:i + 2]
    if not args:
        print("Gebruik: bambu_export.py [--out MAP] <gcode-bestand>")
        return 0
    gcode_path = Path(args[-1])           # slicer zet het G-code pad altijd als laatste

    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        header, config, extruded = parse_gcode(gcode_path)
        record = build_record(gcode_path, header, config, extruded)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        record["venstertitel"] = _bambu_window_title()      # om de projectnaam te controleren
        name = f"{stamp} - {safe(record['project'])} - {safe(record['process_profiel'])}"
        slice_dir = out_dir / name           # eigen map per slice
        slice_dir.mkdir(parents=True, exist_ok=True)
        out_file = slice_dir / "slice.json"
        out_file.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        # Ook een verzamelbestand in de hoofdmap: één regel per slice
        with open(out_dir / "prints.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        send_to_server(record, out_dir, name)
    except Exception:
        with open(out_dir / "export_errors.log", "a", encoding="utf-8") as f:
            f.write(f"--- {datetime.now().isoformat()} {gcode_path}\n{traceback.format_exc()}\n")
    return 0                               # nooit het slicen blokkeren


if __name__ == "__main__":
    sys.exit(main(sys.argv))
