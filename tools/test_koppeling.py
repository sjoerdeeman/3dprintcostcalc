#!/usr/bin/env python3
"""
test_koppeling.py - controleert of bambu_export.py slices naar Printkosten kan sturen.

Gebruik: zet dit bestand in dezelfde map als bambu_export.py en start het met Python.
Het verandert niets en verstuurt geen slices; het controleert alleen.
"""
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

MAP = Path(__file__).resolve().parent


def lees(naam):
    p = MAP / naam
    try:
        return p.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return None


def main():
    print("Map:", MAP)
    bestanden = sorted(p.name for p in MAP.iterdir() if p.is_file())
    print("Bestanden:", ", ".join(bestanden))

    script = lees("bambu_export.py")
    print("\n1. bambu_export.py:", "gevonden" if script else "NIET gevonden")
    if script:
        print("   stuurt de sleutel mee:", "JA" if "api_key.txt" in script else
              "NEE (oude versie: download hem opnieuw via de downloadpagina)")

    url = lees("server_url.txt")
    print("\n2. server_url.txt:", repr(url) if url else "NIET gevonden")
    if url:
        url = re.sub(r"/+(app|login|download)?/*$", "", url)
        print("   adres dat gebruikt wordt:", url)

    sleutel = lees("api_key.txt")
    verkeerd = [b for b in bestanden if b.lower().startswith("api_key") and b != "api_key.txt"]
    print("\n3. api_key.txt:", f"gevonden ({len(sleutel)} tekens)" if sleutel else "NIET gevonden")
    if verkeerd:
        print("   LET OP: verkeerde naam gevonden:", ", ".join(verkeerd), "-> hernoem naar api_key.txt")

    if not url:
        return
    print("\n4. Server bereikbaar?")
    try:
        with urllib.request.urlopen(url + "/api/script", timeout=10) as r:
            print("   ja, versie", json.loads(r.read().decode()).get("versie"))
    except Exception as e:
        print("   NEE:", e)
        return

    print("\n5. Accepteert de server de sleutel?")
    req = urllib.request.Request(url + "/api/koppeling",
                                 headers={"Authorization": "Bearer " + sleutel} if sleutel else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            j = json.loads(r.read().decode())
            print(f"   JA: profiel '{j.get('profiel')}' van {j.get('account')}")
            if j.get("waarschuwing"):
                print("   LET OP:", j["waarschuwing"])
            print("\nAlles in orde. Slice en druk op Ctrl+S; de wachtrij wordt dan ook verstuurd.")
    except urllib.error.HTTPError as e:
        try:
            print(f"   NEE ({e.code}):", json.loads(e.read().decode()).get("error"))
        except Exception:
            print(f"   NEE ({e.code}): server is nog een oude versie? Werk de app op TrueNAS bij (Edit -> Save).")
    except Exception as e:
        print("   NEE:", e)


if __name__ == "__main__":
    main()
