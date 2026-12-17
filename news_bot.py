"""Gold / Bitcoin / Ethereum price-move alerts to Telegram. Standard library only."""
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import mktime_tz, parsedate_tz

# ---------- SETTINGS: edit these ----------
# name: (Coinbase product, % move in 1 hour that triggers an alert, news search, words)
MARKETS = {
    "Bitcoin": ("BTC-USD", 1.0, "bitcoin price", r"\b(bitcoin|btc)\b"),
    "Ethereum": ("ETH-USD", 1.5, "ethereum price", r"\b(ethereum|ether|eth)\b"),
    # PAXG is a gold-backed token: close to XAUUSD, but not exactly the same
    "Gold": ("PAXG-USD", 0.5, "gold price", r"\b(gold|xau|bullion)\b"),
}
QUIET_START, QUIET_END = 23, 7  # IST hours: messages arrive without sound
REPEAT_AFTER = 3600             # seconds before the same alert can repeat
STATE_FILE = "seen.json"
API = "https://api.exchange.coinbase.com/products"

# News: name: (search, words the headline must contain)
NEWS = {
    "Bitcoin": ("bitcoin", r"\b(bitcoin|btc)\b"),
    "Ethereum": ("ethereum", r"\b(ethereum|ether|eth)\b"),
    "Gold": ("gold price OR XAUUSD", r"\b(gold|xau|xauusd|bullion)\b"),
    "Fed / US data": ("Federal Reserve OR FOMC OR US inflation OR US jobs report",
                      r"\b(fed|fomc|federal reserve|cpi|inflation|payrolls|jobs report)\b"),
}
# Extra feeds that are filtered with the same words
EXTRA_FEEDS = {"Bitcoin": ["https://www.coindesk.com/arc/outboundfeeds/rss/"]}
SEND_ALL_NEWS = False  # True = every headline, not only important ones (very noisy)
IMPORTANT = (r"\b(crash|plunge|surge|soar|rall(y|ie)|slump|tumble|jump|drop|fall|sink|rise|gain|"
             r"record|all.time high|breakout|liquidat|whale|etf|inflow|outflow|sec|regulat|ban|"
             r"approv|lawsuit|hack|exploit|fed|fomc|rate (cut|hike)|interest rate|cpi|inflation|"
             r"payrolls|tariff|sanction|war|central bank|buys|sells|upgrade|bankrupt)(s|es|d|ed|ing|e|ion|ions)?\b")
MAX_NEWS_AGE = 6 * 3600
MAX_NEWS_PER_RUN = 10  # per market
# ------------------------------------------


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (price-bot)"})
    with urllib.request.urlopen(req, timeout=20) as res:
        return res.read()


def price_move(product, now):
    """Return (latest price, % change over about one hour)."""
    # Candles are [time, low, high, open, close, volume]
    candles = sorted(json.loads(fetch(f"{API}/{product}/candles?granularity=300")), reverse=True)
    if now - candles[0][0] > 1800:
        raise ValueError("price data is stale")
    price = candles[0][4]
    old = next(c[4] for c in candles if c[0] <= candles[0][0] - 3600)
    return price, (price - old) / old * 100


def buyer_share(product):
    """% of recent traded volume where the buyer was the aggressor."""
    trades = json.loads(fetch(f"{API}/{product}/trades?limit=1000"))
    total = sum(float(t["size"]) for t in trades)
    # Coinbase reports the resting order's side, so "sell" means a market BUY
    bought = sum(float(t["size"]) for t in trades if t["side"] == "sell")
    return round(bought / total * 100)


def headlines(query, words, now):
    q = urllib.parse.quote(query + " when:1d")
    url = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
    found = []
    for item in ET.fromstring(fetch(url)).iter("item"):
        title, link = item.findtext("title", ""), item.findtext("link", "")
        date = parsedate_tz(item.findtext("pubDate", ""))
        if date and now - mktime_tz(date) < 6 * 3600 and re.search(words, title, re.I):
            found.append((mktime_tz(date), title, link))
    return sorted(found, reverse=True)[:3]


UP = r"\b(surg|soar|rall|jump|ris|gain|climb|rebound|inflow|record high|all.time high|bullish|breakout|approv)\w*"
DOWN = r"\b(crash|plung|slump|tumbl|drop|fall|sink|slid|outflow|hack|exploit|lawsuit|bearish|liquidat|record low|ban(s|ned)?\b)\w*"
UNSURE = r"\?|\b(could|may|might|will|if|not|no|fail\w*|despite|predict\w*|forecast\w*)\b"


def label(market, title):
    """Tone of the headline's wording. Only labels clear, one-sided headlines."""
    up, down = re.search(UP, title, re.I), re.search(DOWN, title, re.I)
    if market.startswith("Fed") or re.search(UNSURE, title, re.I) or bool(up) == bool(down):
        return "⚪"
    return "🟢 BULLISH:" if up else "🔴 BEARISH:"


def breakout(name, product, price, state, now):
    """Alert when the price goes beyond the highest or lowest of the last 30 days."""
    days = sorted(json.loads(fetch(f"{API}/{product}/candles?granularity=86400")), reverse=True)
    days = [d for d in days if d[0] < now - now % 86400][:30]  # completed days only
    high, low = max(d[2] for d in days), min(d[1] for d in days)
    for kind, broke, level, text in (("high", price > high, high, "🚀 <b>{} BULLISH: broke its 30-day HIGH</b>"),
                                     ("low", price < low, low, "⚠️ <b>{} BEARISH: broke its 30-day LOW</b>")):
        key = f"alert:{name}:30d-{kind}"
        if broke and now - state.get(key, 0) >= 86400:
            send(text.format(name) + f"\nPrice: ${price:,.2f} (previous {kind}: ${level:,.2f})")
            state[key] = now


def new_news(state, now):
    """Important headlines not sent before, as (market, title, link)."""
    result, sent_words = [], []
    for name, (query, words) in NEWS.items():
        q = urllib.parse.quote(query + " when:1d")
        urls = [f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"]
        found = []
        for url in urls + EXTRA_FEEDS.get(name, []):
            try:
                for item in ET.fromstring(fetch(url)).iter("item"):
                    title, link = item.findtext("title", ""), item.findtext("link", "")
                    date = parsedate_tz(item.findtext("pubDate", ""))
                    if date and now - mktime_tz(date) < MAX_NEWS_AGE and re.search(words, title, re.I):
                        found.append((mktime_tz(date), title, link))
            except Exception as err:
                print(f"FAIL news {name} -> {err}")
        count = 0
        for date, title, link in sorted(found, reverse=True):
            if not (SEND_ALL_NEWS or re.search(IMPORTANT, title, re.I)):
                continue
            base = re.sub(r"\s[-|]\s[^-|]{2,40}$", "", title).lower()  # drop publisher name
            tokens = set(re.findall(r"\w+", base))
            key = "news:" + hashlib.sha1(" ".join(sorted(tokens)).encode()).hexdigest()[:16]
            if key in state:
                continue
            state[key] = now
            # skip the same story reworded by another publisher
            if any(len(tokens & t) / max(len(tokens | t), 1) > 0.6 for t in sent_words):
                continue
            sent_words.append(tokens)
            if count < MAX_NEWS_PER_RUN:
                result.append((name, title, link))
                count += 1
        print(f"OK   news {name}: {count} new")
    return result


def send_news(items):
    text, market = "📰 <b>Important news</b>", None
    for name, title, link in items:
        line = f'\n• {label(name, title)} <a href="{html.escape(link)}">{html.escape(title[:200])}</a>'
        head = f"\n\n<b>{name}</b>"
        if len(text) + len(head) + len(line) > 3800:
            send(text)
            text, market = "📰 <b>Important news</b>", None
        if name != market:
            text, market = text + head, name
        text += line
    if items:
        send(text)


def build_alert(name, price, change, buyers, news, now):
    up = change > 0
    lines = [f"{'🟢' if up else '🔴'} <b>{name} moving {'UP' if up else 'DOWN'}</b>",
             f"Price: ${price:,.2f} ({change:+.2f}% in 1 hour)"]
    if buyers is not None:
        side = "Buyers stronger" if buyers >= 55 else "Sellers stronger" if buyers <= 45 else "Balanced"
        lines.append(f"Recent trades on Coinbase: {buyers}% buying, {100 - buyers}% selling ({side})")
    if news:
        lines.append("\n<b>Possible reasons (latest news, not confirmed):</b>")
        for date, title, link in news:
            ago = int((now - date) / 60)
            lines.append(f'• <a href="{html.escape(link)}">{html.escape(title[:200])}</a> ({ago} min ago)')
    else:
        lines.append("\nNo clear news reason found.")
    return "\n".join(lines)


def is_quiet(now):
    hour = time.gmtime(now + 19800).tm_hour  # 19800 s = IST offset (+5:30)
    return hour >= QUIET_START or hour < QUIET_END


def send(text):
    found = re.search(r"\d+:[A-Za-z0-9_-]{30,}", os.environ.get("TELEGRAM_TOKEN", ""))
    if not found:
        sys.exit("TELEGRAM_TOKEN secret is missing or incomplete.")
    body = urllib.parse.urlencode({
        "chat_id": os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
        "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true",
        "disable_notification": "true" if is_quiet(time.time()) else "false",
    }).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{found.group()}/sendMessage", body, timeout=20)


def main():
    try:
        with open(STATE_FILE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    now, working, prices = time.time(), 0, []
    for name, (product, limit, query, words) in MARKETS.items():
        try:
            price, change = price_move(product, now)
        except Exception as err:
            print(f"FAIL price {name} -> {err}")
            continue
        working += 1
        prices.append(f"{name}: ${price:,.2f} ({change:+.2f}% in 1 hour)")
        print("OK  ", prices[-1])
        try:
            breakout(name, product, price, state, now)
        except Exception as err:
            print(f"FAIL 30-day check {name} -> {err}")
        key = f"alert:{name}:{'up' if change > 0 else 'down'}"
        if abs(change) < limit or now - state.get(key, 0) < REPEAT_AFTER:
            continue
        buyers, news = None, []
        try:
            buyers = buyer_share(product)
        except Exception as err:
            print(f"FAIL trades {name} -> {err}")
        try:
            news = headlines(query, words, now)
        except Exception as err:
            print(f"FAIL news {name} -> {err}")
        send(build_alert(name, price, change, buyers, news, now))
        state[key] = now

    if working and "price_alerts_started" not in state:
        send("✅ <b>Price alerts are running.</b>\n" + "\n".join(prices))
        state["price_alerts_started"] = now
    state = {k: v for k, v in state.items() if not k.startswith("news:") or now - v < 2 * 86400}
    send_news(new_news(state, now))
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


if __name__ == "__main__":
    main()
