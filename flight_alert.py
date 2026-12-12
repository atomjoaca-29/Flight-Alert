import html
import os
import re
import sqlite3
import time
from datetime import date

import requests

TP_TOKEN = os.environ["TP_TOKEN"]
TG_TOKEN = os.environ["TG_TOKEN"]
TG_CHAT = os.environ["TG_CHAT"]
MAX_PRICE = int(os.environ.get("MAX_PRICE", "450"))   # EUR, dus-intors
TEST = os.environ.get("TEST_MODE") == "true"          # in test nu se salveaza nimic
EVENT = os.environ.get("GITHUB_EVENT_NAME", "")      # setat automat de GitHub: schedule / workflow_dispatch

# La rulare manuala (sau test) trimite MEREU lista completa, chiar daca nu e nimic sub plafon.
SHOW_ALL = TEST or EVENT == "workflow_dispatch"
# La rulare automata: False = mesaj doar cand apare un pret nou sub plafon;
#                     True  = mesaj la fiecare rulare (cu cele mai ieftine variante)
SCHEDULED_SUMMARY = False

print(f"Mod: EVENT={EVENT!r}, TEST={TEST}, SHOW_ALL={SHOW_ALL}, plafon={MAX_PRICE}")

ORIGIN = "CPH"                                        # adauga si BLL/AAL daca vrei (mai multe cereri)
MIN_NIGHTS, MAX_NIGHTS = 10, 60                       # durata sejurului
YEAR = 2027

DEST = {
    "Vietnam": ["SGN", "HAN", "DAD"],
    "Thailanda": ["BKK", "HKT", "CNX"],
    "Indonezia": ["DPS", "CGK"],
    "China": ["BJS", "SHA", "CAN"],
    "Japonia": ["TYO", "OSA"],
}

URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"

db = sqlite3.connect("prices.db")
db.execute("create table if not exists p(ts int, c text, price real)")
db.execute("create table if not exists a(c text primary key, price real)")


def nights(t):
    try:
        d1 = date.fromisoformat(t["departure_at"][:10])
        d2 = date.fromisoformat(t["return_at"][:10])
        return (d2 - d1).days
    except Exception:
        return None


def best_for(dest):
    """Cel mai ieftin dus-intors catre dest in 2027 (fara plafon de pret)."""
    best = None
    for m in range(1, 13):
        r = requests.get(
            URL,
            headers={"X-Access-Token": TP_TOKEN},
            params={
                "origin": ORIGIN,
                "destination": dest,
                "departure_at": f"{YEAR}-{m:02d}",
                "one_way": "false",
                "unique": "false",
                "direct": "false",
                "sorting": "price",
                "currency": "eur",
                "limit": 30,
            },
            timeout=30,
        )
        r.raise_for_status()
        for t in r.json().get("data", []):
            n = nights(t)
            if n is None or not (MIN_NIGHTS <= n <= MAX_NIGHTS):
                continue
            if best is None or t["price"] < best["price"]:
                best = dict(t, nights=n)
        time.sleep(0.3)
    return best


def _send(text):
    r = requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
        data={
            "chat_id": TG_CHAT,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        },
        timeout=30,
    )
    if r.ok:
        print("Telegram: mesaj trimis")
    else:
        print(f"Telegram: EROARE {r.status_code}: {r.text}")
        raise SystemExit(1)


def visible_len(t):
    """Telegram numara doar textul vizibil (fara tagurile HTML si fara adresele din href)."""
    return len(html.unescape(re.sub(r"<[^>]+>", "", t)))


def notify(text):
    """Un singur mesaj; daca depaseste limita Telegram (4096) se imparte pe blocuri."""
    if visible_len(text) <= 3800:
        _send(text)
        return
    chunk = ""
    for block in text.split("\n\n"):
        if chunk and visible_len(chunk) + visible_len(block) + 2 > 3800:
            _send(chunk)
            chunk = block
        else:
            chunk = f"{chunk}\n\n{block}" if chunk else block
    if chunk:
        _send(chunk)


def line(d, o):
    ok = "✅" if o["price"] <= MAX_PRICE else "▫️"
    stops = ""
    if o.get("transfers") is not None and o.get("return_transfers") is not None:
        stops = f" | escale {o['transfers']}+{o['return_transfers']}"
    url = html.escape(f"https://www.aviasales.com{o['link']}", quote=True)
    return (
        f"{ok} <b>{d}</b>: {o['price']:.0f} € | {o['nights']} nopti{stops} | "
        f"{o['departure_at'][:10]} → {o['return_at'][:10]} "
        f'<a href="{url}">link</a>'
    )


def build_message(rows, header):
    out = [header]
    current = None
    for country, d, o in sorted(rows, key=lambda x: (x[0], x[2]["price"])):
        if country != current:
            out.append(f"\n<b>{country}</b>")
            current = country
        out.append(line(d, o))
    out.append("\n✅ = sub plafon | preturi din cache, verifica pe link")
    return "\n".join(out)


# 1) strange cel mai ieftin zbor pe fiecare destinatie
found = []  # (tara, cod_destinatie, oferta)
for country, dests in DEST.items():
    for d in dests:
        try:
            o = best_for(d)
        except Exception as e:
            print(f"[{country}/{d}] eroare: {e}")
            continue
        if o:
            print(f"[{country}/{d}] {o['price']} EUR")
            found.append((country, d, o))
        else:
            print(f"[{country}/{d}] nimic in cache")

# 2) ce e nou sub plafon fata de ultima alerta
new_cheap = []
for country, d, o in found:
    if o["price"] <= MAX_PRICE:
        last = db.execute("select price from a where c=?", (d,)).fetchone()
        if last is None or o["price"] < last[0] * 0.97:
            new_cheap.append((country, d, o))

under = [x for x in found if x[2]["price"] <= MAX_PRICE]
cheapest = min(found, key=lambda x: x[2]["price"]) if found else None

# 3) un singur mesaj
if SHOW_ALL or SCHEDULED_SUMMARY:
    if not found:
        notify(f"❌ Nu am gasit niciun zbor in cache din {ORIGIN} pentru {YEAR} "
               f"(nici peste {MAX_PRICE} €).")
    else:
        if under:
            header = f"✈️ Am gasit {len(under)} destinatii sub {MAX_PRICE} € (din {ORIGIN}, {YEAR})"
        else:
            header = (f"❌ Nu am gasit niciun zbor sub {MAX_PRICE} €.\n"
                      f"Cele mai ieftine variante din {ORIGIN} ({YEAR}):")
        header += f"\nCel mai ieftin: {cheapest[2]['price']:.0f} € → {cheapest[1]}"
        notify(build_message(found, header))
elif new_cheap:
    notify(build_message(new_cheap, f"🔔 Pret nou sub {MAX_PRICE} € (din {ORIGIN}, {YEAR})"))

if not (SHOW_ALL or SCHEDULED_SUMMARY or new_cheap):
    print("Niciun mesaj trimis: rulare automata si nu exista pret nou sub plafon")

# 4) salveaza istoricul
if not TEST:
    now = int(time.time())
    for country, d, o in found:
        db.execute("insert into p values(?,?,?)", (now, d, o["price"]))
    for country, d, o in new_cheap:
        db.execute("insert or replace into a values(?,?)", (d, o["price"]))
    db.commit()
