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
import time
import traceback
import urllib.request
from datetime import datetime
from pathlib import Path

DEFAULT_OUT = Path(r"C:\Users\S_eem\Documents\Own custom software\Bambulab\PrintLog")

# Adres van de Printkosten-app op je TrueNAS-server (leeg = niet versturen).
# Voorbeeld: "http://192.168.1.50:8095"
SERVER_URL = ""
# Of: zet het adres in server_url.txt naast dit script (blijft bewaard bij updaten).
if not SERVER_URL:
    try:
        SERVER_URL = (Path(__file__).resolve().parent / "server_url.txt").read_text(encoding="utf-8-sig").strip()
    except OSError:
        pass

# Alleen het adres van de site, zonder pagina erachter: 'https://site.nl/app/' -> 'https://site.nl'
SERVER_URL = re.sub(r"/+(app|login|download)?/*$", "", (SERVER_URL or "").strip())

# Sleutel van je profiel (Printkosten -> Account -> api_key.txt), naast dit script.
try:
    API_KEY = (Path(__file__).resolve().parent / "api_key.txt").read_text(encoding="utf-8-sig").strip()
except OSError:
    API_KEY = ""


def _headers():
    h = {"Content-Type": "application/json"}
    if API_KEY:
        h["Authorization"] = "Bearer " + API_KEY
    return h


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
    retracted = {}            # tool -> mm teruggetrokken (wordt bij de volgende extrusie terug-
                              # geduwd; dat is geen nieuw verbruik)
    tool = None
    relative_e = True         # Bambu gebruikt standaard M83 (relatief)
    last_e = 0.0

    re_kv_colon = re.compile(r"^;\s*([^:=]+?)\s*:\s*(.*)$")
    re_kv_eq = re.compile(r"^;\s*([^=]+?)\s*=\s*(.*)$")
    re_tool = re.compile(r"^T(\d+)\s*(?:;.*)?$")
    re_e = re.compile(r"\bE(-?\d*\.?\d+)")
    re_xy = re.compile(r"\b[XYIJ]-?\d")
    # Telling zoals Bambu Studio ('Slicing Result'): alleen echte printbewegingen (X/Y + E),
    # geen losse retract/unretract/doorspoel-bewegingen. Model per object, Prime tower apart;
    # 'Purged' = header-totaal - model - tower.
    tower_mm = {}             # tool -> mm in Prime tower
    wissels = []              # (van, naar) per filamentwissel
    flush_mm = {}             # tool -> mm doorgespoeld tussen '; FLUSH_START' en '; FLUSH_END'
    in_flush = False

    # Per object bijhouden (verschillende manieren waarop slicers objecten markeren)
    obj = None                                   # huidig object-id of -naam
    last_obj = None                              # laatst geprinte object
    per_obj = {}                                 # obj -> {tool: mm}
    obj_names = {}                               # obj -> naam (als de G-code die geeft)
    markers = []                                 # voorbeelden voor controle
    re_obj_start = [
        re.compile(r"start printing object, unique label id:\s*(\d+)", re.I),          # Bambu Studio
        re.compile(r"^;\s*printing object\s+(.+?)\s+id:(\d+)\s+copy\s+(\d+)", re.I),  # Prusa-stijl
        re.compile(r"EXCLUDE_OBJECT_START\s+NAME=['\"]?([^'\"\s]+)", re.I),             # Klipper-stijl
        re.compile(r"^;\s*OBJECT_ID:\s*(\d+)", re.I),                                   # Bambu, 1 object
    ]
    # Momenten waarop zeker geen object geprint wordt: laagwissel, filamentwissel (M620 = AMS,
    # inclusief het doorspoelen) en de prime tower. Daarna telt het verbruik als afval tot
    # de volgende objectmarkering.
    re_obj_pause = re.compile(r"^(M620 [SM]|;\s*(CHANGE_LAYER|LAYER_CHANGE|WIPE_TOWER_START|"
                              r"FEATURE:\s*(Prime|Wipe) tower))", re.I)
    # Bambu labelt elk stuk G-code met '; FEATURE: ...'. 'Custom' is de vaste G-code van de
    # printer (o.a. nozzle schoonspuiten); die telt Bambu Studio niet mee in het verbruik.
    re_feature = re.compile(r"^;\s*FEATURE:\s*(.+)$", re.I)
    feature = None
    # Bambu telt de startcode van de printer niet (schoonspuiten, prime line). Custom-G-code
    # ná '; MACHINE_START_GCODE_END' telt wel als model.
    start_klaar = False
    re_obj_stop = re.compile(r"(stop printing object|EXCLUDE_OBJECT_END)", re.I)
    re_obj_define = re.compile(r"EXCLUDE_OBJECT_DEFINE\s+NAME=['\"]?([^'\"\s]+)", re.I)

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue

            low = line.lower()
            if "object" in low and len(markers) < 25 and line[:60] not in markers:
                if not any(line[:30] == m[:30] for m in markers):
                    markers.append(line[:120])
            if "object" in low:
                started = False
                for i, rx in enumerate(re_obj_start):
                    mo = rx.search(line)
                    if mo:
                        if i == 1:
                            obj = f"{mo.group(2)}"
                            obj_names.setdefault(obj, mo.group(1))
                        else:
                            obj = mo.group(1)
                        last_obj = obj
                        started = True
                        break
                if not started and re_obj_stop.search(line):
                    obj = None
                md = re_obj_define.search(line)
                if md:
                    obj_names.setdefault(md.group(1), md.group(1))
            elif obj is not None and re_obj_pause.match(line):
                obj = None

            if line.startswith(";"):
                if "MACHINE_START_GCODE_END" in line.upper():
                    start_klaar = True
                if line.startswith("; FLUSH_START"):
                    in_flush = True
                    continue
                if line.startswith("; FLUSH_END"):
                    in_flush = False
                    continue
                mf = re_feature.match(line)
                if mf:
                    feature = mf.group(1).strip().lower()
                    continue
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
                    if tool is not None and n != tool:
                        wissels.append((tool, n))          # voor 'Purged' uit de flush-tabel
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
                    if in_flush and delta > 0 and tool is not None and start_klaar:
                        flush_mm[tool] = flush_mm.get(tool, 0.0) + delta     # = 'Purged' bij Bambu
                    niet_tellen = feature == "custom" and not start_klaar
                    if delta > 0 and tool is not None and not niet_tellen \
                            and re_xy.search(line.split(";")[0]):
                        if feature and "tower" in feature:
                            tower_mm[tool] = tower_mm.get(tool, 0.0) + delta
                        else:
                            key = obj or last_obj or "_model"
                            d = per_obj.setdefault(key, {})
                            d[tool] = d.get(tool, 0.0) + delta
                    if tool is not None and delta < 0:
                        retracted[tool] = retracted.get(tool, 0.0) - delta
                        continue
                    if tool is not None and delta > 0 and retracted.get(tool):
                        terug = min(retracted[tool], delta)      # unretract: niet meetellen
                        retracted[tool] -= terug
                        delta -= terug
                    if niet_tellen:
                        continue
                    if delta > 0 and tool is not None:
                        extruded_mm[tool] = extruded_mm.get(tool, 0.0) + delta

    objects = {"per_obj": per_obj, "tower": tower_mm, "wissels": wissels, "flush": flush_mm,
               "names": obj_names, "markers": markers,
               "names_from_files": names_from_neighbours(path)}
    return header, config, extruded_mm, objects


def _names_from_model_settings(text):
    """Bambu 3mf model_settings.config:
       <object id="2"> <metadata key="name" value="Steam rune magneet 40mm"/> ...
       <model_instance> <metadata key="object_id" value="2"/> <metadata key="identify_id" value="189"/>"""
    obj_names = {}
    for oid, body in re.findall(r'<object\s+id="(\d+)"[^>]*>(.*?)</object>', text, re.S):
        m = re.search(r'<metadata\s+key="name"\s+value="([^"]*)"', body)
        if m:
            obj_names[oid] = m.group(1)
    out = {}
    for inst in re.findall(r"<model_instance>(.*?)</model_instance>", text, re.S):
        mo = re.search(r'key="object_id"\s+value="(\d+)"', inst)
        mi = re.search(r'key="identify_id"\s+value="(\d+)"', inst)
        if mo and mi and mo.group(1) in obj_names:
            out[mi.group(1)] = obj_names[mo.group(1)]
    return out


def neighbour_files(gcode_path):
    try:
        return sorted(f"{p.name} ({p.stat().st_size} b)" for p in Path(gcode_path).parent.iterdir() if p.is_file())[:40]
    except OSError:
        return []


def _names_from_text(name, text, names):
    """Haal id -> objectnaam uit één configbestand (json/xml/config)."""
    low = name.lower()
    if low.endswith(".json"):
        try:
            def walk(o):
                if isinstance(o, dict):
                    oid = o.get("id", o.get("identify_id"))
                    nm = o.get("name")
                    if oid is not None and isinstance(nm, str) and nm:
                        names.setdefault(str(oid), nm)
                    for v in o.values():
                        walk(v)
                elif isinstance(o, list):
                    for v in o:
                        walk(v)
            walk(json.loads(text))
        except ValueError:
            pass
    if "<model_instance" in text:
        for k, v in _names_from_model_settings(text).items():
            names.setdefault(k, v)
    for oid, nm in re.findall(r'identify_id="(\d+)"[^>]*?name="([^"]+)"', text):
        names.setdefault(oid, nm)
    for nm, oid in re.findall(r'name="([^"]+)"[^>]*?identify_id="(\d+)"', text):
        names.setdefault(oid, nm)


def names_from_file(p):
    """id -> objectnaam uit één .3mf (zip) of configbestand."""
    import zipfile
    names = {}
    try:
        if p.suffix.lower() == ".3mf":
            if p.stat().st_size > 300_000_000:
                return names
            with zipfile.ZipFile(p) as z:
                for m in z.namelist():
                    ml = m.lower()
                    if ml.endswith(("model_settings.config", "slice_info.config")) or \
                       (ml.startswith("metadata/plate_") and ml.endswith(".json")):
                        _names_from_text(m, z.read(m).decode("utf-8", "replace"), names)
        elif p.stat().st_size <= 20_000_000:
            _names_from_text(p.name, p.read_text(encoding="utf-8", errors="replace"), names)
    except (OSError, zipfile.BadZipFile, KeyError):
        pass
    return names


def names_from_neighbours(gcode_path):
    """Zoek objectnamen (label-id -> naam) naast de tijdelijke G-code. Bambu Studio zet
    daar o.a. .3mf-bestanden (zip) met Metadata/model_settings.config en slice_info.config."""
    names = {}
    folder = Path(gcode_path).parent
    files = []
    for d in (folder, folder.parent):
        try:
            files += [p for p in d.iterdir() if p.is_file() and p.suffix.lower()
                      in (".json", ".config", ".xml", ".3mf")]
        except OSError:
            pass
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)       # nieuwste eerst
    for p in files[:30]:
        for k, v in names_from_file(p).items():
            names.setdefault(k, v)
    return names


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
    t = re.sub(r"\s*-?\s*Bambu\s?Studio\s*-?\s*", " ", t, flags=re.I)
    t = t.strip(" *-")
    if t.lower() in ("untitled", "naamloos", "nieuw project"):
        return None
    for ext in (".gcode.3mf", ".3mf"):
        if t.lower().endswith(ext):
            t = t[: -len(ext)]
    return t.strip() or None


def project_name(gcode_path):
    """Projectnaam. Bambu Studio geeft het script alleen een tijdelijke naam
    (bijv. '.40520.2.gcode'), dus we lezen de titel van het Bambu Studio-venster."""
    name = _clean_title(_bambu_window_title())
    if name:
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


def build_record(gcode_path, header, config, extruded_mm, objects=None):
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

    # Bambu zet het verbruik per gebruikt filament in de header, in de volgorde van
    # '; filament: 1,3', bijv. '; total filament weight [g] : 5.69,0.66'
    def per_slot(key):
        vals = [to_float(x) for x in split_list(h(key))] if h(key) else []
        if not vals or not used_slots or len(vals) != len(used_slots):
            return {}
        return {slot: v for slot, v in zip(used_slots, vals) if v is not None}

    hdr_g, hdr_mm = per_slot("total filament weight [g]"), per_slot("total filament length [mm]")
    if not any(used_g) and hdr_g:
        used_g = [hdr_g.get(i) for i in range(max(hdr_g) + 1)]
    if not any(used_mm) and hdr_mm:
        used_mm = [hdr_mm.get(i) for i in range(max(hdr_mm) + 1)]
    if not used_slots:
        used_slots = sorted(extruded_mm) or sorted(i for i, g in enumerate(used_g) if g)

    def at(lst, i):
        return lst[i] if i < len(lst) else None

    filaments = []
    exact_g = {}                              # slot -> gram, niet afgerond
    for i in sorted(set(used_slots) | set(extruded_mm)):
        dens = at(densities, i) or 1.24
        diam = at(diameters, i) or 1.75
        mm = at(used_mm, i) or extruded_mm.get(i)
        g = at(used_g, i)
        source = "slicer"
        if i in hdr_mm:                       # lengte staat preciezer in de header dan gewicht
            g = (hdr_mm[i] / 10.0) * math.pi * (diam / 20.0) ** 2 * dens
        exact_g[i] = g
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

    total_g = to_float(h("total filament weight [g]")) if len(hdr_g) <= 1 else round(sum(hdr_g.values()), 2)

    def raw_g(i, mm):                     # mm filament -> gram, met dichtheid uit het profiel
        return (mm / 10.0) * math.pi * ((at(diameters, i) or 1.75) / 20.0) ** 2 * (at(densities, i) or 1.24)

    if total_g is None and filaments:
        total_g = round(sum(f["gram"] or 0 for f in filaments), 2)

    total_len = to_float(h("total filament length [mm]")) if len(hdr_mm) <= 1 else sum(hdr_mm.values())

    # ---- verbruik per object, zoals Bambu Studio het toont (Model / Purged / Tower)
    fil_by_slot = {f["slot"] - 1: f for f in filaments}

    def row(i, g, **extra):
        f = fil_by_slot.get(i, {})
        return {"slot": i + 1, "type": f.get("type"), "kleur": f.get("kleur"),
                "profiel": f.get("profiel"), "gram": round(g, 3), **extra}   # pas bij tonen afronden

    objecten, overig, verbruik = [], [], {}
    if objects and objects.get("per_obj"):
        per_obj = {k: dict(v) for k, v in objects["per_obj"].items()}
        losse = per_obj.pop("_model", {})              # model vóór het eerste object (bijv. skirt)
        if per_obj and losse:
            eerste = max(per_obj, key=lambda k: sum(per_obj[k].values()))
            for i, mm in losse.items():
                per_obj[eerste][i] = per_obj[eerste].get(i, 0.0) + mm
        names = {**objects.get("names_from_files", {}), **objects.get("names", {})}
        model_g = {}
        for key, tools in per_obj.items():
            rows = []
            for i, mm in sorted(tools.items()):
                g = raw_g(i, mm)
                model_g[i] = model_g.get(i, 0.0) + g
                if g >= 0.005:
                    rows.append(row(i, g))
            if not rows:
                continue
            naam = names.get(str(key)) or f"Object {key}"
            for ext in (".stl", ".3mf", ".obj", ".step", ".stp"):
                if naam.lower().endswith(ext):
                    naam = naam[: -len(ext)]
            objecten.append({"id": str(key), "naam": naam, "filamenten": rows,
                             "gram": round(sum(r["gram"] for r in rows), 2)})
        objecten.sort(key=lambda o: -o["gram"])

        # Afval per filament, zoals 'Slicing Result' in Bambu Studio:
        #   Tower  = printbewegingen in de Prime tower
        #   Purged = doorspoelen tussen '; FLUSH_START' en '; FLUSH_END'
        #   Model  = totaal (header) - purged - tower
        tower = {i: raw_g(i, mm) for i, mm in (objects.get("tower") or {}).items()}
        slots = sorted(set(fil_by_slot) | set(model_g) | set(tower))
        totaal = {}
        for i in slots:
            tot = exact_g.get(i)
            totaal[i] = tot if tot is not None else raw_g(i, extruded_mm.get(i, 0.0))
        # Purged zoals Bambu Studio: wat tussen '; FLUSH_START' en '; FLUSH_END' gespoten wordt
        # (getoetst: 2 wissels x 43,6 mm = 0,28 g = 'Purged' in Slicing Result).
        flush = None
        if objects.get("flush"):
            flush = {i: raw_g(i, mm) for i, mm in objects["flush"].items()}
            if any(flush.get(i, 0.0) + tower.get(i, 0.0) > totaal[i] + 0.02 for i in slots):
                flush = None                                   # past niet: rest-methode
        purged_bron = "FLUSH_START/END" if flush is not None else "rest (totaal - model - tower)"
        if flush is not None:
            # model per filament = totaal - purged - tower; objecten naar verhouding bijstellen
            for i in slots:
                doel = max(0.0, totaal[i] - flush.get(i, 0.0) - tower.get(i, 0.0))
                if model_g.get(i, 0.0) > 0:
                    f = doel / model_g[i]
                    for o in objecten:
                        for r in o["filamenten"]:
                            if r["slot"] == i + 1:
                                r["gram"] = round(r["gram"] * f, 3)
                model_g[i] = doel
            for o in objecten:
                o["gram"] = round(sum(r["gram"] for r in o["filamenten"]), 2)
        for i in slots:
            tot = totaal[i]
            m, t = model_g.get(i, 0.0), tower.get(i, 0.0)
            purge = flush.get(i, 0.0) if flush is not None else max(0.0, tot - m - t)
            verbruik[str(i + 1)] = {"model": round(m, 2), "purged": round(purge, 2),
                                    "tower": round(t, 2), "totaal": round(tot, 2)}
            if purge + t >= 0.005:
                overig.append(row(i, purge + t, purged=round(purge, 3), tower=round(t, 3)))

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
        "verbruik_per_filament": verbruik,     # zoals Bambu: model / purged / tower / totaal
        "purged_bron": purged_bron if objecten else None,
        "totaal_meter": round(total_len / 1000.0, 3) if total_len else None,
        "totaal_cm3": to_float(h("total filament volume [cm^3]")),
        "filamenten": filaments,
        "objecten": objecten,                  # verbruik per object op de plaat
        "overig": overig,                      # purge, prime tower e.d. (niet aan één object)
        "object_markers": (objects or {}).get("markers", [])[:10],   # ter controle
        "bestanden_naast_gcode": neighbour_files(gcode_path) if objecten and any(
            o["naam"].startswith("Object ") for o in objecten) else None,
    }


# ---------------------------------------------------------------- server

def _post(record):
    req = urllib.request.Request(
        SERVER_URL.rstrip("/") + "/api/slices",
        data=json.dumps(record).encode("utf-8"),
        headers=_headers(), method="POST")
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
            if getattr(e, "code", None) in (401, 403):
                try:
                    server_zegt = json.loads(e.read().decode("utf-8")).get("error", "")
                except Exception:
                    server_zegt = ""
                reden = (f"geweigerd ({e.code}): {server_zegt or 'de sleutel ontbreekt of klopt niet.'} "
                         f"api_key.txt {'gevonden' if API_KEY else 'NIET gevonden'} naast het script. "
                         "De slices in _wachtrij worden verstuurd zodra dit klopt.")
            else:
                reden = f"server niet bereikbaar ({SERVER_URL}): {e}"
            with open(out_dir / "export_errors.log", "a", encoding="utf-8") as f:
                f.write(f"--- {datetime.now().isoformat()} {reden}\n")
            break


# ---------------------------------------------------------------- namen nasturen
#
# Bambu Studio schrijft de objectnamen (slice_info.config met identify_id + naam) pas
# naar schijf als je op Print/Verzenden of "Export plate sliced file" drukt, dus NA dit
# script. Ontbreken de namen, dan start er een stil achtergrondproces dat maximaal
# WACHT_UREN wacht op zo'n .3mf met dezelfde object-nummers en de namen dan nastuurt.

WACHT_UREN = 6


def _open_file(out_dir):
    return out_dir / "_namen_open.json"


def _load_open(out_dir):
    try:
        return json.loads(_open_file(out_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save_open(out_dir, items):
    _open_file(out_dir).write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")


def recent_projects():
    """Paden van recente projecten uit %APPDATA%\\BambuStudio\\BambuStudio.conf.
    Na Ctrl+S staat daarin het .3mf-project, met objectnummers en -namen."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return []
    out = []
    for conf in (Path(appdata) / "BambuStudio" / "BambuStudio.conf",):
        try:
            text = conf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in re.findall(r'"([^"\r\n]+?\.3mf)"', text, re.I):
            p = Path(m.replace("\\\\", "\\"))
            if p not in out:
                out.append(p)
    return out[:20]


def _watch_dirs(gcode_path):
    dirs = []
    tmp = os.environ.get("TEMP") or os.environ.get("TMP")
    if tmp:
        dirs.append((Path(tmp) / "bamboo_model", True))
    for p in Path(gcode_path).parents:
        if p.name.lower() == "bamboo_model":
            dirs.append((p, True))
            break
    home = Path.home()
    for sub in ("Desktop", "Downloads", "Documents", "Bureaublad", "OneDrive/Desktop", "OneDrive/Documents"):
        dirs.append((home / sub, False))
    return dirs


def start_name_watcher(out_dir, slice_file, record):
    ids = [o["id"] for o in record.get("objecten", []) if o["naam"].startswith("Object ")]
    if not ids:
        return
    items = [i for i in _load_open(out_dir) if i.get("slice") != str(slice_file)]
    items.append({"slice": str(slice_file), "ids": [o["id"] for o in record["objecten"]],
                  "gcode": record.get("gcode_bestand"), "sinds": time.time()})
    _save_open(out_dir, items)
    beat = out_dir / "_namen_wachter.alive"
    if beat.exists() and time.time() - beat.stat().st_mtime < 30:
        return                                      # wachter draait al
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    exe = pyw if pyw.exists() else exe
    import subprocess
    cmd = [str(exe), str(Path(__file__).resolve()), "--wacht-namen", "--out", str(out_dir)]
    io = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if os.name != "nt":
        subprocess.Popen(cmd, start_new_session=True, **io)
        return
    base = 0x00000008 | 0x00000200 | 0x08000000      # DETACHED | NEW_GROUP | NO_WINDOW
    try:
        # BREAKAWAY: los van Bambu Studio, zodat het proces niet mee wordt afgesloten
        subprocess.Popen(cmd, creationflags=base | 0x01000000, **io)
        _log(out_dir, "wachter gestart (los van Bambu Studio)")
    except OSError:
        subprocess.Popen(cmd, creationflags=base, **io)
        _log(out_dir, "wachter gestart (losmaken van Bambu Studio niet toegestaan)")


def _log(out_dir, msg):
    line = f"{datetime.now().isoformat(timespec='seconds')}  {msg}"
    try:
        print(line)
    except Exception:
        pass
    try:
        with open(out_dir / "namen_wachter.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _post_names(namen):
    if not SERVER_URL:
        return True
    req = urllib.request.Request(
        SERVER_URL.rstrip("/") + "/api/slices/namen",
        data=json.dumps({"namen": namen}).encode("utf-8"),
        headers=_headers(), method="POST")
    with urllib.request.urlopen(req, timeout=4) as r:
        return r.status == 200


def name_watcher(out_dir):
    beat = out_dir / "_namen_wachter.alive"
    cache = {}                                       # (pad, mtime) -> namen
    _log(out_dir, f"wachter actief (pid {os.getpid()}), open: {len(_load_open(out_dir))}")
    fouten = {}
    while True:
        beat.write_text(str(os.getpid()))
        items = [i for i in _load_open(out_dir) if time.time() - i.get("sinds", 0) < WACHT_UREN * 3600]
        if not items:
            break
        dirs = {}
        for it in items:
            for d, rec in _watch_dirs(it.get("gcode") or ""):
                dirs[str(d)] = (d, rec)
        oldest = min(i["sinds"] for i in items) - 60
        files = []
        for d, rec in dirs.values():
            try:
                it_ = d.rglob("*.3mf") if rec else d.glob("*.3mf")
                files += [p for p in it_ if p.stat().st_mtime >= oldest]
            except OSError:
                pass
        for p in recent_projects():                  # opgeslagen projecten (Ctrl+S)
            try:
                if p.is_file() and p.stat().st_mtime >= oldest and p not in files:
                    files.append(p)
            except OSError:
                pass
        found = {}
        for p in files:
            try:
                key = (str(p), p.stat().st_mtime)
            except OSError:
                continue
            if key not in cache:
                cache[key] = names_from_file(p)
            found[key] = cache[key]
        done = []
        for it in items:
            for (path, mtime), namen in found.items():
                if mtime < it["sinds"] - 60 or not namen or not all(i in namen for i in it["ids"]):
                    continue
                sub = {i: namen[i] for i in it["ids"]}
                try:
                    sf = Path(it["slice"])
                    rec = json.loads(sf.read_text(encoding="utf-8"))
                    for o in rec.get("objecten", []):
                        if o["id"] in sub and o["naam"].startswith("Object "):
                            o["naam"] = sub[o["id"]]
                    rec["namen_uit"] = path
                    sf.write_text(json.dumps(rec, indent=2, ensure_ascii=False), encoding="utf-8")
                except (OSError, ValueError):
                    pass
                try:
                    if _post_names(sub):
                        done.append(it["slice"])
                        _log(out_dir, f"namen verstuurd uit {path}: {sub}")
                except Exception as e:               # server uit: volgende ronde opnieuw
                    if fouten.get(it["slice"]) != str(e):
                        fouten[it["slice"]] = str(e)
                        _log(out_dir, f"namen gevonden in {path}, versturen mislukt "
                                      f"({SERVER_URL}/api/slices/namen): {e}")
                break
        # opnieuw inlezen: er kan intussen een nieuwe slice bij gekomen zijn
        cur = _load_open(out_dir)
        _save_open(out_dir, [i for i in cur if i["slice"] not in done
                             and time.time() - i.get("sinds", 0) < WACHT_UREN * 3600])
        time.sleep(5)
    _log(out_dir, "wachter klaar, niets meer open")
    try:
        beat.unlink()
    except OSError:
        pass


# ---------------------------------------------------------------- zelf bijwerken
#
# Na elke slice: vraag de server welke versie van dit script daar staat (sha256). Is die
# anders, download hem, controleer hem en vervang dit bestand. De nieuwe versie draait
# vanaf de volgende slice. De vorige versie blijft bewaard als bambu_export.py.bak.

def self_update(out_dir):
    if not SERVER_URL:
        return
    import hashlib
    eigen = Path(__file__).resolve()
    try:
        with urllib.request.urlopen(SERVER_URL.rstrip("/") + "/api/script", timeout=3) as r:
            info = json.loads(r.read().decode("utf-8"))
        nieuw_sha = info.get("sha256")
        if not nieuw_sha or nieuw_sha == hashlib.sha256(eigen.read_bytes()).hexdigest():
            return                                             # al up-to-date
        with urllib.request.urlopen(SERVER_URL.rstrip("/") + "/download/bambu_export.py", timeout=10) as r:
            data = r.read()
        if hashlib.sha256(data).hexdigest() != nieuw_sha:
            raise ValueError("download onvolledig (sha256 klopt niet)")
        tekst = data.decode("utf-8")
        compile(tekst, str(eigen), "exec")                     # moet geldige Python zijn
        if "def main(" not in tekst or "def self_update(" not in tekst:
            raise ValueError("download is geen bambu_export.py")
        tmp = eigen.with_suffix(".py.nieuw")
        tmp.write_bytes(data)
        bak = eigen.with_suffix(".py.bak")
        try:
            bak.write_bytes(eigen.read_bytes())
        except OSError:
            pass
        os.replace(tmp, eigen)
        with open(out_dir / "update.log", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat(timespec='seconds')}  bijgewerkt naar "
                    f"{nieuw_sha[:12]} (server-versie {info.get('versie')})\n")
    except Exception as e:
        try:
            with open(out_dir / "update.log", "a", encoding="utf-8") as f:
                f.write(f"{datetime.now().isoformat(timespec='seconds')}  bijwerken mislukt: {e}\n")
        except OSError:
            pass


# ---------------------------------------------------------------- main

def main(argv):
    args = list(argv[1:])
    out_dir = DEFAULT_OUT
    if "--out" in args:
        i = args.index("--out")
        out_dir = Path(args[i + 1])
        del args[i:i + 2]
    if "--wacht-namen" in args:
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            name_watcher(out_dir)
        except Exception:
            with open(out_dir / "export_errors.log", "a", encoding="utf-8") as f:
                f.write(f"--- {datetime.now().isoformat()} naamwachter\n{traceback.format_exc()}\n")
        return 0
    if not args:
        print("Gebruik: bambu_export.py [--out MAP] <gcode-bestand>")
        return 0
    gcode_path = Path(args[-1])           # slicer zet het G-code pad altijd als laatste

    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        header, config, extruded, objects = parse_gcode(gcode_path)
        record = build_record(gcode_path, header, config, extruded, objects)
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
        start_name_watcher(out_dir, out_file, record)
    except Exception:
        with open(out_dir / "export_errors.log", "a", encoding="utf-8") as f:
            f.write(f"--- {datetime.now().isoformat()} {gcode_path}\n{traceback.format_exc()}\n")
    try:
        self_update(out_dir)                  # na de slice, zodat die nooit wacht op een update
    except Exception:
        with open(out_dir / "export_errors.log", "a", encoding="utf-8") as f:
            f.write(f"--- {datetime.now().isoformat()} {gcode_path}\n{traceback.format_exc()}\n")
    return 0                               # nooit het slicen blokkeren


if __name__ == "__main__":
    sys.exit(main(sys.argv))
