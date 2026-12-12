"""
Cauta zboruri cu escala 'facuta de tine': CPH -> hub (ex. Istanbul) -> Asia,
cu bilete SEPARATE, cu 1-3 zile de sedere in hub, si compara cu zborul direct.
"""
import html
import os
import re
import sqlite3
import time
from datetime import date, timedelta

import requests

TP_TOKEN = os.environ["TP_TOKEN"]
TG_TOKEN = os.environ["TG_TOKEN"]
TG_CHAT = os.environ["TG_CHAT"]
MAX_PRICE = int(os.environ.get("MAX_PRICE", "450"))   # EUR, total dus-intors
TEST = os.environ.get("TEST_MODE") == "true"
EVENT = os.environ.get("GITHUB_EVENT_NAME", "")
SHOW_ALL = TEST or EVENT == "workflow_dispatch"
SCHEDULED_SUMMARY = True      # True = mesaj la fiecare rulare automata (o data pe zi)

ORIGIN = "CPH"
YEAR = 2027
MIN_NIGHTS, MAX_NIGHTS = 10, 60          # sedere in Asia
GAP_MIN, GAP_MAX = 1, 3                  # zile de sedere in hub intre zboruri
TOP_N = 6                                # cate variante apar in mesaj (6 = incape intr-un singur mesaj)

HUBS = {"IST": "Istanbul", "DOH": "Doha", "DXB": "Dubai"}
DESTS = {
    "SGN": "Vietnam", "HAN": "Vietnam",
    "BKK": "Thailanda", "HKT": "Thailanda",
    "DPS": "Indonezia", "CGK": "Indonezia",
    "BJS": "China", "SHA": "China",
    "TYO": "Japonia", "OSA": "Japonia",
}

URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
SITE = "https://www.aviasales.com"
print(f"Mod: EVENT={EVENT!r}, TEST={TEST}, SHOW_ALL={SHOW_ALL}, plafon={MAX_PRICE}")


def get_json(params):
    for attempt in range(5):
        r = requests.get(URL, headers={"X-Access-Token": TP_TOKEN}, params=params, timeout=30)
        if r.status_code == 429:
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("prea multe cereri (429)")


_cache = {}


def one_way(o, d):
    """{data: (pret, link)} cu cel mai ieftin zbor one-way pentru fiecare zi din 2027."""
    key = (o, d)
    if key in _cache:
        return _cache[key]
    best = {}
    for m in range(1, 13):
        j = get_json({
            "origin": o, "destination": d,
            "departure_at": f"{YEAR}-{m:02d}",
            "one_way": "true", "unique": "false", "direct": "false",
            "sorting": "price", "currency": "eur", "limit": 100,
        })
        for t in j.get("data", []):
            try:
                dt = date.fromisoformat(t["departure_at"][:10])
            except Exception:
                continue
            if dt not in best or t["price"] < best[dt][0]:
                best[dt] = (t["price"], t["link"])
        time.sleep(0.25)
    _cache[key] = best
    print(f"  {o}->{d}: {len(best)} zile cu preturi")
    return best


def short_url(o, d, dt, cached_link):
    """Link scurt de cautare Aviasales: ORIGINE + ZZLL + DESTINATIE + 1 adult (cautare live)."""
    if dt.month == 12 and dt.day >= 12:      # DDMM ar fi inteles ca anul acesta; folosim linkul lung
        return SITE + cached_link
    return f"{SITE}/search/{o}{dt.day:02d}{dt.month:02d}{d}1"


def leg(o, d, dt, pl):
    return {"from": o, "to": d, "date": dt, "price": pl[0], "url": short_url(o, d, dt, pl[1])}


def best_combo(hub, dst):
    a = one_way(ORIGIN, hub)   # CPH -> hub
    b = one_way(hub, dst)      # hub -> Asia
    c = one_way(dst, hub)      # Asia -> hub
    e = one_way(hub, ORIGIN)   # hub -> CPH
    if not (a and b and c and e):
        return None

    outs = {}   # data zborului hub->Asia: (total dus, leg1, leg2, zile_in_hub)
    for d2, pl2 in b.items():
        cands = [(a[d2 - timedelta(g)][0], d2 - timedelta(g), g)
                 for g in range(GAP_MIN, GAP_MAX + 1) if d2 - timedelta(g) in a]
        if cands:
            p1, d1, g = min(cands)
            outs[d2] = (p1 + pl2[0], leg(ORIGIN, hub, d1, a[d1]), leg(hub, dst, d2, pl2), g)

    backs = {}  # data zborului Asia->hub: (total intors, leg3, leg4, zile_in_hub)
    for d3, pl3 in c.items():
        cands = [(e[d3 + timedelta(g)][0], d3 + timedelta(g), g)
                 for g in range(GAP_MIN, GAP_MAX + 1) if d3 + timedelta(g) in e]
        if cands:
            p4, d4, g = min(cands)
            backs[d3] = (pl3[0] + p4, leg(dst, hub, d3, pl3), leg(hub, ORIGIN, d4, e[d4]), g)

    best = None
    for d2, o in outs.items():
        for d3, bk in backs.items():
            n = (d3 - d2).days
            if MIN_NIGHTS <= n <= MAX_NIGHTS:
                total = o[0] + bk[0]
                if best is None or total < best["total"]:
                    best = {"hub": hub, "dst": dst, "total": total, "nights": n,
                            "legs": [o[1], o[2], bk[1], bk[2]],
                            "gap_out": o[3], "gap_back": bk[3]}
    return best


def direct_price(dst):
    """Ultimul pret direct dus-intors salvat de scriptul principal (prices.db), daca exista."""
    if not os.path.exists("prices.db"):
        return None
    try:
        db = sqlite3.connect("prices.db")
        row = db.execute("select price from p where c=? order by ts desc limit 1", (dst,)).fetchone()
        return row[0] if row else None
    except Exception:
        return None


# ---------- Telegram ----------
def _send(text):
    r = requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
        data={"chat_id": TG_CHAT, "text": text, "parse_mode": "HTML",
              "disable_web_page_preview": "true"},
        timeout=30,
    )
    if r.ok:
        print("Telegram: mesaj trimis")
    else:
        print(f"Telegram: EROARE {r.status_code}: {r.text}")
        raise SystemExit(1)


def visible_len(t):
    return len(html.unescape(re.sub(r"<[^>]+>", "", t)))


MAX_SRC = 3500   # limita si pentru lungimea cu tot cu linkuri (Telegram: ENTITIES_TOO_LONG)


def too_big(t):
    return visible_len(t) > 3800 or len(t) > MAX_SRC


def notify(text):
    if not too_big(text):
        _send(text)
        return
    chunk = ""
    for block in text.split("\n\n"):
        if chunk and too_big(f"{chunk}\n\n{block}"):
            _send(chunk)
            chunk = block
        else:
            chunk = f"{chunk}\n\n{block}" if chunk else block
    if chunk:
        _send(chunk)


def link(l):
    url = html.escape(l["url"], quote=True)
    return f'<a href="{url}">{l["from"]}→{l["to"]} {l["date"].strftime("%d.%m")} · {l["price"]:.0f}€</a>'


def fmt(i, r):
    ok = "✅" if r["total"] <= MAX_PRICE else "▫️"
    dp = direct_price(r["dst"])
    cmp_ = f" (direct: {dp:.0f} €)" if dp else ""
    l1, l2, l3, l4 = r["legs"]
    return (
        f"{i}. {ok} <b>{ORIGIN} → {r['hub']} → {r['dst']}</b> ({DESTS[r['dst']]}): "
        f"<b>{r['total']:.0f} €</b>{cmp_}, {r['nights']} nopti in Asia\n"
        f"   Dus: {link(l1)} + {r['gap_out']}z in {HUBS[r['hub']]} + {link(l2)}\n"
        f"   Intors: {link(l3)} + {r['gap_back']}z in {HUBS[r['hub']]} + {link(l4)}"
    )


# ---------- main ----------
results = []
for hub in HUBS:
    for dst in DESTS:
        try:
            r = best_combo(hub, dst)
        except Exception as e:
            print(f"[{hub}/{dst}] eroare: {e}")
            continue
        if r:
            print(f"[{hub}/{dst}] total {r['total']:.0f} EUR")
            results.append(r)
        else:
            print(f"[{hub}/{dst}] nu s-a gasit combinatie valida")

results.sort(key=lambda r: r["total"])
under = [r for r in results if r["total"] <= MAX_PRICE]

if SHOW_ALL or SCHEDULED_SUMMARY:
    if not results:
        notify(f"❌ Nu am gasit nicio varianta cu escala (bilete separate) din {ORIGIN} in {YEAR}.")
    else:
        if under:
            head = f"🔀 Am gasit {len(under)} variante cu escala sub {MAX_PRICE} € (bilete separate)"
        else:
            head = (f"❌ Nicio varianta cu escala sub {MAX_PRICE} €.\n"
                    f"Cele mai ieftine (bilete separate, {GAP_MIN}-{GAP_MAX} zile in hub):")
        body = "\n\n".join(fmt(i, r) for i, r in enumerate(results[:TOP_N], 1))
        foot = ("\n\n⚠️ Bilete separate: daca un zbor intarzie, nu esti protejat. "
                "Verifica bagajul si conditiile de intrare in fiecare tara. "
                "Preturi din cache, verifica pe link.")
        notify(f"{head}\n\n{body}{foot}")
elif under:
    body = "\n\n".join(fmt(i, r) for i, r in enumerate(under[:TOP_N], 1))
    notify(f"🔔 Variante cu escala sub {MAX_PRICE} €\n\n{body}")
else:
    print("Niciun mesaj trimis: nimic sub plafon")
