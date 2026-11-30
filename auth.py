"""
auth.py - Inloggen: wachtwoordregels, e-mailcodes, 2FA (TOTP) en het versturen van mail.

Instellingen via omgevingsvariabelen (docker-compose op TrueNAS):
  ADMIN_EMAIL     e-mailadres van de beheerder (alleen dat account wordt beheerder)
  SMTP_HOST       bijv. smtp.gmail.com / smtp-relay.brevo.com / smtp.strato.com
  SMTP_PORT       587 (STARTTLS) of 465 (SSL); standaard 587
  SMTP_USER       gebruikersnaam van de mailserver
  SMTP_PASSWORD   wachtwoord / app-wachtwoord van de mailserver
  MAIL_FROM       afzender, bijv. "Printkosten <noreply@jouwdomein.nl>" (standaard SMTP_USER)
Zonder SMTP_HOST worden codes alleen in het serverlog gezet (handig om te testen).
"""

import base64
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import struct
import threading
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from urllib.parse import quote

from werkzeug.security import check_password_hash, generate_password_hash

ADMIN_EMAIL = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
CODE_MINUTEN = 15
CODE_MAX_POGINGEN = 5

# ---------------------------------------------------------------- wachtwoord & e-mail

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def geldig_email(email):
    return bool(EMAIL_RE.match((email or "").strip())) and len(email) <= 254


def wachtwoord_fouten(pw):
    """Minimaal 12 tekens, met letters, cijfers en een speciaal teken."""
    fouten = []
    pw = pw or ""
    if len(pw) < 12:
        fouten.append("minimaal 12 tekens")
    if not re.search(r"[A-Za-z]", pw):
        fouten.append("minstens één letter")
    if not re.search(r"\d", pw):
        fouten.append("minstens één cijfer")
    if not re.search(r"[^A-Za-z0-9]", pw):
        fouten.append("minstens één speciaal teken (zoals ! ? # @ -)")
    return fouten


def hash_wachtwoord(pw):
    return generate_password_hash(pw)          # scrypt met salt (werkzeug)


def check_wachtwoord(pw_hash, pw):
    try:
        return check_password_hash(pw_hash, pw or "")
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------- codes per e-mail

def nieuwe_code():
    return f"{secrets.randbelow(1_000_000):06d}"


def code_hash(email, code):
    return hashlib.sha256(f"{email.strip().lower()}:{code}".encode()).hexdigest()


def code_verloopt():
    return (datetime.now() + timedelta(minutes=CODE_MINUTEN)).isoformat(timespec="seconds")


def code_klopt(rij, email, code):
    """(ok, melding). Controleert verloop, aantal pogingen en de code zelf."""
    if not rij:
        return False, "Er is geen code aangevraagd (of hij is al gebruikt). Vraag een nieuwe aan."
    if datetime.fromisoformat(rij["verloopt"]) < datetime.now():
        return False, "De code is verlopen. Vraag een nieuwe aan."
    if rij["pogingen"] >= CODE_MAX_POGINGEN:
        return False, "Te vaak een verkeerde code ingevuld. Vraag een nieuwe aan."
    if not hmac.compare_digest(rij["code_hash"], code_hash(email, (code or "").strip())):
        return False, "Deze code klopt niet."
    return True, ""


# ---------------------------------------------------------------- 2FA (TOTP, RFC 6238)

def totp_geheim():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _totp(geheim, teller):
    key = base64.b32decode(geheim + "=" * (-len(geheim) % 8))
    h = hmac.new(key, struct.pack(">Q", teller), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


_gebruikte_totp = {}        # (geheim, teller) -> tijd: elke code maar één keer bruikbaar


def totp_klopt(geheim, code, venster=1):
    code = re.sub(r"\s", "", code or "")
    if not geheim or not re.fullmatch(r"\d{6}", code):
        return False
    t = int(time.time() // 30)
    for d in range(-venster, venster + 1):
        if hmac.compare_digest(_totp(geheim, t + d), code):
            sleutel = (geheim, t + d)
            if sleutel in _gebruikte_totp:
                return False
            _gebruikte_totp[sleutel] = time.time()
            for k, v in list(_gebruikte_totp.items()):
                if time.time() - v > 300:
                    del _gebruikte_totp[k]
            return True
    return False


def totp_uri(geheim, email):
    return f"otpauth://totp/Printkosten:{quote(email)}?secret={geheim}&issuer=Printkosten&digits=6&period=30"


def qr_svg(tekst):
    """QR-code als SVG (zonder extra afbeeldingsbibliotheek)."""
    try:
        import qrcode
        import qrcode.image.svg
        img = qrcode.make(tekst, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
        return img.to_string(encoding="unicode")
    except Exception:
        return ""


# ---------------------------------------------------------------- remmen op raden

class Rem:
    """Te veel mislukte pogingen per sleutel (e-mail/IP) -> even geblokkeerd."""

    def __init__(self, max_fout=5, minuten=15):
        self.max, self.duur, self.fouten, self.lock = max_fout, minuten * 60, {}, threading.Lock()

    def geblokkeerd(self, sleutel):
        with self.lock:
            lijst = [t for t in self.fouten.get(sleutel, []) if time.time() - t < self.duur]
            self.fouten[sleutel] = lijst
            return len(lijst) >= self.max

    def fout(self, sleutel):
        with self.lock:
            self.fouten.setdefault(sleutel, []).append(time.time())

    def reset(self, sleutel):
        with self.lock:
            self.fouten.pop(sleutel, None)


# ---------------------------------------------------------------- mail

def mail_ingesteld():
    return bool(os.environ.get("SMTP_HOST"))


def stuur_mail(aan, onderwerp, tekst):
    """Verstuurt een mail. Zonder SMTP-instellingen: alleen in het serverlog (om te testen)."""
    host = os.environ.get("SMTP_HOST")
    if not host:
        print(f"[mail niet ingesteld] aan {aan}: {onderwerp}\n{tekst}", flush=True)
        return True
    port = int(os.environ.get("SMTP_PORT") or 587)
    user, pw = os.environ.get("SMTP_USER", ""), os.environ.get("SMTP_PASSWORD", "")
    msg = EmailMessage()
    msg["From"] = os.environ.get("MAIL_FROM") or user
    msg["To"] = aan
    msg["Subject"] = onderwerp
    msg.set_content(tekst)
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=15) as s:
                if user:
                    s.login(user, pw)
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=15) as s:
                s.starttls()
                if user:
                    s.login(user, pw)
                s.send_message(msg)
        return True
    except Exception as e:
        print(f"[mail mislukt] aan {aan}: {e}", flush=True)
        return False


def mail_code(aan, code, doel):
    if doel == "bevestigen":
        onderwerp = f"Je bevestigingscode voor Printkosten: {code}"
        intro = "Welkom bij Printkosten! Vul deze code in om je e-mailadres te bevestigen:"
    else:
        onderwerp = f"Code om je wachtwoord te herstellen: {code}"
        intro = "Je hebt gevraagd om je wachtwoord van Printkosten te herstellen. Je code:"
    tekst = (f"{intro}\n\n    {code}\n\nDe code is {CODE_MINUTEN} minuten geldig.\n\n"
             "Heb je dit niet zelf aangevraagd? Dan kun je deze mail negeren.\n")
    return stuur_mail(aan, onderwerp, tekst)
