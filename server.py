"""
server.py - Webapp Printkosten (Flask).

Lokaal starten:   python server.py          -> http://localhost:8080
In Docker:        zie Dockerfile / docker-compose.yml
"""

import os
import re
import threading
from dataclasses import asdict, fields
from datetime import date, timedelta
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file

import calc
from calc import CalcInput, Settings
from storage import DATA_DIR, Store, document_totalen

app = Flask(__name__)
store = Store()
store.dedupe_slices()
LOCK = threading.Lock()          # SQLite: één schrijver tegelijk
VERSION = os.environ.get("APP_VERSION", "dev")


def body():
    return request.get_json(force=True, silent=True) or {}


# ====================================================================== pagina's

@app.get("/")
def welkom():
    """Welkomstpagina voor bezoekers; de rekentool zelf staat op /app."""
    return render_template("welcome.html", version=VERSION)


@app.get("/app")
def index():
    return render_template("index.html", version=VERSION)


@app.get("/sw.js")
def service_worker():
    """Service worker van de installeerbare app; vanaf / geserveerd zodat scope /app mag."""
    r = send_file(Path(__file__).resolve().parent / "static" / "sw.js", mimetype="text/javascript", max_age=0)
    r.headers["Cache-Control"] = "no-cache"
    return r


# ---------------------------------------------------------------- script voor Bambu Studio
SCRIPT = Path(__file__).resolve().parent / "tools" / "bambu_export.py"


def script_hash():
    import hashlib
    return hashlib.sha256(SCRIPT.read_bytes()).hexdigest() if SCRIPT.is_file() else None


@app.get("/download")
def download_pagina():
    return render_template("download.html", version=VERSION, sha=(script_hash() or "")[:12],
                           server_url=request.url_root.rstrip("/"))


@app.get("/download/bambu_export.py")
def download_script():
    if not SCRIPT.is_file():
        abort(404)
    return send_file(SCRIPT, as_attachment=True, download_name="bambu_export.py",
                     mimetype="text/x-python", max_age=0)


@app.get("/api/script")
def script_info():
    """Voor de zelf-update van bambu_export.py: welke versie staat er op de server?"""
    return jsonify(sha256=script_hash(), versie=VERSION)


@app.get("/favicon.ico")
def favicon():
    return "", 204


@app.get("/logo")
def logo():
    name = store.bedrijf().get("logo")
    p = DATA_DIR / name if name else None
    if not p or not p.is_file():
        abort(404)
    return send_file(p)


@app.get("/document/<int:did>")
def document_page(did):
    """Printbare offerte/factuur. In de browser: Ctrl+P -> Opslaan als PDF."""
    d = store.document(did)
    if not d:
        abort(404)
    s = store.settings()
    a = store.app()
    dt = date.fromisoformat(d["datum"])
    days = a["offerte_geldig_dagen"] if d["soort"] == "offerte" else a["betaaltermijn_dagen"]
    return render_template("document.html", d=d, b=store.bedrijf(), btw=s.btw_pct,
                           t=document_totalen(d, s.btw_pct), datum=dt,
                           termijn=dt + timedelta(days=int(days)),
                           has_logo=bool(store.bedrijf().get("logo")))


@app.template_filter("euro")
def euro_filter(x):
    s = f"{float(x or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"€ {s}"


@app.template_filter("nl")
def nl_filter(x):
    return f"{float(x or 0):g}".replace(".", ",")


# ====================================================================== instellingen

@app.get("/api/settings")
def get_settings():
    s = store.settings()
    return jsonify(settings=asdict(s), bedrijf=store.bedrijf(), app=store.app(),
                   printers=s.alle_printers(), standaard_printer=s.printer().get("id"),
                   prijslijst=s.prijslijst(),
                   afschrijving_per_min=s.afschrijving_per_min, version=VERSION)


@app.post("/api/settings")
def save_settings():
    d = body()
    with LOCK:
        if "settings" in d:
            s = Settings()
            for f in fields(Settings):
                if f.name in d["settings"]:
                    setattr(s, f.name, d["settings"][f.name])
            store.save_settings(s)
        if "bedrijf" in d:
            b = store.bedrijf()
            b.update({k: v for k, v in d["bedrijf"].items() if k != "logo"})
            store.save_bedrijf(b)
        if "app" in d:
            a = store.app()
            a.update(d["app"])
            store.save_app(a)
    return get_settings()


@app.post("/api/logo")
def upload_logo():
    f = request.files.get("logo")
    if not f or not f.filename:
        abort(400)
    ext = Path(f.filename).suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".svg", ".webp"):
        return jsonify(error="Alleen png, jpg, svg of webp."), 400
    name = "logo" + ext
    with LOCK:
        for old in DATA_DIR.glob("logo.*"):
            old.unlink()
        f.save(DATA_DIR / name)
        b = store.bedrijf()
        b["logo"] = name
        store.save_bedrijf(b)
    return jsonify(ok=True)


@app.delete("/api/logo")
def delete_logo():
    with LOCK:
        for old in DATA_DIR.glob("logo.*"):
            old.unlink()
        b = store.bedrijf()
        b["logo"] = ""
        store.save_bedrijf(b)
    return jsonify(ok=True)


@app.post("/api/kleurnaam")
def save_colour_name():
    """Onthoud een kleurnaam voor een kleurcode (wordt aangeroepen vanuit de calculatie)."""
    d = body()
    hexcode = (d.get("kleur") or "").strip().upper()
    if not re.fullmatch(r"#[0-9A-F]{6}([0-9A-F]{2})?", hexcode):
        return jsonify(error="Ongeldige kleurcode"), 400
    with LOCK:
        s = store.settings()
        naam = (d.get("naam") or "").strip()
        if naam:
            s.kleur_namen[hexcode] = naam
        else:
            s.kleur_namen.pop(hexcode, None)
        store.save_settings(s)
    return jsonify(ok=True, kleur_namen=s.kleur_namen)


# ====================================================================== slices

@app.get("/api/slices")
def list_slices():
    return jsonify(store.slices())


@app.post("/api/slices")
def add_slice():
    """Wordt aangeroepen door bambu_export.py na elke slice."""
    d = body()
    if not isinstance(d, dict) or "filamenten" not in d:
        return jsonify(error="Geen geldige slice-gegevens"), 400
    with LOCK:
        sid = store.add_slice(d)
    return jsonify(ok=True, id=sid)


@app.post("/api/slices/namen")
def slice_names():
    """Objectnamen die bambu_export.py later nastuurt: {"namen": {"189": "Death rune"}}."""
    d = body()
    if not isinstance(d.get("namen"), dict):
        return jsonify(error="namen ontbreekt"), 400
    with LOCK:
        n = store.set_object_names(d["namen"])
    return jsonify(ok=True, bijgewerkt=n)


@app.delete("/api/slices/<int:sid>")
def delete_slice(sid):
    with LOCK:
        store.delete_slice(sid)
    return jsonify(ok=True)


@app.get("/api/slices/<int:sid>/input")
def slice_input(sid):
    for s in store.slices(10000):
        if s["id"] == sid:
            ids = [x for x in (request.args.get("objecten") or "").split(",") if x]
            namen = [o["naam"] for o in s.get("objecten") or [] if str(o.get("id")) in ids]
            return jsonify(input=calc.input_uit_slice(s, store.settings(), ids).to_dict(),
                           project=s.get("project"), objecten=s.get("objecten") or [],
                           afval=s.get("overig") or [],
                           naam=(" + ".join(dict.fromkeys(namen)) if namen else s.get("project")))
    abort(404)


# ====================================================================== rekenen

def compute(d, s=None):
    s = s or store.settings()
    inp = CalcInput.from_dict(d.get("input"))
    r = calc.bereken(inp, s)
    n = max(1, int(d.get("aantal", 1) or 1))
    a = calc.verkoop_uit_marge(r.kostprijs_per_stuk, n, float(d.get("winst_pct", 0) or 0))
    vp = float(d.get("vaste_prijs", 0) or 0)
    b = calc.marge_uit_prijs(r.kostprijs_per_stuk, n, vp) if vp > 0 else None

    uur = None
    if inp.zelf_ontworpen:
        def rate(winst_totaal):
            per_stuk = winst_totaal / n
            return {"bestelling": calc.uurtarief(winst_totaal, inp.ontwerp_min),
                    "verwacht": calc.uurtarief(per_stuk * inp.verwacht_aantal, inp.ontwerp_min)}
        uur = {"a": rate(a["winst"]), "b": rate(b["winst"]) if b else None}

    bron = d.get("prijs_bron", "A")
    prijs_stuk = (b["prijs_per_stuk"] if (bron == "B" and b) else a["prijs_per_stuk"])
    return {"kost": asdict(r), "aantal": n, "kosten_totaal": r.kostprijs_per_stuk * n,
            "a": a, "b": b, "uur": uur, "prijs_per_stuk": prijs_stuk,
            "winst_pct": (b["winst_pct_op_kosten"] if (bron == "B" and b) else float(d.get("winst_pct", 0) or 0))}


@app.post("/api/calc")
def api_calc():
    return jsonify(compute(body()))


# ====================================================================== producten

@app.get("/api/products")
def list_products():
    s = store.settings()
    out = []
    for p in store.products():
        out.append({**p, "berekend": compute(p, s)})
    return jsonify(out)


@app.post("/api/products")
def save_product():
    d = body()
    naam = (d.get("naam") or "").strip()
    if not naam:
        return jsonify(error="Productnaam ontbreekt"), 400
    data = {k: d.get(k) for k in ("input", "aantal", "winst_pct", "vaste_prijs", "prijs_bron")}
    with LOCK:
        pid = store.save_product(naam, data, d.get("id"))
    return jsonify(ok=True, id=pid)


@app.delete("/api/products/<int:pid>")
def delete_product(pid):
    with LOCK:
        store.delete_product(pid)
    return jsonify(ok=True)


# ====================================================================== documenten

@app.get("/api/documents")
def list_documents():
    btw = store.settings().btw_pct
    return jsonify([{**d, "totalen": document_totalen(d, btw)} for d in store.documents()])


@app.get("/api/documents/new/<soort>")
def new_document(soort):
    if soort not in ("offerte", "factuur"):
        abort(400)
    return jsonify({"soort": soort, "nummer": store.next_number(soort),
                    "datum": date.today().isoformat(), "klant": {}, "regels": [],
                    "aanpassingen": 0, "korting": 0, "opmerkingen": ""})


@app.post("/api/documents")
def save_document():
    d = body()
    if d.get("soort") not in ("offerte", "factuur") or not d.get("nummer"):
        return jsonify(error="Soort of nummer ontbreekt"), 400
    with LOCK:
        did = store.save_document(d)
    return jsonify(ok=True, id=did)


@app.post("/api/documents/<int:did>/factuur")
def convert_document(did):
    d = store.document(did)
    if not d:
        abort(404)
    nieuw = {k: v for k, v in d.items() if k != "id"}
    nieuw.update({"soort": "factuur", "nummer": store.next_number("factuur"),
                  "datum": date.today().isoformat(), "van_offerte": d["nummer"]})
    with LOCK:
        nid = store.save_document(nieuw)
    return jsonify(ok=True, id=nid)


@app.delete("/api/documents/<int:did>")
def delete_document(did):
    with LOCK:
        store.delete_document(did)
    return jsonify(ok=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    try:
        from waitress import serve
        print(f"Printkosten draait op http://0.0.0.0:{port}")
        serve(app, host="0.0.0.0", port=port)
    except ImportError:
        app.run(host="0.0.0.0", port=port, debug=False)
