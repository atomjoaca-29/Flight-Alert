import os
import sqlite3
import time
import requests

KIWI_KEY = os.environ["KIWI_KEY"]
TG_TOKEN = os.environ["TG_TOKEN"]
TG_CHAT = os.environ["TG_CHAT"]
MAX_PRICE = int(os.environ.get("MAX_PRICE", "450"))   # EUR, dus-intors
TEST = os.environ.get("TEST_MODE") == "true"          # in test nu se salveaza nimic

FROM = "CPH,BLL,AAL"                                  # Copenhaga, Billund, Aalborg
COUNTRIES = ["VN", "TH", "ID", "CN", "JP"]            # Vietnam, Thailanda, Indonezia, China, Japonia

db = sqlite3.connect("prices.db")
db.execute("create table if not exists p(ts int, c text, price real)")
db.execute("create table if not exists a(c text primary key, price real)")


def cheapest(country):
    r = requests.get(
        "https://tequila-api.kiwi.com/v2/search",
        headers={"apikey": KIWI_KEY},
        params={
            "fly_from": FROM,
            "fly_to": country,
            "date_from": "01/01/2027",
            "date_to": "31/12/2027",
            "nights_in_dst_from": 14,
            "nights_in_dst_to": 60,
            "flight_type": "round",
            "max_stopovers": 1,
            "adults": 1,
            "curr": "EUR",
            "price_to": MAX_PRICE,
            "sort": "price",
            "limit": 1,
        },
        timeout=60,
    )
    r.raise_for_status()
    data = r.json().get("data", [])
    return data[0] if data else None


def notify(text):
    requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
        data={"chat_id": TG_CHAT, "text": text},
        timeout=30,
    )


for c in COUNTRIES:
    try:
        o = cheapest(c)
    except Exception as e:
        print(f"[{c}] eroare: {e}")
        continue

    if not o:
        print(f"[{c}] nimic sub {MAX_PRICE} EUR")
        continue

    price = o["price"]
    print(f"[{c}] cel mai ieftin: {price} EUR")

    last = db.execute("select price from a where c=?", (c,)).fetchone()
    is_new_low = last is None or price < last[0] * 0.97

    if TEST or is_new_low:
        notify(
            f"✈️ {o['cityFrom']} → {o['cityTo']} ({o['countryTo']['name']})\n"
            f"{price:.0f} € dus-intors\n"
            f"Plecare: {o['local_departure'][:10]}\n"
            f"{o['deep_link']}"
        )

    if not TEST:
        db.execute("insert into p values(?,?,?)", (int(time.time()), c, price))
        if is_new_low:
            db.execute("insert or replace into a values(?,?)", (c, price))
        db.commit()
