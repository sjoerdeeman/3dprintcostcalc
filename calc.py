"""
calc.py - Rekenlogica voor printkosten (geen GUI, los te testen).

Alle bedragen zijn exclusief btw.
"""

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path

# Officiële kleurnamen van Bambu Lab per filamentsoort en kleurcode (uit Bambu Studio)
try:
    BAMBU_KLEUREN = json.loads((Path(__file__).resolve().parent / "bambu_kleuren.json").read_text(encoding="utf-8"))
except (OSError, ValueError):
    BAMBU_KLEUREN = {}


def bambu_kleurnaam(fil_type, hexcode):
    """('PLA Matte', '#757575') -> 'Nardo Gray', of '' als onbekend."""
    return (BAMBU_KLEUREN.get(fil_type) or {}).get((hexcode or "").upper()[:7], "")


# ------------------------------------------------------------------ invoer

@dataclass
class FilamentUse:
    type: str = "PLA Basic"
    gram: float = 0.0
    kleur: str = ""          # kleurcode uit Bambu Studio, bijv. #757575
    kleur_naam: str = ""     # bijv. "Nardo Gray"
    merk: str = ""           # bijv. "Bambu Lab" (filament_vendor uit de slicer)
    afval: bool = False      # purge / prime tower / prime line


@dataclass
class CalcInput:
    printer_id: str = ""                # welke printer (Instellingen); "" = standaardprinter
    print_min: float = 0.0              # printtijd van de hele plaat
    stuks_per_plaat: int = 1            # aantal stuks óf sets op die plaat
    eenheid: str = "stuk"               # "stuk" of "set"
    onderdelen_per_set: int = 1         # alleen bij eenheid "set"
    filaments: list = field(default_factory=list)   # list[FilamentUse]
    # Toebehoren per stuk/set: [{id, aantal, naam, prijs_stuk}] (naam/prijs_stuk = terugval
    # als het toebehoren later uit Instellingen is verwijderd)
    toebehoren: list = field(default_factory=list)

    # Optioneel: zelf ontworpen. De ontwerptijd is GEEN kostenpost; achteraf
    # wordt de winst gedeeld door de ontwerpuren = verdiend uurtarief.
    zelf_ontworpen: bool = False
    ontwerp_min: float = 0.0
    testprint_min: float = 0.0          # testprints zijn wel kosten (materiaal/stroom/printer)
    testprint_gram: float = 0.0
    testprint_type: str = ""            # leeg = eerste filament
    verwacht_aantal: int = 1            # over hoeveel stuks de testprints verdelen

    foutmarge_pct: float = 0.0

    @staticmethod
    def from_dict(d):
        d = dict(d or {})
        fil = [FilamentUse(**{k: v for k, v in f.items() if k in FilamentUse.__dataclass_fields__})
               for f in d.pop("filaments", [])]
        known = {k: v for k, v in d.items() if k in CalcInput.__dataclass_fields__}
        return CalcInput(filaments=fil, **known)

    def to_dict(self):
        return asdict(self)


PRINTER_VELDEN = ("id", "naam", "prijs", "levensduur_uur", "watt", "gebruik_profiel", "uur_per_week", "jaren")


@dataclass
class Settings:
    # Meerdere printers: lijst van {id, naam, prijs, levensduur_uur, watt, gebruik_profiel,
    # uur_per_week, jaren}. Leeg = de oude losse velden hieronder vormen de enige printer.
    printers: list = field(default_factory=list)
    standaard_printer: str = ""         # id van de printer die bij een calculatie vooraf gekozen is
    # Oude velden (één printer); worden alleen nog gebruikt als 'printers' leeg is
    printer_prijs: float = 500.0
    printer_levensduur_uur: float = 2800.0
    kwh_prijs: float = 0.35
    printer_watt: float = 150.0
    printer_model: str = ""             # bijv. "Bambu Lab P1S" (uit static/printers.json), "" = eigen invoer
    gebruik_profiel: str = ""           # "hobby", "klein", "middel", "eigen" of "" (levensduur zelf ingevuld)
    gebruik_uur_per_week: float = 0.0   # hoeveel uur per week de printer gemiddeld print
    gebruik_jaren: float = 0.0          # in hoeveel jaar de printer terugverdiend moet zijn
    # foutmarge-staffel op gewicht per plaat (gram): (tot en met gram, %)
    foutmarge_staffel: list = field(default_factory=lambda: [[500, 20.0], [1000, 30.0], [999999, 40.0]])
    filament_prijzen: dict = field(default_factory=lambda: {
        "PLA Basic": 23.0, "PLA Matte": 23.0, "PLA Glow": 28.0,
        "PLA Silk+": 26.0, "PLA Translucent": 25.5, "PETG Translucent": 23.0,
    })
    # Toebehoren (magneten, ringen, bouten...): [{id, categorie, naam, afmeting, prijs, per}]
    # 'prijs' geldt voor 'per' stuks (1, 10, 100 of 1000)
    toebehoren: list = field(default_factory=list)
    toebehoren_categorieen: list = field(default_factory=lambda: [
        "Magneten", "Sleutelhangerringen", "Lagers", "Draadinserts", "Bouten", "Moeren", "Overig"])
    # Filamentprijzen per merk en soort: [{merk, type, prijs (€/kg)}]; leeg = filament_prijzen
    filament_prijslijst: list = field(default_factory=list)
    standaard_filament_prijs: float = 23.0
    kleur_namen: dict = field(default_factory=dict)   # "#757575" -> "Ash Grey"
    btw_pct: float = 0.0

    def alle_printers(self):
        """Alle printers; zonder lijst wordt de oude enkele printer de eerste printer."""
        lijst = [p for p in (self.printers or []) if isinstance(p, dict) and p.get("id")]
        if lijst:
            return lijst
        return [{"id": "p1", "naam": self.printer_model or "Mijn printer", "prijs": self.printer_prijs,
                 "levensduur_uur": self.printer_levensduur_uur, "watt": self.printer_watt,
                 "gebruik_profiel": self.gebruik_profiel, "uur_per_week": self.gebruik_uur_per_week,
                 "jaren": self.gebruik_jaren}]

    def printer(self, pid=None):
        """De printer met dit id, anders de standaardprinter, anders de eerste."""
        lijst = self.alle_printers()
        for want in (pid, self.standaard_printer):
            for p in lijst:
                if want and p.get("id") == want:
                    return p
        return lijst[0]

    @staticmethod
    def afschrijving_van(p):
        lev = float(p.get("levensduur_uur") or 0)
        return float(p.get("prijs") or 0) / (lev * 60.0) if lev > 0 else 0.0

    @property
    def afschrijving_per_min(self):                       # van de standaardprinter
        return self.afschrijving_van(self.printer())

    def prijslijst(self):
        """Filamentprijzen als [{merk, type, prijs}]. Zonder lijst: de oude prijzen (alleen
        soort) worden Bambu Lab-prijzen, want dat zijn de standaardnamen van Bambu Studio."""
        lijst = [r for r in (self.filament_prijslijst or []) if isinstance(r, dict) and (r.get("type") or "").strip()]
        if lijst:
            return lijst
        return [{"merk": "Bambu Lab", "type": n, "prijs": p} for n, p in self.filament_prijzen.items()]

    def prijs_per_gram(self, filament_type, merk=""):
        """Prijs per gram: eerst merk + soort, dan dezelfde soort zonder merk, dan de soort
        van een ander merk; anders de prijs voor onbekend filament."""
        t, m = (filament_type or "").strip().lower(), (merk or "").strip().lower()
        lijst = self.prijslijst()
        rij = lambda r: ((r.get("type") or "").strip().lower(), (r.get("merk") or "").strip().lower())
        for zoek in (lambda rt, rm: rt == t and rm == m and m,
                     lambda rt, rm: rt == t and not rm,
                     lambda rt, rm: rt == t):
            for r in lijst:
                if zoek(*rij(r)):
                    return float(r.get("prijs") or 0) / 1000.0, True
        return self.standaard_filament_prijs / 1000.0, False

    @staticmethod
    def stukprijs(t):
        """Prijs van één stuk toebehoren: prijs / per (bijv. € 5,99 per 1000 = € 0,00599)."""
        per = float(t.get("per") or 1)
        return float(t.get("prijs") or 0) / (per if per > 0 else 1)

    @staticmethod
    def toebehoor_label(t):
        """Naam uit categorie + velden, gelijk aan tbLabel() in app.js."""
        c = (t.get("categorie") or "").lower()
        maat = (t.get("afmeting") or "").strip()
        inch = " (inch)" if t.get("systeem") == "inch" else ""
        if "lager" in c:
            return f"Lager {t.get('model') or '?'}"
        for sleutel, woord in (("insert", "Draadinsert"), ("moer", "Moer"), ("bout", "Bout")):
            if sleutel in c:
                return f"{woord} {maat}{inch}".strip()
        if "magne" in c:
            return " ".join(f"Magneet {(t.get('vorm') or '').lower()} {maat}".split())
        if "sleutelhanger" in c:
            return " ".join(x for x in (t.get("naam") or "Sleutelhangerring", maat) if x)
        return " · ".join(x for x in (t.get("naam") or t.get("categorie") or "Toebehoren", maat) if x)

    def toebehoor(self, tid):
        return next((t for t in (self.toebehoren or []) if t.get("id") == tid), None)

    def foutmarge_voor(self, gram):
        for limit, pct in sorted(self.foutmarge_staffel, key=lambda x: x[0]):
            if gram <= limit:
                return pct
        return self.foutmarge_staffel[-1][1] if self.foutmarge_staffel else 0.0


# ------------------------------------------------------------------ uitkomst

@dataclass
class CalcResult:
    stroom: float = 0.0          # per plaat
    stroom_kwh: float = 0.0      # per plaat
    printer_id: str = ""
    printer_naam: str = ""
    filament: float = 0.0        # per plaat (product, zonder afval)
    filament_afval: float = 0.0  # per plaat (purge / prime tower / prime line)
    gram_afval: float = 0.0
    gram_product: float = 0.0    # per plaat, zonder afval
    afschrijving: float = 0.0    # per plaat
    foutmarge: float = 0.0       # per plaat
    plaat_totaal: float = 0.0
    per_stuk_print: float = 0.0
    testprint_kosten: float = 0.0  # totaal
    testprint_per_stuk: float = 0.0
    toebehoren_per_stuk: float = 0.0
    toebehoren_regels: list = field(default_factory=list)   # [{naam, aantal, prijs_stuk, kosten}]
    kostprijs_per_stuk: float = 0.0
    totaal_gram: float = 0.0
    onbekende_filamenten: list = field(default_factory=list)


def machine_kosten(minutes, s: Settings, printer=None):
    """Stroom + afschrijving voor een aantal minuten printen op een printer."""
    p = printer or s.printer()
    stroom = (minutes / 60.0) * (float(p.get("watt") or 0) / 1000.0) * s.kwh_prijs
    afschr = minutes * s.afschrijving_van(p)
    return stroom, afschr


def bereken(inp: CalcInput, s: Settings) -> CalcResult:
    r = CalcResult()
    p = s.printer(inp.printer_id)
    r.printer_id, r.printer_naam = p.get("id", ""), p.get("naam", "")
    r.stroom, r.afschrijving = machine_kosten(inp.print_min, s, p)
    r.stroom_kwh = (inp.print_min / 60.0) * (float(p.get("watt") or 0) / 1000.0)

    for f in inp.filaments:
        ppg, known = s.prijs_per_gram(f.type, f.merk)
        if not known and f.gram > 0:
            r.onbekende_filamenten.append(f.type)
        if f.afval:
            r.filament_afval += f.gram * ppg
            r.gram_afval += f.gram
        else:
            r.filament += f.gram * ppg
            r.gram_product += f.gram
        r.totaal_gram += f.gram

    basis = r.stroom + r.filament + r.filament_afval + r.afschrijving
    r.foutmarge = basis * inp.foutmarge_pct / 100.0
    r.plaat_totaal = basis + r.foutmarge
    stuks = max(1, int(inp.stuks_per_plaat or 1))
    r.per_stuk_print = r.plaat_totaal / stuks

    if inp.zelf_ontworpen:
        t_stroom, t_afschr = machine_kosten(inp.testprint_min, s, p)
        t_type = inp.testprint_type or (inp.filaments[0].type if inp.filaments else "")
        ppg, _ = s.prijs_per_gram(t_type)
        r.testprint_kosten = t_stroom + t_afschr + inp.testprint_gram * ppg
        r.testprint_per_stuk = r.testprint_kosten / max(1, int(inp.verwacht_aantal or 1))

    # Toebehoren per stuk (of set): actuele prijs uit Instellingen, anders de bewaarde prijs
    for regel in inp.toebehoren or []:
        aantal = float(regel.get("aantal") or 0)
        t = s.toebehoor(regel.get("id"))
        if aantal <= 0 or (t is None and not regel.get("prijs_stuk")):
            continue
        stuk = s.stukprijs(t) if t else float(regel.get("prijs_stuk") or 0)
        naam = s.toebehoor_label(t) if t else (regel.get("naam") or "Toebehoren")
        r.toebehoren_regels.append({"naam": naam, "aantal": aantal, "prijs_stuk": stuk, "kosten": stuk * aantal})
        r.toebehoren_per_stuk += stuk * aantal

    r.kostprijs_per_stuk = r.per_stuk_print + r.testprint_per_stuk + r.toebehoren_per_stuk
    return r


# ------------------------------------------------------------------ verkoop

def verkoop_uit_marge(kostprijs_per_stuk, aantal, winst_pct):
    """Winst% bovenop de kostprijs -> prijs per stuk en totaal."""
    prijs_stuk = kostprijs_per_stuk * (1 + winst_pct / 100.0)
    totaal = prijs_stuk * aantal
    winst = totaal - kostprijs_per_stuk * aantal
    return {"prijs_per_stuk": prijs_stuk, "totaal": totaal, "winst": winst}


def marge_uit_prijs(kostprijs_per_stuk, aantal, totaalprijs):
    """Omgekeerd: vaste prijs voor X stuks -> hoeveel winst is dat?"""
    kosten = kostprijs_per_stuk * aantal
    winst = totaalprijs - kosten
    opslag = (winst / kosten * 100.0) if kosten > 0 else 0.0          # winst op kostprijs
    marge = (winst / totaalprijs * 100.0) if totaalprijs > 0 else 0.0  # winst als deel van verkoopprijs
    return {"kosten": kosten, "winst": winst, "winst_pct_op_kosten": opslag,
            "marge_pct_op_verkoop": marge,
            "prijs_per_stuk": totaalprijs / aantal if aantal else 0.0, "totaal": totaalprijs}


def uurtarief(winst, ontwerp_min):
    """Wat er na alle kosten overblijft, gedeeld door de ontwerpuren."""
    if ontwerp_min <= 0:
        return None
    return winst / (ontwerp_min / 60.0)


# ------------------------------------------------------------------ slice -> invoer

def filament_naam_uit_profiel(profiel, type_=""):
    """'Bambu PLA Matte @BBL A1' -> 'PLA Matte'."""
    name = (profiel or "").split("@")[0].strip()
    for prefix in ("Bambu ", "Generic "):
        if name.startswith(prefix):
            name = name[len(prefix):]
    return name.strip() or (type_ or "Onbekend")


def input_uit_slice(slice_data, s: Settings, object_ids=None) -> CalcInput:
    """Invoer uit een slice, met afval (purge/prime tower/prime line) apart.
    Met object_ids alleen die objecten: hun eigen filament plus een deel van het
    afval en de printtijd, naar verhouding van gewicht."""
    secs = slice_data.get("printtijd_totaal_s") or slice_data.get("printtijd_model_s") or 0
    objecten = slice_data.get("objecten") or []
    ids = {str(i) for i in (object_ids or [])}
    gekozen = [o for o in objecten if str(o.get("id")) in ids] or objecten

    product, afval = [], []
    if objecten:
        totaal_obj = sum(o.get("gram", 0) for o in objecten) or 1.0
        deel = sum(o.get("gram", 0) for o in gekozen) / totaal_obj
        per_slot, info = {}, {}
        for o in gekozen:
            for r in o.get("filamenten", []):
                per_slot[r["slot"]] = per_slot.get(r["slot"], 0.0) + float(r.get("gram") or 0)
                info[r["slot"]] = r
        product = [{**info[k], "gram": g} for k, g in sorted(per_slot.items())]
        afval = [{**r, "gram": float(r.get("gram") or 0) * deel} for r in slice_data.get("overig") or []]
        secs = secs * deel
    else:
        product = slice_data.get("filamenten", [])     # oude slices: geen uitsplitsing

    # Merk per slot (filament_vendor); de objectregels hebben dat niet zelf
    merken = {f.get("slot"): (f.get("merk") or "").strip() for f in slice_data.get("filamenten", [])}

    fils = []
    for rows, is_afval in ((product, False), (afval, True)):
        for f in rows:
            if not f.get("gram") or float(f["gram"]) < 0.005:
                continue
            hexcode = (f.get("kleur") or "").upper()
            soort = filament_naam_uit_profiel(f.get("profiel"), f.get("type"))
            merk = f.get("merk") or merken.get(f.get("slot"), "")
            # Kleurnaam: eigen naam (Instellingen) gaat voor, anders de officiële Bambu-naam
            is_bambu = "bambu" in merk.lower() or (f.get("profiel") or "").startswith("Bambu ")
            naam = s.kleur_namen.get(hexcode, "") or (bambu_kleurnaam(soort, hexcode) if is_bambu else "")
            fils.append(FilamentUse(type=soort, gram=round(float(f["gram"]), 2), kleur=hexcode,
                                    kleur_naam=naam, merk=merk, afval=is_afval))
    total_g = sum(f.gram for f in fils)
    return CalcInput(print_min=round(secs / 60.0, 4), filaments=fils,
                     foutmarge_pct=s.foutmarge_voor(total_g))
