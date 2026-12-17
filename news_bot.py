"""Market news alerts to Telegram. Standard library only."""
import calendar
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
from email.utils import parsedate_tz, mktime_tz


def google(query):
    q = urllib.parse.quote(query + " when:1d")
    return f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"


# ---------- SETTINGS: edit these ----------
FEEDS = {
    "Gold (XAUUSD)": [google("XAUUSD OR \"gold price\"")],
    "Bitcoin": [google("bitcoin OR BTCUSD"),
                "https://www.coindesk.com/arc/outboundfeeds/rss/"],
    "Ethereum": [google("ethereum OR ETHUSD")],
    "Solana": [google("solana OR SOLUSD")],
    "Nifty / India": [
        google("\"Nifty 50\" OR Nifty OR Sensex"),
        "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    ],
    "Dollar / Forex": [
        google("\"dollar index\" OR DXY OR \"rupee vs dollar\" OR EURUSD"),
        "https://www.fxstreet.com/rss/news",
    ],
    "US Fed / Data": [google("FOMC OR \"Federal Reserve\" OR \"US CPI\" OR \"nonfarm payrolls\"")],
    "RBI / SEBI": [
        "https://www.rbi.org.in/pressreleases_rss.xml",
        "https://www.sebi.gov.in/sebirss.xml",
    ],
}
# Add your own stocks here, for example ["Reliance", "HDFC Bank"]
WATCHLIST = []

# Headlines with these words ring your phone. Others arrive silently.
IMPORTANT = [
    "crash", "plunge", "surge", "soar", "record high", "all-time high",
    "circuit", "rate cut", "rate hike", "repo rate", "fed ", "rbi",
    "sebi", "ban", "inflation", "war", "hack", "fomc", "cpi",
    "nonfarm", "slump", "tumble", "breakout", "liquidation",
]
MAX_PER_CATEGORY = 3   # per run, to avoid spam
MAX_AGE_HOURS = 24
STATE_FILE = "seen.json"
# ------------------------------------------


def parse_date(text):
    if not text:
        return None
    parsed = parsedate_tz(text)
    if parsed:
        return mktime_tz(parsed)
    try:  # ISO 8601, used by Atom feeds
        return calendar.timegm(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None


def parse_feed(data):
    items = []
    for node in ET.fromstring(data).iter():
        if node.tag.split("}")[-1] not in ("item", "entry"):
            continue
        f = {}
        for child in node:
            name = child.tag.split("}")[-1]
            value = (child.text or "").strip() or child.get("href", "")
            f.setdefault(name, value)
        if f.get("title") and f.get("link"):
            date = parse_date(f.get("pubDate") or f.get("published") or f.get("updated"))
            items.append({"title": html.unescape(f["title"]), "link": f["link"], "date": date})
    return items


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (news-bot)"})
    with urllib.request.urlopen(req, timeout=20) as res:
        return res.read()


def key(title):
    # Google News appends " - Publisher"; strip it so copies of a story match
    base = re.sub(r"\s[-|]\s[^-|]{2,40}$", "", title).lower()
    return hashlib.sha1(re.sub(r"\W+", "", base).encode()).hexdigest()[:16]


def is_important(title):
    text = f" {title.lower()} "
    return any(re.search(r"\b" + re.escape(w.strip()) + r"\b", text)
               for w in IMPORTANT + [s.lower() for s in WATCHLIST])


def collect(seen, now):
    feeds = dict(FEEDS)
    if WATCHLIST:
        feeds["My Watchlist"] = [google(" OR ".join(f'"{s}"' for s in WATCHLIST))]
    found, working = [], 0
    for category, urls in feeds.items():
        fresh = []
        for url in urls:
            try:
                items = parse_feed(fetch(url))
                working += 1
                print(f"OK   {len(items):3} items  {url}")
            except Exception as err:  # one bad source must not stop the rest
                print(f"FAIL {url} -> {err}")
                continue
            for item in items:
                k = key(item["title"])
                if k in seen or (item["date"] and now - item["date"] > MAX_AGE_HOURS * 3600):
                    continue
                seen[k] = now
                fresh.append(dict(item, category=category))
        fresh.sort(key=lambda i: (is_important(i["title"]), i["date"] or 0), reverse=True)
        found += fresh[:MAX_PER_CATEGORY]
    return found, working


def build_messages(items, heading):
    """Group headlines by category, keeping each message under Telegram's limit."""
    messages, text, category = [], f"<b>{heading}</b>", None
    for item in items:
        line = f'\n• <a href="{html.escape(item["link"])}">{html.escape(item["title"][:250])}</a>'
        if item["category"] != category:
            category = item["category"]
            line = f"\n\n<b>{html.escape(category)}</b>" + line
        if len(text) + len(line) > 3800:
            messages.append(text)
            text = f"<b>{heading}</b>\n\n<b>{html.escape(category)}</b>" \
                   + line[line.index("\n•"):]
        else:
            text += line
    messages.append(text)
    return messages


def send(text, silent):
    found = re.search(r"\d+:[A-Za-z0-9_-]{30,}", os.environ.get("TELEGRAM_TOKEN", ""))
    if not found:
        raw = os.environ.get("TELEGRAM_TOKEN", "").strip()
        sys.exit(f"TOKEN CHECK: received {len(raw)} characters, "
                 f"colon present: {':' in raw}. A full token is about 46 characters with a colon.")
    token = found.group()  # ignores pasted extras such as 'bot', '<', spaces or a URL
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    body = urllib.parse.urlencode({
        "chat_id": chat, "text": text, "parse_mode": "HTML",
        "disable_web_page_preview": "true",
        "disable_notification": "true" if silent else "false",
    }).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", body, timeout=20)
    time.sleep(1)


def main():
    try:
        with open(STATE_FILE) as f:
            seen = json.load(f)
    except (OSError, ValueError):
        seen = {}
    first_run = not seen
    now = time.time()
    seen = {k: t for k, t in seen.items() if now - t < 3 * 86400}

    items, working = collect(seen, now)
    if not working:
        sys.exit("No news source could be reached.")

    if first_run:
        send("✅ <b>News bot is running.</b> Latest headlines follow.", silent=False)
    important = [i for i in items if is_important(i["title"])]
    normal = [i for i in items if not is_important(i["title"])]
    for group, heading, silent in ((important, "🚨 Important", False),
                                   (normal, "📰 Market news", True)):
        if group:
            for message in build_messages(group, heading):
                send(message, silent)

    with open(STATE_FILE, "w") as f:
        json.dump(seen, f)
    print(f"Sent {len(important)} important, {len(normal)} other headlines.")


if __name__ == "__main__":
    main()
