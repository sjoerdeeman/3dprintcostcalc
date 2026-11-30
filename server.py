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

from urllib.parse import quote

from flask import Flask, abort, g, jsonify, redirect, render_template, request, send_file, session

import auth
import calc
from calc import CalcInput, Settings
from storage import DATA_DIR, Database, Store, document_totalen, nu

app = Flask(__name__)


def _geheime_sleutel():
    """SECRET_KEY uit de omgeving, anders één keer gemaakt en bewaard in DATA_DIR."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    f = DATA_DIR / "secret_key"
    if not f.is_file():
        import secrets
        f.write_text(secrets.token_hex(32))
        f.chmod(0o600)
    return f.read_text().strip()


app.secret_key = _geheime_sleutel()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "") == "1",
                  PERMANENT_SESSION_LIFETIME=timedelta(days=30))
DB = Database()
for _p in DB.db.execute("SELECT id FROM profiles").fetchall():
    Store(DB, _p["id"]).dedupe_slices()
LOCK = threading.Lock()          # SQLite: één schrijver tegelijk


class _ProfielStore:
    """'store' is altijd de opslag van het profiel van dit verzoek (g.pid)."""
    def __getattr__(self, naam):
        if not getattr(g, "pid", None):
            abort(401)
        return getattr(Store(DB, g.pid), naam)


store = _ProfielStore()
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
        logboek("instellingen opgeslagen", ", ".join(k for k in ("settings", "bedrijf", "app") if k in d))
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
    name = f"logo_p{g.pid}{ext}"
    with LOCK:
        for old in DATA_DIR.glob(f"logo_p{g.pid}.*"):
            old.unlink()
        f.save(DATA_DIR / name)
        b = store.bedrijf()
        b["logo"] = name
        store.save_bedrijf(b)
    return jsonify(ok=True)


@app.delete("/api/logo")
def delete_logo():
    with LOCK:
        for old in DATA_DIR.glob(f"logo_p{g.pid}.*"):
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
    logboek("slice ontvangen", f"{d.get('project') or ''} · {d.get('totaal_gram') or ''} g")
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
    # B: vaste prijs per stuk (oudere producten: vaste_prijs = totaalprijs voor het aantal)
    if d.get("vaste_prijs_stuk") is not None:
        vp = float(d.get("vaste_prijs_stuk") or 0) * n
    else:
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
    data = {k: d.get(k) for k in ("input", "aantal", "winst_pct", "vaste_prijs_stuk", "prijs_bron")}
    with LOCK:
        pid = store.save_product(naam, data, d.get("id"))
    logboek("product opgeslagen", naam)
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
    logboek("document opgeslagen", f"{d.get('soort')} {d.get('nummer')}")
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



# ====================================================================== accounts & inloggen
#
# Sessie: user_id + profile_id. 2FA: na het wachtwoord eerst 'half ingelogd' (pending_2fa).
# Script: Authorization: Bearer <sleutel van het profiel>.

PUBLIEK = {"/", "/download", "/download/bambu_export.py", "/api/script", "/sw.js", "/favicon.ico",
           "/login", "/registreren"}
SCRIPT_API = {("POST", "/api/slices"), ("POST", "/api/slices/namen"), ("GET", "/api/koppeling")}
login_rem, code_rem = auth.Rem(5, 15), auth.Rem(10, 15)
# 'Doorgaan zonder account' aan, tenzij GASTEN=0 in de omgeving staat
GASTEN = os.environ.get("GASTEN", "1") != "0"


def ingelogde_user():
    uid = session.get("uid")
    if not uid or session.get("pending_2fa"):
        return None
    u = DB.user(uid)
    if not u or not u["verified"]:
        return None
    return u


def is_admin(u):
    """Alleen het account met het e-mailadres uit ADMIN_EMAIL is beheerder."""
    return bool(u) and bool(auth.ADMIN_EMAIL) and u["email"].lower() == auth.ADMIN_EMAIL


def kies_profiel(u):
    """Actief profiel van de gebruiker; maakt er een als hij er nog geen heeft."""
    profielen = DB.profielen(u["id"])
    if not profielen:
        DB.maak_profiel(u["id"], "Mijn printkosten")
        profielen = DB.profielen(u["id"])
    pid = session.get("pid") or u.get("profiel_actief")
    if not any(p["id"] == pid for p in profielen):
        pid = profielen[0]["id"]
    session["pid"] = pid
    return pid


def logboek(actie, detail=""):
    DB.log(actie, getattr(g, "uid", None), getattr(g, "pid", None), detail)


@app.before_request
def bewaking():
    pad = request.path
    if pad.startswith("/static/") or pad in PUBLIEK or pad.startswith("/api/auth/"):
        return None
    # Bambu-script: sleutel van het profiel
    if (request.method, pad) in SCRIPT_API:
        # 'Bearer <sleutel>'; een lege sleutel ('Bearer' of 'Bearer ') telt als geen sleutel
        sleutel = re.sub(r"^\s*Bearer\b", "", request.headers.get("Authorization") or "", flags=re.I).strip()
        if not sleutel and GASTEN:
            # zonder sleutel: naar het gedeelde gastprofiel (zichtbaar voor iedereen zonder account)
            g.uid, g.user, g.gast = None, None, True
            g.pid = DB.gast_profiel()
            return None
        if not sleutel:
            return jsonify(error="Geen sleutel ontvangen: api_key.txt staat niet naast het script, het script "
                                 "is nog een oude versie, of de proxy laat de Authorization-header niet door."), 401
        p = DB.profiel_van_sleutel(sleutel)
        if not p:
            return jsonify(error="Onbekende sleutel: download api_key.txt opnieuw (Account -> "
                                 "Bambu Studio-koppeling)."), 401
        g.uid, g.pid = p["user_id"], p["id"]
        return None
    u = ingelogde_user()
    if not u and session.get("gast") and GASTEN:
        # doorgaan zonder account: gedeeld gastprofiel, zonder account-, profiel- of beheerfuncties
        g.uid, g.user, g.gast = None, None, True
        g.pid = DB.gast_profiel()
        if pad.startswith(("/admin", "/api/admin", "/api/account", "/api/profielen")):
            return jsonify(error="Maak een account om dit te gebruiken."), 403
        if pad.startswith("/api/") and request.method not in ("GET", "HEAD") and request.headers.get("X-PK") != "1":
            return jsonify(error="Verzoek geweigerd"), 403
        return None
    if not u:
        if pad.startswith("/api/"):
            return jsonify(error="Niet ingelogd", login=True), 401
        return redirect("/login?terug=" + quote(request.full_path.rstrip("?")))
    g.uid, g.user, g.gast = u["id"], u, False
    g.pid = kies_profiel(u)
    # CSRF: wijzigingen via de API alleen vanuit de eigen pagina's (eigen header)
    if pad.startswith("/api/") and request.method not in ("GET", "HEAD") and request.headers.get("X-PK") != "1":
        return jsonify(error="Verzoek geweigerd"), 403
    if pad.startswith(("/admin", "/api/admin")):
        if not is_admin(u):
            abort(404)
        if not u["totp_enabled"]:
            if pad.startswith("/api/"):
                return jsonify(error="Zet eerst 2FA aan voor het beheerdersaccount."), 403
            return redirect("/app#account")
    return None


def _start_sessie(u):
    session.clear()
    session.permanent = True
    session["uid"] = u["id"]
    if is_admin(u):
        if not u["is_admin"]:
            DB.update_user(u["id"], is_admin=1)
        DB.claim_weesprofielen(u["id"])
    DB.update_user(u["id"], last_login=nu())


def _stuur_code(email, doel):
    code = auth.nieuwe_code()
    DB.zet_code(email, doel, auth.code_hash(email, code), auth.code_verloopt())
    return auth.mail_code(email, code, doel)


@app.get("/login")
def login_pagina():
    if ingelogde_user():
        return redirect("/app")
    return render_template("login.html", version=VERSION, modus="login", mail=auth.mail_ingesteld(), gasten=GASTEN)


@app.get("/registreren")
def registreer_pagina():
    return render_template("login.html", version=VERSION, modus="registreren", mail=auth.mail_ingesteld(), gasten=GASTEN)


@app.post("/api/auth/gast")
def api_gast():
    """'Doorgaan zonder account' (tijdelijk; uit te zetten met GASTEN=0)."""
    if not GASTEN:
        return jsonify(error="Doorgaan zonder account staat uit."), 403
    session.clear()
    session.permanent = True
    session["gast"] = True
    DB.log("doorgaan zonder account", None, DB.gast_profiel(), request.remote_addr)
    return jsonify(ok=True)


@app.post("/api/auth/registreer")
def api_registreer():
    d = body()
    email, pw = (d.get("email") or "").strip().lower(), d.get("wachtwoord") or ""
    if not auth.geldig_email(email):
        return jsonify(error="Vul een geldig e-mailadres in."), 400
    fouten = auth.wachtwoord_fouten(pw)
    if fouten:
        return jsonify(error="Wachtwoord: " + ", ".join(fouten) + "."), 400
    if code_rem.geblokkeerd("reg:" + request.remote_addr):
        return jsonify(error="Te veel aanvragen. Probeer het over een kwartier opnieuw."), 429
    code_rem.fout("reg:" + request.remote_addr)
    with LOCK:
        u = DB.user(email=email)
        if u and u["verified"]:
            # geen verschil laten zien tussen bestaand en nieuw account
            return jsonify(ok=True, bevestigen=True)
        if u:
            DB.update_user(u["id"], pw_hash=auth.hash_wachtwoord(pw))
            uid = u["id"]
        else:
            uid = DB.maak_user(email, auth.hash_wachtwoord(pw), is_admin=(email == auth.ADMIN_EMAIL))
        DB.log("registreren", uid, None, email)
    if not _stuur_code(email, "bevestigen"):
        return jsonify(error="De bevestigingsmail kon niet worden verstuurd. Probeer het later opnieuw."), 502
    return jsonify(ok=True, bevestigen=True)


@app.post("/api/auth/bevestig")
def api_bevestig():
    d = body()
    email, code = (d.get("email") or "").strip().lower(), d.get("code") or ""
    u = DB.user(email=email)
    ok, melding = auth.code_klopt(DB.code(email, "bevestigen"), email, code)
    if not ok:
        DB.code_poging(email, "bevestigen")
        return jsonify(error=melding), 400
    with LOCK:
        DB.wis_code(email, "bevestigen")
        DB.update_user(u["id"], verified=1)
        DB.log("e-mail bevestigd", u["id"])
    _start_sessie(DB.user(u["id"]))
    return jsonify(ok=True)


@app.post("/api/auth/opnieuw")
def api_code_opnieuw():
    d = body()
    email, doel = (d.get("email") or "").strip().lower(), d.get("doel") or "bevestigen"
    if doel not in ("bevestigen", "herstel") or code_rem.geblokkeerd("code:" + email):
        return jsonify(ok=True)
    code_rem.fout("code:" + email)
    u = DB.user(email=email)
    if u and (doel == "herstel" or not u["verified"]):
        _stuur_code(email, doel)
    return jsonify(ok=True)                       # nooit verklappen of het account bestaat


@app.post("/api/auth/login")
def api_login():
    d = body()
    email, pw = (d.get("email") or "").strip().lower(), d.get("wachtwoord") or ""
    sleutel = "login:" + email
    if login_rem.geblokkeerd(sleutel) or login_rem.geblokkeerd("ip:" + request.remote_addr):
        return jsonify(error="Te veel mislukte pogingen. Probeer het over een kwartier opnieuw."), 429
    u = DB.user(email=email)
    if not u or not auth.check_wachtwoord(u["pw_hash"], pw):
        login_rem.fout(sleutel); login_rem.fout("ip:" + request.remote_addr)
        if u:
            DB.log("inloggen mislukt", u["id"], None, request.remote_addr)
        return jsonify(error="E-mailadres of wachtwoord klopt niet."), 401
    if not u["verified"]:
        _stuur_code(email, "bevestigen")
        return jsonify(ok=False, bevestigen=True, error="Bevestig eerst je e-mailadres; we hebben een nieuwe code gestuurd.")
    login_rem.reset(sleutel)
    if u["totp_enabled"]:
        session.clear()
        session["uid"], session["pending_2fa"] = u["id"], True
        return jsonify(ok=False, tweefa=True)
    _start_sessie(u)
    DB.log("ingelogd", u["id"], None, request.remote_addr)
    return jsonify(ok=True)


@app.post("/api/auth/2fa")
def api_login_2fa():
    uid = session.get("uid")
    if not uid or not session.get("pending_2fa"):
        return jsonify(error="Log eerst in met je wachtwoord."), 400
    u = DB.user(uid)
    if login_rem.geblokkeerd("2fa:%s" % uid):
        return jsonify(error="Te veel mislukte pogingen. Probeer het over een kwartier opnieuw."), 429
    if not auth.totp_klopt(u["totp_secret"], body().get("code")):
        login_rem.fout("2fa:%s" % uid)
        DB.log("2FA-code fout", uid)
        return jsonify(error="Deze code klopt niet."), 401
    login_rem.reset("2fa:%s" % uid)
    _start_sessie(u)
    DB.log("ingelogd (met 2FA)", uid, None, request.remote_addr)
    return jsonify(ok=True)


@app.post("/api/auth/herstel")
def api_herstel():
    """Wachtwoord vergeten: code uit de mail + nieuw wachtwoord."""
    d = body()
    email, code, pw = (d.get("email") or "").strip().lower(), d.get("code") or "", d.get("wachtwoord") or ""
    fouten = auth.wachtwoord_fouten(pw)
    if fouten:
        return jsonify(error="Wachtwoord: " + ", ".join(fouten) + "."), 400
    u = DB.user(email=email)
    ok, melding = auth.code_klopt(DB.code(email, "herstel"), email, code)
    if not ok or not u:
        DB.code_poging(email, "herstel")
        return jsonify(error=melding or "Deze code klopt niet."), 400
    with LOCK:
        DB.wis_code(email, "herstel")
        DB.update_user(u["id"], pw_hash=auth.hash_wachtwoord(pw), verified=1)
        DB.log("wachtwoord hersteld", u["id"])
    return jsonify(ok=True)


@app.post("/api/auth/uitloggen")
def api_uitloggen():
    if session.get("uid"):
        DB.log("uitgelogd", session.get("uid"))
    session.clear()
    return jsonify(ok=True)


# ---------------------------------------------------------------- account & profielen

def _me():
    u = g.user
    if g.gast:
        p = DB.profiel(g.pid)
        return {"gast": True, "email": None, "admin": False, "tweefa": False, "profiel": g.pid,
                "mail_ingesteld": auth.mail_ingesteld(), "profielen": [{"id": p["id"], "naam": "Gast"}]}
    return {"gast": False, "email": u["email"], "admin": is_admin(u), "tweefa": bool(u["totp_enabled"]),
            "profiel": g.pid, "mail_ingesteld": auth.mail_ingesteld(),
            "profielen": [{"id": p["id"], "naam": p["naam"]} for p in DB.profielen(u["id"])]}


@app.get("/api/me")
def api_me():
    return jsonify(_me())


def _eigen_profiel(pid):
    p = DB.profiel(pid)
    if not p or (g.gast and p["id"] != g.pid) or (not g.gast and p["user_id"] != g.uid):
        abort(404)
    return p


@app.post("/api/profielen")
def api_profiel_nieuw():
    naam = (body().get("naam") or "").strip()[:60] or "Nieuw profiel"
    with LOCK:
        pid = DB.maak_profiel(g.uid, naam)
    session["pid"] = pid
    DB.update_user(g.uid, profiel_actief=pid)
    DB.log("profiel aangemaakt", g.uid, pid, naam)
    return jsonify(ok=True, id=pid)


@app.post("/api/profielen/<int:pid>/kies")
def api_profiel_kies(pid):
    _eigen_profiel(pid)
    session["pid"] = pid
    DB.update_user(g.uid, profiel_actief=pid)
    return jsonify(ok=True)


@app.post("/api/profielen/<int:pid>/naam")
def api_profiel_naam(pid):
    _eigen_profiel(pid)
    naam = (body().get("naam") or "").strip()[:60]
    with LOCK:
        DB.hernoem_profiel(pid, naam)
    DB.log("profiel hernoemd", g.uid, pid, naam)
    return jsonify(ok=True)


@app.delete("/api/profielen/<int:pid>")
def api_profiel_weg(pid):
    p = _eigen_profiel(pid)
    if len(DB.profielen(g.uid)) <= 1:
        return jsonify(error="Je hebt minstens één profiel nodig."), 400
    with LOCK:
        DB.verwijder_profiel(pid)
    DB.log("profiel verwijderd", g.uid, None, p["naam"])
    session.pop("pid", None)
    return jsonify(ok=True)


@app.post("/api/profielen/<int:pid>/sleutel")
def api_profiel_sleutel(pid):
    _eigen_profiel(pid)
    with LOCK:
        DB.nieuwe_sleutel(pid)
    DB.log("nieuwe scriptsleutel", g.uid, pid)
    return jsonify(ok=True)


@app.get("/api/koppeling")
def api_koppeling():
    """Controle voor het script: klopt de sleutel, en bij welk profiel hoort hij?"""
    p = DB.profiel(g.pid)
    u = DB.user(p["user_id"]) if p and p["user_id"] else None
    gast = not u
    return jsonify(ok=True, profiel=p["naam"] if p else None, gast=gast,
                   account=u["email"] if u else "gast (zonder account)",
                   waarschuwing=("Zonder sleutel komen je slices in het gedeelde gastprofiel: iedereen die zonder "
                                 "account doorgaat, kan ze zien. Gebruik een account en api_key.txt om ze privé "
                                 "te houden.") if gast else "")


@app.get("/download/api_key.txt")
def download_sleutel():
    """Sleutel van het actieve profiel, voor naast bambu_export.py."""
    p = _eigen_profiel(int(request.args.get("profiel") or g.pid))
    r = app.response_class(p["api_key"], mimetype="text/plain")
    r.headers["Content-Disposition"] = "attachment; filename=api_key.txt"
    r.headers["Cache-Control"] = "no-store"
    DB.log("scriptsleutel gedownload", g.uid, p["id"])
    return r


@app.post("/api/account/wachtwoord")
def api_wachtwoord():
    d = body()
    if not auth.check_wachtwoord(g.user["pw_hash"], d.get("huidig")):
        return jsonify(error="Je huidige wachtwoord klopt niet."), 400
    fouten = auth.wachtwoord_fouten(d.get("nieuw"))
    if fouten:
        return jsonify(error="Nieuw wachtwoord: " + ", ".join(fouten) + "."), 400
    DB.update_user(g.uid, pw_hash=auth.hash_wachtwoord(d["nieuw"]))
    DB.log("wachtwoord gewijzigd", g.uid)
    return jsonify(ok=True)


@app.post("/api/account/2fa/start")
def api_2fa_start():
    geheim = auth.totp_geheim()
    session["totp_nieuw"] = geheim
    uri = auth.totp_uri(geheim, g.user["email"])
    return jsonify(geheim=geheim, uri=uri, qr=auth.qr_svg(uri))


@app.post("/api/account/2fa/aan")
def api_2fa_aan():
    geheim = session.get("totp_nieuw")
    if not geheim or not auth.totp_klopt(geheim, body().get("code")):
        return jsonify(error="Deze code klopt niet. Kijk of de tijd op je telefoon goed staat."), 400
    DB.update_user(g.uid, totp_secret=geheim, totp_enabled=1)
    session.pop("totp_nieuw", None)
    DB.log("2FA aangezet", g.uid)
    return jsonify(ok=True)


@app.post("/api/account/2fa/uit")
def api_2fa_uit():
    d = body()
    if not auth.check_wachtwoord(g.user["pw_hash"], d.get("wachtwoord")) or \
            not auth.totp_klopt(g.user["totp_secret"], d.get("code")):
        return jsonify(error="Wachtwoord of 2FA-code klopt niet."), 400
    DB.update_user(g.uid, totp_secret=None, totp_enabled=0)
    DB.log("2FA uitgezet", g.uid)
    return jsonify(ok=True)


# ---------------------------------------------------------------- beheerder

@app.get("/admin")
def admin_pagina():
    return render_template("admin.html", version=VERSION)


@app.get("/api/admin/overzicht")
def api_admin_overzicht():
    users = []
    for u in DB.users():
        users.append({"id": u["id"], "email": u["email"], "bevestigd": bool(u["verified"]),
                      "beheerder": is_admin(u), "tweefa": bool(u["totp_enabled"]),
                      "aangemaakt": u["created"], "laatst_ingelogd": u["last_login"],
                      "profielen": [{"id": p["id"], "naam": p["naam"], **DB.tellingen(p["id"])}
                                    for p in DB.profielen(u["id"])]})
    return jsonify(users=users, mail_ingesteld=auth.mail_ingesteld())


@app.get("/api/admin/profiel/<int:pid>")
def api_admin_profiel(pid):
    p = DB.profiel(pid)
    if not p:
        abort(404)
    s = Store(DB, pid)
    eigenaar = DB.user(p["user_id"]) if p["user_id"] else None
    DB.log("beheerder bekeek profiel", g.uid, pid, f"{eigenaar['email'] if eigenaar else '-'} / {p['naam']}")
    return jsonify(profiel={"id": p["id"], "naam": p["naam"], "eigenaar": eigenaar["email"] if eigenaar else None},
                   settings=asdict(s.settings()), bedrijf=s.bedrijf(), app=s.app(),
                   products=s.products(), documents=s.documents(), slices=s.slices(50))


@app.get("/api/admin/logboek")
def api_admin_logboek():
    uid = request.args.get("user", type=int)
    return jsonify(DB.logboek(uid, 500))


@app.delete("/api/admin/user/<int:uid>")
def api_admin_user_weg(uid):
    u = DB.user(uid)
    if not u or u["id"] == g.uid:
        return jsonify(error="Dit account kan niet verwijderd worden."), 400
    with LOCK:
        DB.verwijder_user(uid)
    DB.log("beheerder verwijderde account", g.uid, None, u["email"])
    return jsonify(ok=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    try:
        from waitress import serve
        print(f"Printkosten draait op http://0.0.0.0:{port}")
        serve(app, host="0.0.0.0", port=port)
    except ImportError:
        app.run(host="0.0.0.0", port=port, debug=False)
