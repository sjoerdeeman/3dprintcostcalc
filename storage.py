"""
storage.py - Opslag in een SQLite-database (DATA_DIR/printkosten.db).

Database: verbinding, accounts, profielen, codes en logboek.
Store:    alle gegevens van één profiel (instellingen, slices, producten, documenten).
          Elke query filtert op profile_id, zodat profielen strikt gescheiden zijn.
"""

import json
import os
import secrets
import sqlite3
from dataclasses import asdict, fields
from datetime import date, datetime
from pathlib import Path

from calc import Settings

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "printkosten.db"

DEFAULT_BEDRIJF = {
    "naam": "", "adres": "", "postcode_plaats": "", "telefoon": "", "email": "",
    "kvk": "", "btw_nr": "", "iban": "", "logo": "",
}

DEFAULT_APP = {
    "offerte_geldig_dagen": 30,
    "betaaltermijn_dagen": 14,
    "offerte_prefix": "O-",
    "factuur_prefix": "F-",
}


def nu():
    return datetime.now().isoformat(timespec="seconds")


class Database:
    def __init__(self, path=DB_PATH):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT, naam TEXT NOT NULL, data TEXT NOT NULL, gewijzigd TEXT);
            CREATE TABLE IF NOT EXISTS slices (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ontvangen TEXT NOT NULL, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT, soort TEXT NOT NULL, nummer TEXT NOT NULL,
                datum TEXT NOT NULL, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                pw_hash TEXT NOT NULL,
                verified INTEGER NOT NULL DEFAULT 0,
                is_admin INTEGER NOT NULL DEFAULT 0,
                totp_secret TEXT,
                totp_enabled INTEGER NOT NULL DEFAULT 0,
                created TEXT, last_login TEXT,
                profiel_actief INTEGER);
            CREATE TABLE IF NOT EXISTS profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,                 -- NULL = nog van niemand (oude gegevens)
                naam TEXT NOT NULL,
                api_key TEXT UNIQUE,
                created TEXT);
            CREATE TABLE IF NOT EXISTS codes (
                email TEXT NOT NULL COLLATE NOCASE, doel TEXT NOT NULL,
                code_hash TEXT NOT NULL, verloopt TEXT NOT NULL, pogingen INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (email, doel));
            CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
                user_id INTEGER, profile_id INTEGER, actie TEXT NOT NULL, detail TEXT);
        """)
        self._migreer()
        self.db.commit()

    def _migreer(self):
        """Oude database (één gebruiker) -> profiel 1, nog zonder eigenaar."""
        for tabel in ("products", "slices", "documents"):
            cols = [r["name"] for r in self.db.execute(f"PRAGMA table_info({tabel})")]
            if "profile_id" not in cols:
                self.db.execute(f"ALTER TABLE {tabel} ADD COLUMN profile_id INTEGER")
        oud = [r["key"] for r in self.db.execute("SELECT key FROM kv WHERE key NOT LIKE 'p%:%'")]
        oude_rijen = any(self.db.execute(f"SELECT 1 FROM {t} WHERE profile_id IS NULL LIMIT 1").fetchone()
                         for t in ("products", "slices", "documents"))
        if (oud or oude_rijen) and not self.db.execute("SELECT 1 FROM profiles LIMIT 1").fetchone():
            cur = self.db.execute("INSERT INTO profiles(user_id, naam, api_key, created) VALUES(NULL, ?, ?, ?)",
                                  ("Mijn printkosten", secrets.token_urlsafe(24), nu()))
            pid = cur.lastrowid
            for k in oud:
                self.db.execute("UPDATE kv SET key=? WHERE key=?", (f"p{pid}:{k}", k))
            for t in ("products", "slices", "documents"):
                self.db.execute(f"UPDATE {t} SET profile_id=? WHERE profile_id IS NULL", (pid,))
            # het logo heette logo.<ext>; nu per profiel
            for f in DATA_DIR.glob("logo.*"):
                f.rename(DATA_DIR / f"logo_p{pid}{f.suffix}")
                self.db.execute("UPDATE kv SET value=json_set(value, '$.logo', ?) WHERE key=?",
                                (f"logo_p{pid}{f.suffix}", f"p{pid}:bedrijf"))

    # ---------------------------------------------------------- accounts
    def user(self, uid=None, email=None):
        if uid is not None:
            r = self.db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        else:
            r = self.db.execute("SELECT * FROM users WHERE email=?", ((email or "").strip(),)).fetchone()
        return dict(r) if r else None

    def users(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM users ORDER BY created")]

    def maak_user(self, email, pw_hash, is_admin=False):
        cur = self.db.execute("INSERT INTO users(email, pw_hash, is_admin, created) VALUES(?,?,?,?)",
                              (email.strip(), pw_hash, int(is_admin), nu()))
        self.db.commit()
        return cur.lastrowid

    def update_user(self, uid, **velden):
        if not velden:
            return
        sets = ", ".join(f"{k}=?" for k in velden)
        self.db.execute(f"UPDATE users SET {sets} WHERE id=?", (*velden.values(), uid))
        self.db.commit()

    def verwijder_user(self, uid):
        for p in self.profielen(uid):
            self.verwijder_profiel(p["id"])
        self.db.execute("DELETE FROM users WHERE id=?", (uid,))
        self.db.commit()

    # ---------------------------------------------------------- profielen
    def profielen(self, uid):
        return [dict(r) for r in self.db.execute("SELECT * FROM profiles WHERE user_id=? ORDER BY id", (uid,))]

    def profiel(self, pid):
        r = self.db.execute("SELECT * FROM profiles WHERE id=?", (pid,)).fetchone()
        return dict(r) if r else None

    def profiel_van_sleutel(self, key):
        if not key:
            return None
        r = self.db.execute("SELECT * FROM profiles WHERE api_key=?", (key,)).fetchone()
        return dict(r) if r else None

    GAST = 0          # user_id van het gedeelde gastprofiel

    def gast_profiel(self):
        """Profiel voor 'doorgaan zonder account': de oude gegevens zolang de beheerder ze nog
        niet heeft opgeëist (user_id NULL), anders een gedeeld gastprofiel (user_id 0)."""
        for where in ("user_id IS NULL", "user_id = 0"):
            r = self.db.execute(f"SELECT id FROM profiles WHERE {where} ORDER BY id LIMIT 1").fetchone()
            if r:
                return r["id"]
        cur = self.db.execute("INSERT INTO profiles(user_id, naam, api_key, created) VALUES(0, 'Gast', ?, ?)",
                              (secrets.token_urlsafe(24), nu()))
        self.db.commit()
        return cur.lastrowid

    def maak_profiel(self, uid, naam):
        cur = self.db.execute("INSERT INTO profiles(user_id, naam, api_key, created) VALUES(?,?,?,?)",
                              (uid, naam.strip() or "Profiel", secrets.token_urlsafe(24), nu()))
        self.db.commit()
        return cur.lastrowid

    def hernoem_profiel(self, pid, naam):
        self.db.execute("UPDATE profiles SET naam=? WHERE id=?", (naam.strip() or "Profiel", pid))
        self.db.commit()

    def nieuwe_sleutel(self, pid):
        key = secrets.token_urlsafe(24)
        self.db.execute("UPDATE profiles SET api_key=? WHERE id=?", (key, pid))
        self.db.commit()
        return key

    def verwijder_profiel(self, pid):
        for t in ("products", "slices", "documents"):
            self.db.execute(f"DELETE FROM {t} WHERE profile_id=?", (pid,))
        self.db.execute("DELETE FROM kv WHERE key LIKE ?", (f"p{pid}:%",))
        self.db.execute("DELETE FROM profiles WHERE id=?", (pid,))
        for f in DATA_DIR.glob(f"logo_p{pid}.*"):
            f.unlink()
        self.db.commit()

    def claim_weesprofielen(self, uid):
        """Oude gegevens (profiel zonder eigenaar) gaan naar de beheerder."""
        self.db.execute("UPDATE profiles SET user_id=? WHERE user_id IS NULL", (uid,))
        self.db.commit()

    # ---------------------------------------------------------- codes (e-mail)
    def zet_code(self, email, doel, code_hash, verloopt):
        self.db.execute("INSERT OR REPLACE INTO codes(email, doel, code_hash, verloopt, pogingen) VALUES(?,?,?,?,0)",
                        (email.strip(), doel, code_hash, verloopt))
        self.db.commit()

    def code(self, email, doel):
        r = self.db.execute("SELECT * FROM codes WHERE email=? AND doel=?", (email.strip(), doel)).fetchone()
        return dict(r) if r else None

    def code_poging(self, email, doel):
        self.db.execute("UPDATE codes SET pogingen=pogingen+1 WHERE email=? AND doel=?", (email.strip(), doel))
        self.db.commit()

    def wis_code(self, email, doel):
        self.db.execute("DELETE FROM codes WHERE email=? AND doel=?", (email.strip(), doel))
        self.db.commit()

    # ---------------------------------------------------------- logboek
    def log(self, actie, uid=None, pid=None, detail=""):
        self.db.execute("INSERT INTO audit(ts, user_id, profile_id, actie, detail) VALUES(?,?,?,?,?)",
                        (nu(), uid, pid, actie, (detail or "")[:500]))
        self.db.commit()

    def logboek(self, uid=None, limit=300):
        q = "SELECT a.*, u.email FROM audit a LEFT JOIN users u ON u.id=a.user_id"
        args = ()
        if uid:
            q += " WHERE a.user_id=?"
            args = (uid,)
        rows = self.db.execute(q + " ORDER BY a.id DESC LIMIT ?", (*args, limit))
        return [dict(r) for r in rows]

    def tellingen(self, pid):
        return {t: self.db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0]
                for t in ("slices", "products", "documents")}


class Store:
    """Gegevens van één profiel."""

    def __init__(self, database: Database, pid: int):
        self.D = database
        self.db = database.db
        self.pid = int(pid)

    # ---------------------------------------------------------- key/value
    def _get(self, key, default):
        row = self.db.execute("SELECT value FROM kv WHERE key=?", (f"p{self.pid}:{key}",)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return default

    def _set(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES(?, ?)",
                        (f"p{self.pid}:{key}", json.dumps(value, ensure_ascii=False)))
        self.db.commit()

    def settings(self) -> Settings:
        d = self._get("settings", {})
        s = Settings()
        for f in fields(Settings):
            if f.name in d:
                setattr(s, f.name, d[f.name])
        return s

    def save_settings(self, s: Settings):
        self._set("settings", asdict(s))

    def bedrijf(self):
        return {**DEFAULT_BEDRIJF, **self._get("bedrijf", {})}

    def save_bedrijf(self, d):
        self._set("bedrijf", d)

    def app(self):
        return {**DEFAULT_APP, **self._get("app", {})}

    def save_app(self, d):
        self._set("app", d)

    # ---------------------------------------------------------- producten
    def products(self):
        rows = self.db.execute("SELECT * FROM products WHERE profile_id=? ORDER BY naam COLLATE NOCASE",
                               (self.pid,)).fetchall()
        return [{"id": r["id"], "naam": r["naam"], **json.loads(r["data"])} for r in rows]

    def save_product(self, naam, data, pid=None):
        payload = json.dumps(data, ensure_ascii=False)
        today = date.today().isoformat()
        if pid is None:
            row = self.db.execute("SELECT id FROM products WHERE naam=? AND profile_id=?", (naam, self.pid)).fetchone()
            pid = row["id"] if row else None
        if pid and self.db.execute("SELECT 1 FROM products WHERE id=? AND profile_id=?", (pid, self.pid)).fetchone():
            self.db.execute("UPDATE products SET naam=?, data=?, gewijzigd=? WHERE id=? AND profile_id=?",
                            (naam, payload, today, pid, self.pid))
        else:
            cur = self.db.execute("INSERT INTO products(naam, data, gewijzigd, profile_id) VALUES(?,?,?,?)",
                                  (naam, payload, today, self.pid))
            pid = cur.lastrowid
        self.db.commit()
        return pid

    def delete_product(self, pid):
        self.db.execute("DELETE FROM products WHERE id=? AND profile_id=?", (pid, self.pid))
        self.db.commit()

    # ---------------------------------------------------------- documenten
    def documents(self):
        rows = self.db.execute("SELECT * FROM documents WHERE profile_id=? ORDER BY datum DESC, id DESC",
                               (self.pid,)).fetchall()
        return [{"id": r["id"], "soort": r["soort"], "nummer": r["nummer"],
                 "datum": r["datum"], **json.loads(r["data"])} for r in rows]

    def next_number(self, soort):
        app = self.app()
        prefix = app["offerte_prefix"] if soort == "offerte" else app["factuur_prefix"]
        rows = self.db.execute("SELECT nummer FROM documents WHERE soort=? AND profile_id=?",
                               (soort, self.pid)).fetchall()
        hoogste = 0
        for r in rows:
            digits = "".join(ch for ch in r["nummer"] if ch.isdigit())
            if digits:
                hoogste = max(hoogste, int(digits))
        return f"{prefix}{hoogste + 1:06d}"

    def save_document(self, doc):
        data = {k: v for k, v in doc.items() if k not in ("id", "soort", "nummer", "datum")}
        payload = json.dumps(data, ensure_ascii=False)
        if doc.get("id") and self.db.execute("SELECT 1 FROM documents WHERE id=? AND profile_id=?",
                                             (doc["id"], self.pid)).fetchone():
            self.db.execute("UPDATE documents SET soort=?, nummer=?, datum=?, data=? WHERE id=? AND profile_id=?",
                            (doc["soort"], doc["nummer"], doc["datum"], payload, doc["id"], self.pid))
            did = doc["id"]
        else:
            cur = self.db.execute("INSERT INTO documents(soort, nummer, datum, data, profile_id) VALUES(?,?,?,?,?)",
                                  (doc["soort"], doc["nummer"], doc["datum"], payload, self.pid))
            did = cur.lastrowid
        self.db.commit()
        return did

    def delete_document(self, did):
        self.db.execute("DELETE FROM documents WHERE id=? AND profile_id=?", (did, self.pid))
        self.db.commit()

    def document(self, did):
        for d in self.documents():
            if d["id"] == did:
                return d
        return None

    # ---------------------------------------------------------- slices
    def slices(self, limit=200):
        rows = self.db.execute("SELECT * FROM slices WHERE profile_id=? ORDER BY ontvangen DESC, id DESC LIMIT ?",
                               (self.pid, limit)).fetchall()
        return [{"id": r["id"], "ontvangen": r["ontvangen"], **json.loads(r["data"])} for r in rows]

    def add_slice(self, data):
        """Nieuwe slice opslaan. Is hij inhoudelijk gelijk aan een eerdere slice (alleen
        datum/tijd anders), dan wordt die eerdere bijgewerkt in plaats van een nieuwe regel."""
        now = nu()
        fp = slice_fingerprint(data)
        for r in self.db.execute("SELECT id, data FROM slices WHERE profile_id=?", (self.pid,)).fetchall():
            old = json.loads(r["data"])
            if slice_fingerprint(old) == fp:
                old["keer_gesliced"] = int(old.get("keer_gesliced", 1)) + 1
                old["eerste_keer"] = old.get("eerste_keer") or old.get("geexporteerd_op")
                old["geexporteerd_op"] = data.get("geexporteerd_op", now)
                self.db.execute("UPDATE slices SET ontvangen=?, data=? WHERE id=?",
                                (now, json.dumps(old, ensure_ascii=False), r["id"]))
                self.db.commit()
                return r["id"]
        data = {**data, "keer_gesliced": 1}
        cur = self.db.execute("INSERT INTO slices(ontvangen, data, profile_id) VALUES(?, ?, ?)",
                              (now, json.dumps(data, ensure_ascii=False), self.pid))
        self.db.commit()
        return cur.lastrowid

    def dedupe_slices(self):
        """Dubbele slices die al in de database staan samenvoegen."""
        seen = {}
        for r in self.db.execute("SELECT id, ontvangen, data FROM slices WHERE profile_id=? ORDER BY ontvangen, id",
                                 (self.pid,)).fetchall():
            d = json.loads(r["data"])
            fp = slice_fingerprint(d)
            if fp in seen:
                keep_id, keep = seen[fp]
                keep["keer_gesliced"] = int(keep.get("keer_gesliced", 1)) + int(d.get("keer_gesliced", 1))
                keep["eerste_keer"] = keep.get("eerste_keer") or keep.get("geexporteerd_op")
                keep["geexporteerd_op"] = d.get("geexporteerd_op")
                self.db.execute("UPDATE slices SET ontvangen=?, data=? WHERE id=?",
                                (r["ontvangen"], json.dumps(keep, ensure_ascii=False), keep_id))
                self.db.execute("DELETE FROM slices WHERE id=?", (r["id"],))
            else:
                seen[fp] = (r["id"], d)
        self.db.commit()

    def set_object_names(self, namen):
        """Objectnamen nasturen (bambu_export.py vindt ze pas na Ctrl+S of Print).
        Werkt slices van dit profiel bij waarvan alle object-id's in `namen` staan."""
        namen = {str(k): v for k, v in (namen or {}).items() if v}
        n = 0
        for r in self.db.execute("SELECT id, data FROM slices WHERE profile_id=?", (self.pid,)).fetchall():
            d = json.loads(r["data"])
            objs = d.get("objecten") or []
            if not objs or not all(str(o.get("id")) in namen for o in objs):
                continue
            changed = False
            for o in objs:
                if str(o.get("naam", "")).startswith("Object "):
                    o["naam"] = namen[str(o["id"])]
                    changed = True
            if changed:
                self.db.execute("UPDATE slices SET data=? WHERE id=?",
                                (json.dumps(d, ensure_ascii=False), r["id"]))
                n += 1
        self.db.commit()
        return n

    def delete_slice(self, sid):
        self.db.execute("DELETE FROM slices WHERE id=? AND profile_id=?", (sid, self.pid))
        self.db.commit()


def slice_fingerprint(d):
    """Alles wat de print bepaalt, zonder datum/tijd, tijdelijke bestandsnamen en object-id's."""
    def r2(x):
        try:
            return round(float(x), 1)
        except (TypeError, ValueError):
            return None
    key = {
        "project": d.get("project"), "profiel": d.get("process_profiel"), "printer": d.get("printer"),
        "tijd": d.get("printtijd_totaal_s"), "lagen": d.get("lagen"), "gram": r2(d.get("totaal_gram")),
        "fil": sorted((f.get("slot"), f.get("profiel"), (f.get("kleur") or "").upper(), r2(f.get("gram")))
                      for f in d.get("filamenten", [])),
        "obj": sorted((o.get("naam") if not str(o.get("naam", "")).startswith("Object ") else "",
                       r2(o.get("gram"))) for o in d.get("objecten") or []),
    }
    return json.dumps(key, sort_keys=True, default=str)


def document_totalen(doc, btw_pct):
    subtotaal = sum(float(l.get("aantal", 0) or 0) * float(l.get("prijs", 0) or 0)
                    for l in doc.get("regels", []))
    aanpassing = float(doc.get("aanpassingen", 0) or 0)
    korting = float(doc.get("korting", 0) or 0)
    excl = subtotaal + aanpassing - korting
    btw = excl * btw_pct / 100.0
    return {"subtotaal": subtotaal, "aanpassingen": aanpassing, "korting": korting,
            "excl": excl, "btw": btw, "totaal": excl + btw}
