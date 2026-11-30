#!/usr/bin/env python3
"""
gcode_breakdown.py - laat zien waar het filament in een G-code naartoe gaat.

Telt per onderdeel (FEATURE-label van Bambu Studio, filamentwissel, startcode) en per
filament hoeveel mm en gram er geëxtrudeerd wordt. Bedoeld om te vergelijken met het
venster 'Slicing Result' van Bambu Studio (Model / Purged / Tower).

Gebruik:
  python gcode_breakdown.py                 -> neemt de G-code van de nieuwste slice in PrintLog
  python gcode_breakdown.py <bestand.gcode>
"""
import json
import math
import re
import sys
from pathlib import Path

PRINTLOG = Path(r"C:\Users\S_eem\Documents\Own custom software\Bambulab\PrintLog")


def main():
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    else:
        slices = sorted(PRINTLOG.glob("*/slice.json"), key=lambda p: p.stat().st_mtime)
        if not slices:
            print("Geen slice.json gevonden in", PRINTLOG)
            return
        path = Path(json.loads(slices[-1].read_text(encoding="utf-8"))["gcode_bestand"])
    if not path.is_file():
        print("G-code bestaat niet (meer):", path, "- slice opnieuw en laat Bambu Studio open.")
        return
    print("G-code:", path)

    dens, diam = {}, {}
    re_e = re.compile(r"\bE(-?\d*\.?\d+)")
    tool, relative, last_e = None, True, 0.0
    deel = "startcode"                       # waar we nu zijn
    in_wissel = False
    plus, min_, netto = {}, {}, {}           # (deel, tool) -> mm
    header_regels = []
    in_config = False
    layer_seen = False
    start_klaar = False

    with open(path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            if line.startswith(";"):
                if "CONFIG_BLOCK_START" in line:
                    in_config = True
                elif "CONFIG_BLOCK_END" in line:
                    in_config = False
                elif in_config:
                    m = re.match(r";\s*filament_(density|diameter)\s*=\s*(.*)", line)
                    if m:
                        vals = [float(x) for x in re.split(r"[;,]", m.group(2)) if x.strip()]
                        (dens if m.group(1) == "density" else diam).update(enumerate(vals))
                elif re.search(r"filament|weight|used", line, re.I) and len(header_regels) < 15 \
                        and "=" not in line:
                    header_regels.append(line[:150])
                if re.match(r";\s*(CHANGE_LAYER|LAYER_CHANGE)", line):
                    layer_seen = True
                if "MACHINE_START_GCODE_END" in line.upper():
                    start_klaar = True
                m = re.match(r";\s*FEATURE:\s*(.+)", line)
                if m and not in_wissel:
                    deel = "FEATURE " + m.group(1).strip()
                    if deel == "FEATURE Custom":
                        deel += " (tijdens print)" if start_klaar else " (startcode)"
                if re.match(r";\s*(MACHINE_END|EXECUTABLE_BLOCK_END)", line, re.I):
                    deel = "eindcode"
                continue
            if line.startswith("M83"):
                relative = True
                continue
            if line.startswith("M82"):
                relative = False
                continue
            if re.match(r"^M620 S\d+A", line) and layer_seen:
                in_wissel = True
                deel = "filamentwissel (M620..M621)"
                continue
            if re.match(r"^M621 S\d+A", line) and in_wissel:
                in_wissel = False
                deel = "na wissel, vóór volgende FEATURE"
                continue
            mt = re.match(r"^T(\d+)\s*(;.*)?$", line)
            if mt:
                if int(mt.group(1)) < 64:
                    tool = int(mt.group(1))
                continue
            if line.startswith("G92"):
                me = re_e.search(line)
                if me:
                    last_e = float(me.group(1))
                continue
            if line.startswith(("G0 ", "G1 ", "G2 ", "G3 ")):
                me = re_e.search(line.split(";")[0])
                if not me:
                    continue
                e = float(me.group(1))
                d = e if relative else e - last_e
                if not relative:
                    last_e = e
                key = (deel, tool)
                if d > 0:
                    plus[key] = plus.get(key, 0) + d
                else:
                    min_[key] = min_.get(key, 0) - d
                netto[key] = netto.get(key, 0) + d

    def g(t, mm):
        if t is None:
            return 0.0
        return mm / 10 * math.pi * (diam.get(t, 1.75) / 20) ** 2 * dens.get(t, 1.24)

    print("\nHeaderregels over filament:")
    for h in header_regels:
        print("   ", h)
    print(f"\n{'onderdeel':45} {'slot':>4} {'+mm':>9} {'-mm':>8} {'netto mm':>9} {'netto g':>8}")
    tot = {}
    for key in sorted(plus.keys() | min_.keys(), key=lambda k: (str(k[0]), k[1] if k[1] is not None else -1)):
        d, t = key
        n = netto.get(key, 0)
        slot = "-" if t is None else str(t + 1)
        print(f"{d[:45]:45} {slot:>4} {plus.get(key, 0):9.1f} {min_.get(key, 0):8.1f} {n:9.1f} {g(t, n):8.2f}")
        tot[t] = tot.get(t, 0) + n
    print("\nTotaal netto per filament:")
    for t, n in sorted(tot.items(), key=lambda x: -1 if x[0] is None else x[0]):
        print(f"   slot {'-' if t is None else t + 1}: {n / 1000:.2f} m = {g(t, n):.2f} g")
    print("Dichtheid:", dens, " diameter:", diam)

    # Zelfde telling als bambu_export.py (staat in dezelfde map), naast 'Slicing Result' leggen
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import bambu_export as be
        h, c, e, o = be.parse_gcode(path)
        rec = be.build_record(path, h, c, e, o)
        print("\nZoals de site het telt (vergelijk met 'Slicing Result' in Bambu Studio):")
        print(f"   {'filament':>8} {'Model':>8} {'Purged':>8} {'Tower':>8} {'Total':>8}")
        tot = [0.0] * 4
        for slot, v in rec.get("verbruik_per_filament", {}).items():
            vals = [v["model"], v["purged"], v["tower"], v["totaal"]]
            tot = [a + b for a, b in zip(tot, vals)]
            print(f"   {slot:>8} " + " ".join(f"{x:7.2f}g" for x in vals))
        print(f"   {'Total':>8} " + " ".join(f"{x:7.2f}g" for x in tot))
        print("   Purged berekend via:", rec.get("purged_bron"), "| wissels:",
              [f"{a + 1}->{b + 1}" for a, b in o.get("wissels", [])])
        print("   flush_volumes_matrix:", c.get("flush_volumes_matrix"), "| flush_multiplier:",
              c.get("flush_multiplier"))
        for ob in rec.get("objecten", []):
            print(f"   object: {ob['naam']}  {ob['gram']} g")
    except Exception as ex:
        print("\n(bambu_export.py niet gevonden of fout:", ex, ")")


def dump_wissel(path, out):
    """Schrijf de G-code rond de eerste kleurwissel tijdens het printen naar een bestand,
    plus welke commentaar-markeringen er in de G-code voorkomen (bijv. FLUSH_START)."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    tags = {}
    for l in lines:
        m = re.match(r"^;\s*([A-Z][A-Z0-9_]{3,})\b", l.strip())
        if m and "=" not in l:
            tags[m.group(1)] = tags.get(m.group(1), 0) + 1
    start = next((i for i, l in enumerate(lines) if "MACHINE_START_GCODE_END" in l.upper()), 0)
    m620 = [i for i, l in enumerate(lines) if re.match(r"^M620 S\d+A", l.strip()) and i > start]
    res = ["Markeringen in de G-code (aantal):"]
    res += [f"   {k}: {v}" for k, v in sorted(tags.items())]
    if m620:
        a = m620[0]
        b = next((i for i in range(a, len(lines)) if re.match(r"^M621 S\d+A", lines[i].strip())), a + 80)
        res.append(f"\nEerste kleurwissel tijdens het printen (regel {a - 30}..{b + 60}):")
        for i in range(max(0, a - 30), min(len(lines), b + 61)):
            res.append(f"{i + 1:6}: {lines[i]}")
    out.write_text("\n".join(res), encoding="utf-8")
    print(f"\nG-code rond de eerste kleurwissel opgeslagen in: {out}")


if __name__ == "__main__":
    if len(sys.argv) <= 1:
        try:
            s = sorted(PRINTLOG.glob("*/slice.json"), key=lambda p: p.stat().st_mtime)[-1]
            g = Path(json.loads(s.read_text(encoding="utf-8"))["gcode_bestand"])
            if g.is_file():
                dump_wissel(g, PRINTLOG / "wissel.txt")
        except Exception as ex:
            print("(wissel.txt niet gemaakt:", ex, ")")
    main()
