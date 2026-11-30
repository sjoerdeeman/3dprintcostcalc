#!/usr/bin/env python3
"""
diagnose_names.py - zoekt uit waarom objectnamen niet gevonden worden.

Gebruik (Opdrachtprompt), terwijl Bambu Studio nog open staat na het slicen:
  "C:\\Users\\S_eem\\AppData\\Local\\Programs\\Python\\Python312\\python.exe" diagnose_names.py

Schrijft alles naar PrintLog\\diagnose.txt en laat het ook op het scherm zien.
"""
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path

BAMBU_DIR = Path(r"C:\Users\S_eem\Documents\Own custom software\Bambulab")
PRINTLOG = BAMBU_DIR / "PrintLog"
out_lines = []


def say(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    out_lines.append(s)


def interesting(text, limit=40):
    hits = []
    for line in text.splitlines():
        if re.search(r'identify_id|key="name"|<object\b|name="', line):
            hits.append(line.strip()[:200])
            if len(hits) >= limit:
                break
    return hits


def show_file(p):
    try:
        st = p.stat()
    except OSError:
        return
    say(f"\n== {p}  ({st.st_size} b, {time.strftime('%H:%M:%S', time.localtime(st.st_mtime))})")
    try:
        if p.suffix.lower() == ".3mf":
            with zipfile.ZipFile(p) as z:
                names = z.namelist()
                say("   zip-inhoud:", ", ".join(names[:40]))
                for m in names:
                    if m.lower().endswith((".config", ".json")) and "metadata" in m.lower():
                        hits = interesting(z.read(m).decode("utf-8", "replace"))
                        if hits:
                            say(f"   -- {m}")
                            for h in hits:
                                say("     ", h)
        elif st.st_size < 20_000_000:
            hits = interesting(p.read_text(encoding="utf-8", errors="replace"))
            for h in hits:
                say("     ", h)
    except Exception as e:
        say("   fout bij lezen:", e)


def main():
    # 1. Is het lokale script de nieuwe versie?
    script = BAMBU_DIR / "bambu_export.py"
    if script.exists():
        txt = script.read_text(encoding="utf-8", errors="replace")
        say("bambu_export.py leest zips:", "JA" if "zipfile.ZipFile" in txt else "NEE (oude versie!)")
        m = re.search(r'^SERVER_URL\s*=\s*"([^"]*)"', txt, re.M)
        say("SERVER_URL in script:", m.group(1) if m else "?")
    else:
        say("bambu_export.py niet gevonden in", BAMBU_DIR)

    # 2. Nieuwste slice.json
    slices = sorted(PRINTLOG.glob("*/slice.json"), key=lambda p: p.stat().st_mtime)
    gcode_dir = None
    if slices:
        rec = json.loads(slices[-1].read_text(encoding="utf-8"))
        say("\nNieuwste slice:", slices[-1])
        say("gcode_bestand:", rec.get("gcode_bestand"))
        say("venstertitel:", rec.get("venstertitel"))
        say("object-id's:", [o.get("id") for o in rec.get("objecten", [])])
        say("object_markers:", rec.get("object_markers"))
        say("bestanden_naast_gcode:", rec.get("bestanden_naast_gcode"))
        if rec.get("gcode_bestand"):
            gcode_dir = Path(rec["gcode_bestand"]).parent
        say("overig (afval):", rec.get("overig"))
        say("filamenten:", [(f.get("slot"), f.get("kleur"), f.get("gram"), f.get("bron_verbruik"))
                            for f in rec.get("filamenten", [])])
        # Wat staat er in de G-code zelf? (objectmarkeringen en filamentwissels)
        g = Path(rec.get("gcode_bestand") or "")
        if g.is_file():
            groepen = {"objectmarkering": re.compile(r"object|label", re.I),
                       "toolwissel (T..)": re.compile(r"^T\d+"),
                       "M620/M621": re.compile(r"^M62[01]")}
            hits = {k: [] for k in groepen}
            aantal = {k: 0 for k in groepen}
            with open(g, encoding="utf-8", errors="replace") as f:
                for n, line in enumerate(f, 1):
                    line = line.strip()
                    if line.startswith("; ") and "=" in line:
                        continue                     # config-regels overslaan
                    for k, rx in groepen.items():
                        if rx.search(line):
                            aantal[k] += 1
                            if len(hits[k]) < 6:
                                hits[k].append(f"{n}: {line[:120]}")
            for k in groepen:
                say(f"\nG-code {k}: {aantal[k]}x")
                for h in hits[k]:
                    say("     ", h)
        else:
            say("G-code bestaat niet meer:", g)
    else:
        say("Geen slice.json gevonden in", PRINTLOG)

    # 3. Alles wat Bambu in de temp-map heeft staan
    roots = []
    if gcode_dir:
        roots += [gcode_dir, gcode_dir.parent]
    tmp = Path(os.environ.get("TEMP", ""))
    roots.append(tmp / "bamboo_model")
    seen = set()
    files = []
    for r in roots:
        if not r.exists():
            say("\n(map bestaat niet):", r)
            continue
        say("\nMap:", r)
        for p in r.rglob("*"):
            if p.is_file() and p not in seen and p.suffix.lower() in (".3mf", ".config", ".json", ".xml", ".model"):
                seen.add(p)
                files.append(p)
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for p in files[:25]:
        if p.suffix.lower() == ".model":
            say(f"\n== {p}  (.model, {p.stat().st_size} b)")
            continue
        show_file(p)

    # 4. Recente projecten volgens Bambu Studio (na Ctrl+S)
    conf = Path(os.environ.get("APPDATA", "")) / "BambuStudio" / "BambuStudio.conf"
    say("\nBambuStudio.conf:", conf, "bestaat" if conf.exists() else "BESTAAT NIET")
    if conf.exists():
        text = conf.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            if ".3mf" in line.lower() or "recent" in line.lower():
                say("   ", line.strip()[:200])
        for m in re.findall(r'"([^"\r\n]+?\.3mf)"', text, re.I)[:3]:
            p = Path(m.replace("\\\\", "\\"))
            if p.is_file():
                show_file(p)

    PRINTLOG.mkdir(parents=True, exist_ok=True)
    (PRINTLOG / "diagnose.txt").write_text("\n".join(out_lines), encoding="utf-8")
    print(f"\nOpgeslagen in {PRINTLOG / 'diagnose.txt'}")


if __name__ == "__main__":
    main()
