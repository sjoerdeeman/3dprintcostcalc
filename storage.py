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
        rows = self.db.execute("SELECT * FROM slices ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"id": r["id"], "ontvangen": r["ontvangen"], **json.loads(r["data"])} for r in rows]

    def add_slice(self, data):
        from datetime import datetime
        cur = self.db.execute("INSERT INTO slices(ontvangen, data) VALUES(?, ?)",
                              (datetime.now().isoformat(timespec="seconds"),
                               json.dumps(data, ensure_ascii=False)))
        self.db.commit()
        return cur.lastrowid

    def delete_slice(self, sid):
        self.db.execute("DELETE FROM slices WHERE id=?", (sid,))
        self.db.commit()

    def document(self, did):
        for d in self.documents():
            if d["id"] == did:
                return d
        return None


def document_totalen(doc, btw_pct):
    subtotaal = sum(float(l.get("aantal", 0) or 0) * float(l.get("prijs", 0) or 0)
                    for l in doc.get("regels", []))
    aanpassing = float(doc.get("aanpassingen", 0) or 0)
    korting = float(doc.get("korting", 0) or 0)
    excl = subtotaal + aanpassing - korting
    btw = excl * btw_pct / 100.0
    return {"subtotaal": subtotaal, "aanpassingen": aanpassing, "korting": korting,
            "excl": excl, "btw": btw, "totaal": excl + btw}
