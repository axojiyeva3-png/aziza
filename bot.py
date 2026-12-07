"""
Facebook (Meta) Ads -> Telegram kunlik hisobot boti.

Har ishga tushganda kechagi kun bo'yicha reklama kabinetidan ma'lumot oladi
va Telegramga chiroyli hisobot yuboradi. Faqat Python standart kutubxonasi
ishlatiladi (pip install shart emas).

Kerakli muhit o'zgaruvchilari (GitHub Secrets'ga qo'yiladi):
  TELEGRAM_BOT_TOKEN  - @BotFather bergan token
  TELEGRAM_CHAT_ID    - hisobot boradigan chat ID (bir nechta bo'lsa vergul bilan)
  META_ACCESS_TOKEN   - System User tokeni (ads_read ruxsati bilan)
  META_AD_ACCOUNT_IDS - reklama kabinet ID(lar)i: act_123,act_456 (yoki faqat raqam)

Ixtiyoriy:
  META_API_VERSION    - default: v26.0
  REPORT_TZ           - default: Asia/Tashkent
  RESULT_ACTIONS      - natija deb hisoblanadigan action turlari (vergul bilan)
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo

API_VERSION = os.getenv("META_API_VERSION", "v26.0")
GRAPH = f"https://graph.facebook.com/{API_VERSION}"
TZ = ZoneInfo(os.getenv("REPORT_TZ", "Asia/Tashkent"))

# Qaysi action "natija" sanaladi - birinchi topilgani olinadi.
DEFAULT_RESULT_ACTIONS = [
    "onsite_conversion.messaging_conversation_started_7d",  # yozishmalar (Messenger/Instagram/WhatsApp)
    "lead",                                                   # lid-formalar
    "offsite_conversion.fb_pixel_lead",                       # saytdagi lidlar
    "purchase",                                               # sotuvlar
    "offsite_conversion.fb_pixel_purchase",
    "link_click",                                             # trafik
]
RESULT_ACTIONS = [a.strip() for a in os.getenv("RESULT_ACTIONS", "").split(",") if a.strip()] or DEFAULT_RESULT_ACTIONS

RESULT_LABELS = {
    "onsite_conversion.messaging_conversation_started_7d": "yozishma",
    "lead": "lid",
    "offsite_conversion.fb_pixel_lead": "lid (sayt)",
    "purchase": "sotuv",
    "offsite_conversion.fb_pixel_purchase": "sotuv (sayt)",
    "link_click": "havola bosish",
}

FIELDS = "campaign_name,spend,impressions,reach,clicks,ctr,cpc,cpm,frequency,actions"


def env(name):
    value = os.getenv(name, "").strip()
    if not value:
        sys.exit(f"XATO: {name} muhit o'zgaruvchisi berilmagan")
    return value


def http_get(url, params):
    full = url + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(full, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"Meta API xatosi ({e.code}): {body}") from None


def graph_all(path, params):
    """Sahifalab barcha natijalarni oladi."""
    data, url, p = [], f"{GRAPH}/{path}", dict(params)
    while url:
        page = http_get(url, p)
        data.extend(page.get("data", []))
        url = page.get("paging", {}).get("next")
        p = {}  # 'next' havolasida parametrlar allaqachon bor
    return data


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def pick_result(actions):
    """actions ro'yxatidan natija sonini va turini qaytaradi."""
    by_type = {a.get("action_type"): num(a.get("value")) for a in (actions or [])}
    for t in RESULT_ACTIONS:
        if by_type.get(t):
            return by_type[t], t
    return 0.0, None


def fmt_money(v, cur):
    if cur in ("UZS",):
        return f"{v:,.0f} {cur}".replace(",", " ")
    return f"{v:,.2f} {cur}".replace(",", " ")


def fmt_int(v):
    return f"{v:,.0f}".replace(",", " ")


def pct_change(new, old):
    if not old:
        return ""
    d = (new - old) / old * 100
    arrow = "🔺" if d > 0 else ("🔻" if d < 0 else "▪️")
    return f" {arrow}{abs(d):.0f}%"


def fetch_account(acc_id, token, day, prev_day):
    acc = http_get(f"{GRAPH}/{acc_id}", {"fields": "name,currency", "access_token": token})
    cur = acc.get("currency", "USD")

    def insights(d):
        return graph_all(f"{acc_id}/insights", {
            "level": "campaign",
            "fields": FIELDS,
            "time_range": json.dumps({"since": d, "until": d}),
            "limit": 200,
            "access_token": token,
        })

    return acc.get("name", acc_id), cur, insights(day), insights(prev_day)


def totals(rows):
    t = {"spend": 0, "impressions": 0, "reach": 0, "clicks": 0, "results": 0}
    rtypes = set()
    for r in rows:
        for k in ("spend", "impressions", "reach", "clicks"):
            t[k] += num(r.get(k))
        res, rt = pick_result(r.get("actions"))
        t["results"] += res
        if rt:
            rtypes.add(rt)
    t["ctr"] = t["clicks"] / t["impressions"] * 100 if t["impressions"] else 0
    t["cpc"] = t["spend"] / t["clicks"] if t["clicks"] else 0
    t["cpm"] = t["spend"] / t["impressions"] * 1000 if t["impressions"] else 0
    t["cpr"] = t["spend"] / t["results"] if t["results"] else 0
    t["rtypes"] = rtypes
    return t


def build_report(name, cur, rows, prev_rows, day):
    t, p = totals(rows), totals(prev_rows)
    label = ", ".join(sorted(RESULT_LABELS.get(x, x) for x in t["rtypes"])) or "natija"

    lines = [
        f"📊 <b>{escape(name)}</b>",
        f"🗓 {day} (kecha)",
        "",
        f"💰 Sarf: <b>{fmt_money(t['spend'], cur)}</b>{pct_change(t['spend'], p['spend'])}",
        f"🎯 Natija ({escape(label)}): <b>{fmt_int(t['results'])}</b>{pct_change(t['results'], p['results'])}",
        f"💵 1 natija narxi: <b>{fmt_money(t['cpr'], cur) if t['results'] else '—'}</b>{pct_change(t['cpr'], p['cpr']) if t['results'] else ''}",
        f"👁 Ko'rishlar: {fmt_int(t['impressions'])} | Qamrov: {fmt_int(t['reach'])}",
        f"🖱 Kliklar: {fmt_int(t['clicks'])} | CTR: {t['ctr']:.2f}%",
        f"📌 CPC: {fmt_money(t['cpc'], cur)} | CPM: {fmt_money(t['cpm'], cur)}",
        "",
        "<i>% — oldingi kunga nisbatan</i>",
    ]

    if not rows:
        lines += ["", "⚠️ Kecha hech qaysi kampaniya pul sarflamagan."]
        return "\n".join(lines)

    lines += ["", "<b>Kampaniyalar bo'yicha:</b>"]
    for r in sorted(rows, key=lambda r: num(r.get("spend")), reverse=True):
        spend = num(r.get("spend"))
        res, _ = pick_result(r.get("actions"))
        cpr = fmt_money(spend / res, cur) if res else "—"
        lines += [
            "",
            f"▫️ <b>{escape(r.get('campaign_name', '—'))}</b>",
            f"   Sarf: {fmt_money(spend, cur)} | Natija: {fmt_int(res)} | Narx: {cpr}",
            f"   CTR: {num(r.get('ctr')):.2f}% | CPC: {fmt_money(num(r.get('cpc')), cur)} | Chastota: {num(r.get('frequency')):.2f}",
        ]
    return "\n".join(lines)


def send_telegram(token, chat_id, text):
    # Telegram limiti 4096 belgi - kerak bo'lsa bo'lib yuboramiz
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > 3900:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    chunks.append(cur)

    for chunk in chunks:
        data = urllib.parse.urlencode({
            "chat_id": chat_id,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
        try:
            urllib.request.urlopen(req, timeout=30).read()
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Telegram xatosi ({e.code}): {e.read().decode(errors='replace')}") from None


def main():
    tg_token = env("TELEGRAM_BOT_TOKEN")
    chat_ids = [c.strip() for c in env("TELEGRAM_CHAT_ID").split(",") if c.strip()]
    meta_token = env("META_ACCESS_TOKEN")
    accounts = [a.strip() for a in env("META_AD_ACCOUNT_IDS").split(",") if a.strip()]
    accounts = [a if a.startswith("act_") else f"act_{a}" for a in accounts]

    today = datetime.now(TZ).date()
    day = (today - timedelta(days=1)).isoformat()
    prev_day = (today - timedelta(days=2)).isoformat()

    failed = False
    for acc in accounts:
        try:
            name, cur, rows, prev_rows = fetch_account(acc, meta_token, day, prev_day)
            text = build_report(name, cur, rows, prev_rows, day)
        except Exception as e:  # xato bo'lsa ham Telegramga xabar beramiz
            failed = True
            text = f"❌ <b>{escape(acc)}</b> hisobotini olishda xato:\n<code>{escape(str(e)[:1500])}</code>"
        for chat in chat_ids:
            send_telegram(tg_token, chat, text)
        print(f"{acc}: yuborildi")

    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
