"""
storage.py - Opslag in een SQLite-database naast het programma.
"""

import json
import os
import sqlite3
from dataclasses import asdict, fields
from datetime import date
from pathlib import Path

from calc import Settings

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "printkosten.db"

DEFAULT_BEDRIJF = {
    "naam": "Eeswa Prints",
    "adres": "Moeloedroeloe 23",
    "postcode_plaats": "1337EZ Thoeloe",
    "telefoon": "(+31) 06 420 69 69",
    "email": "",
    "kvk": "",
    "btw_nr": "",
    "iban": "",
    "logo": "",
}

DEFAULT_APP = {
    "offerte_geldig_dagen": 30,
    "betaaltermijn_dagen": 14,
    "offerte_prefix": "O-",
    "factuur_prefix": "F-",
}


class Store:
    def __init__(self, path=DB_PATH):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                naam TEXT NOT NULL,
                data TEXT NOT NULL,
                gewijzigd TEXT
            );
            CREATE TABLE IF NOT EXISTS slices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ontvangen TEXT NOT NULL,
                data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                soort TEXT NOT NULL,          -- 'offerte' of 'factuur'
                nummer TEXT NOT NULL,
                datum TEXT NOT NULL,
                data TEXT NOT NULL
            );
        """)
        self.db.commit()

    # ---------------------------------------------------------- key/value
    def _get(self, key, default):
        row = self.db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return default

    def _set(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES(?, ?)",
                        (key, json.dumps(value, ensure_ascii=False)))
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
        rows = self.db.execute("SELECT * FROM products ORDER BY naam COLLATE NOCASE").fetchall()
        return [{"id": r["id"], "naam": r["naam"], **json.loads(r["data"])} for r in rows]

    def save_product(self, naam, data, pid=None):
        payload = json.dumps(data, ensure_ascii=False)
        today = date.today().isoformat()
        if pid is None:
            row = self.db.execute("SELECT id FROM products WHERE naam=?", (naam,)).fetchone()
            pid = row["id"] if row else None
        if pid:
            self.db.execute("UPDATE products SET naam=?, data=?, gewijzigd=? WHERE id=?",
                            (naam, payload, today, pid))
        else:
            cur = self.db.execute("INSERT INTO products(naam, data, gewijzigd) VALUES(?,?,?)",
                                  (naam, payload, today))
            pid = cur.lastrowid
        self.db.commit()
        return pid

    def delete_product(self, pid):
        self.db.execute("DELETE FROM products WHERE id=?", (pid,))
        self.db.commit()

    # ---------------------------------------------------------- documenten
    def documents(self):
        rows = self.db.execute("SELECT * FROM documents ORDER BY datum DESC, id DESC").fetchall()
        return [{"id": r["id"], "soort": r["soort"], "nummer": r["nummer"],
                 "datum": r["datum"], **json.loads(r["data"])} for r in rows]

    def next_number(self, soort):
        app = self.app()
        prefix = app["offerte_prefix"] if soort == "offerte" else app["factuur_prefix"]
        rows = self.db.execute("SELECT nummer FROM documents WHERE soort=?", (soort,)).fetchall()
        hoogste = 0
        for r in rows:
            digits = "".join(ch for ch in r["nummer"] if ch.isdigit())
            if digits:
                hoogste = max(hoogste, int(digits))
        return f"{prefix}{hoogste + 1:06d}"

    def save_document(self, doc):
        data = {k: v for k, v in doc.items() if k not in ("id", "soort", "nummer", "datum")}
        payload = json.dumps(data, ensure_ascii=False)
        if doc.get("id"):
            self.db.execute("UPDATE documents SET soort=?, nummer=?, datum=?, data=? WHERE id=?",
                            (doc["soort"], doc["nummer"], doc["datum"], payload, doc["id"]))
            did = doc["id"]
        else:
            cur = self.db.execute("INSERT INTO documents(soort, nummer, datum, data) VALUES(?,?,?,?)",
                                  (doc["soort"], doc["nummer"], doc["datum"], payload))
            did = cur.lastrowid
        self.db.commit()
        return did

    def delete_document(self, did):
        self.db.execute("DELETE FROM documents WHERE id=?", (did,))
        self.db.commit()


    # ---------------------------------------------------------- slices
    def slices(self, limit=200):
        rows = self.db.execute("SELECT * FROM slices ORDER BY ontvangen DESC, id DESC LIMIT ?", (limit,)).fetchall()
        return [{"id": r["id"], "ontvangen": r["ontvangen"], **json.loads(r["data"])} for r in rows]

    def add_slice(self, data):
        """Nieuwe slice opslaan. Is hij inhoudelijk gelijk aan een eerdere slice (alleen
        datum/tijd anders), dan wordt die eerdere bijgewerkt in plaats van een nieuwe regel."""
        from datetime import datetime
        now = datetime.now().isoformat(timespec="seconds")
        fp = slice_fingerprint(data)
        for r in self.db.execute("SELECT id, data FROM slices").fetchall():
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
        cur = self.db.execute("INSERT INTO slices(ontvangen, data) VALUES(?, ?)",
                              (now, json.dumps(data, ensure_ascii=False)))
        self.db.commit()
        return cur.lastrowid

    def dedupe_slices(self):
        """Eenmalig: dubbele slices die al in de database staan samenvoegen."""
        seen = {}
        for r in self.db.execute("SELECT id, ontvangen, data FROM slices ORDER BY ontvangen, id").fetchall():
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
        """Objectnamen nasturen (bambu_export.py vindt ze pas na Print/Verzenden).
        Werkt slices bij waarvan alle object-id's in `namen` staan."""
        namen = {str(k): v for k, v in (namen or {}).items() if v}
        n = 0
        for r in self.db.execute("SELECT id, data FROM slices").fetchall():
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
        self.db.execute("DELETE FROM slices WHERE id=?", (sid,))
        self.db.commit()

    def document(self, did):
        for d in self.documents():
            if d["id"] == did:
                return d
        return None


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
