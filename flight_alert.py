import os
import sqlite3
import time
from datetime import date

import requests

TP_TOKEN = os.environ["TP_TOKEN"]
TG_TOKEN = os.environ["TG_TOKEN"]
TG_CHAT = os.environ["TG_CHAT"]
MAX_PRICE = int(os.environ.get("MAX_PRICE", "450"))   # EUR, dus-intors
TEST = os.environ.get("TEST_MODE") == "true"          # in test nu se salveaza nimic

ORIGIN = "CPH"                                        # adauga si BLL/AAL daca vrei (mai multe cereri)
MIN_NIGHTS, MAX_NIGHTS = 10, 60                       # durata sejurului
YEAR = 2027

# destinatii (coduri de oras/aeroport Aviasales) pe tara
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
            if t["price"] > MAX_PRICE:
                continue
            if best is None or t["price"] < best["price"]:
                best = dict(t, dest=dest, nights=n)
        time.sleep(0.3)
    return best


def notify(text):
    requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
        data={"chat_id": TG_CHAT, "text": text},
        timeout=30,
    )


for country, dests in DEST.items():
    best = None
    for d in dests:
        try:
            o = best_for(d)
        except Exception as e:
            print(f"[{country}/{d}] eroare: {e}")
            continue
        if o and (best is None or o["price"] < best["price"]):
            best = o

    if not best:
        print(f"[{country}] nimic sub {MAX_PRICE} EUR")
        continue

    price = best["price"]
    print(f"[{country}] cel mai ieftin: {price} EUR ({best['dest']})")

    last = db.execute("select price from a where c=?", (country,)).fetchone()
    is_new_low = last is None or price < last[0] * 0.97

    if TEST or is_new_low:
        notify(
            f"✈️ {ORIGIN} → {best['dest']} ({country})\n"
            f"{price:.0f} € dus-intors, {best['nights']} nopti\n"
            f"Plecare: {best['departure_at'][:10]}  Intoarcere: {best['return_at'][:10]}\n"
            f"https://www.aviasales.com{best['link']}\n"
            f"(pret din cache, verifica pe link)"
        )

    if not TEST:
        db.execute("insert into p values(?,?,?)", (int(time.time()), country, price))
        if is_new_low:
            db.execute("insert or replace into a values(?,?)", (country, price))
        db.commit()
