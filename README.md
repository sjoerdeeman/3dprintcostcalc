# Printkosten

Webapp voor 3D-printkosten: kostprijs per print, winstmarge (en omgekeerd), verdiend uurtarief
voor eigen ontwerpen, producten, offertes en facturen. Draait als Docker-container op TrueNAS.
Slices uit Bambu Studio komen automatisch binnen via `tools/bambu_export.py`.

## Mappen

| Pad | Wat |
|---|---|
| `server.py` | Flask-webserver + API |
| `calc.py` | Alle rekenregels |
| `storage.py` | SQLite-database (`/data/printkosten.db` in de container) |
| `templates/`, `static/` | Webinterface |
| `tools/bambu_export.py` | Post-processing script voor Bambu Studio (draait op je pc) |
| `Dockerfile`, `docker-compose.yml` | Container + TrueNAS-installatie |
| `.github/workflows/docker.yml` | Bouwt bij elke push naar `main` een nieuwe image op `ghcr.io` |

## 1. Op GitHub zetten

1. Repository: https://github.com/sjoerdeeman/3dprintcostcalc
2. Elke push naar `main` bouwt automatisch een nieuwe versie.
3. Onder **Actions** verschijnt "Docker image bouwen". Wacht tot hij groen is.
4. Onder **Packages** staat nu `3dprintcostcalc`. Is de repo privé, dan is het package ook privé:
   - óf zet het package op *Public* (Package settings → Change visibility),
   - óf geef TrueNAS een inlog: maak een GitHub token (classic) met alleen `read:packages`
     en voeg in TrueNAS bij **Apps → Configuration → Docker Registries** `ghcr.io` toe met je
     GitHub-gebruikersnaam + dat token.

## 2. Installeren op TrueNAS SCALE

1. Maak een dataset, bijv. `POOL/apps/printkosten` (hier komen de database en het logo).
2. **Apps → Discover Apps → ⋮ → Install via YAML**.
3. Plak `docker-compose.yml` en vervang `/mnt/POOL/...` door het pad van je dataset.
4. Open `http://<truenas-ip>:8095` (of je eigen domein, bijv. `https://3dprints.eeman.duckdns.org`).
   Op `/` staat de welkomstpagina, de rekentool zelf op `/app`, de downloadpagina op `/download`.

## 3. Updaten

Code aanpassen → push naar `main` → GitHub Actions bouwt een nieuwe image →
in TrueNAS bij de app **Edit → Save** (of **Update/Redeploy**). Door `pull_policy: always`
wordt de nieuwste `latest` opgehaald. Je gegevens blijven in de dataset staan.
Het versienummer (datum + commit) staat rechtsboven in de app.

## Inloggen en e-mail

De app werkt met accounts. Zonder account kom je niet in `/app`; de welkomstpagina (`/`) en de
downloadpagina (`/download`) zijn openbaar.

- **Registreren**: e-mailadres + wachtwoord (minimaal 12 tekens, met letters, cijfers en een speciaal
  teken). Je krijgt een mail met een code van 6 cijfers (15 minuten geldig) om je adres te bevestigen.
- **2FA**: in de app bij *Account* aan te zetten met een authenticator-app (QR-code).
- **Profielen**: elk account kan meerdere profielen hebben, elk met eigen instellingen, printers,
  slices, producten en offertes. Accounts zien elkaars gegevens nooit.
- **Beheerder**: alleen het account met het adres uit `ADMIN_EMAIL`. De beheerpagina (`/admin`) werkt
  pas als dat account 2FA aan heeft. Je ziet daar alle accounts, profielen, instellingen en het logboek.
  Bestaande gegevens (van vóór de accounts) komen in het eerste profiel van de beheerder.

Instellen in `docker-compose.yml` (op TrueNAS bij de app: **Edit** → environment):

| Variabele | Voorbeeld | Uitleg |
|---|---|---|
| `ADMIN_EMAIL` | `jij@gmail.com` | Dit adres wordt beheerder. Registreer daarna met dit adres. |
| `SMTP_HOST` | `smtp.gmail.com` | Mailserver voor de codes |
| `SMTP_PORT` | `587` | 587 (STARTTLS) of 465 (SSL) |
| `SMTP_USER` | `jij@gmail.com` | Inlognaam van de mailserver |
| `SMTP_PASSWORD` | *app-wachtwoord* | Bij Gmail: een **app-wachtwoord** (Google-account → Beveiliging → 2-stapsverificatie → App-wachtwoorden) |
| `MAIL_FROM` | `Printkosten <jij@gmail.com>` | Afzender |
| `COOKIE_SECURE` | `1` | Alleen inloggen via https (aanbevolen bij een domein met https) |

Zonder `SMTP_HOST` worden de codes alleen in het log van de container gezet (TrueNAS → app → Logs).

## 4. Bambu Studio koppelen

Zie de pagina **/download** van de app: daar staan het script, `server_url.txt` en de uitleg.

1. Zet `bambu_export.py`, `server_url.txt` (met het adres van de app, bijv.
   `https://3dprints.eeman.duckdns.org` of `http://192.168.1.50:8095`) en `api_key.txt` (de sleutel van
   je profiel: in de app bij *Account*) samen in één map.
2. Regel in Bambu Studio (Process → Others → Post-processing Scripts):
   `"C:\Users\S_eem\AppData\Local\Programs\Python\Python312\python.exe" "C:\...\bambu_export.py";`
3. Slice en druk op **Ctrl+S**: de slice staat in de app onder **Calculatie → Slice uit Bambu Studio**,
   met de objectnamen. Is de server even niet bereikbaar, dan wacht de slice in `PrintLog\_wachtrij`
   en gaat hij bij de volgende slice alsnog mee.
4. Het script werkt zichzelf bij: na elke slice vergelijkt het zich met `/api/script` en haalt het
   zo nodig de nieuwe versie op (`PrintLog\update.log`, vorige versie in `bambu_export.py.bak`).

## Lokaal testen (zonder Docker)

```
py -m pip install flask waitress
py server.py
```
Open http://localhost:8080. De database komt dan in `data/`.

## Rekenregels

- **Filament** = gram × prijs per kg / 1000 (per filament/kleur)
- **Stroom** = minuten / 60 × watt / 1000 × kWh-prijs
- **Afschrijving** = minuten × printerprijs / (levensduur in uren × 60)
- **Foutmarge** = % over (filament + stroom + afschrijving), staffel op gewicht per plaat
- **Kostprijs per stuk** = totaal plaat / stuks per plaat (+ testprints / verwacht aantal verkopen)
- **A. Winstmarge**: prijs = kostprijs × (1 + winst%)
- **B. Vaste prijs**: winst = prijs − kostprijs × aantal; winst% op kostprijs én marge% van verkoopprijs
- **Verdiend uurtarief** (alleen bij zelf ontworpen): winst / ontwerpuren — voor deze bestelling
  en bij het verwachte aantal verkopen. Ontwerptijd telt niet als kosten.

Geen inlog: alleen gebruiken binnen je eigen netwerk.
