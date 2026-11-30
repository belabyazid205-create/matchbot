import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
GEMINI_KEY = os.environ["GEMINI_API_KEY"]
TOKEN = "".join(c for c in TOKEN if c.isascii() and c.isprintable() and c != " ")
CHAT_ID = "".join(c for c in CHAT_ID if c.isascii() and c.isprintable() and c != " ")
GEMINI_KEY = "".join(c for c in GEMINI_KEY if c.isascii() and c.isprintable() and c != " ")

MODELS = [
    m for m in [
        os.getenv("GEMINI_MODEL"),
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
    ] if m
]
TZ = ZoneInfo(os.getenv("BOT_TZ") or "Africa/Algiers")
# أسماء فرق بالإنجليزية مفصولة بفواصل. اتركها فارغة لكل المباريات.
TEAMS = [t.strip().lower() for t in (os.getenv("TEAMS") or "").split(",") if t.strip()]
MAX_PER_DAY = int(os.getenv("MAX_PER_DAY") or 6)
MIN_BEFORE, MAX_BEFORE = 5, 120
STATE_FILE = "sent.json"

LEAGUES = {
    "eng.1": "English Premier League",
    "esp.1": "Spanish La Liga",
    "ita.1": "Italian Serie A",
    "ger.1": "German Bundesliga",
    "fra.1": "French Ligue 1",
    "uefa.champions": "UEFA Champions League",
    "uefa.europa": "UEFA Europa League",
}

SYSTEM = """أنت محلل كرة قدم محترف. استخدم البحث في الويب لجمع أحدث المعلومات عن المباراة المطلوبة.
اكتب بالعربية وبشكل منظم:
1) السياق (الترتيب، أهمية المباراة)
2) الفورمة الحالية والمواجهات المباشرة
3) التشكيلة الرسمية أو المتوقعة والخطة، والغيابات والإصابات والإيقافات وتأثيرها
4) سيناريوهات سير المباراة (الاستحواذ، نقاط القوة والضعف، أين تُحسم)
5) التوقع: نسب الفوز/التعادل/الخسارة، النتيجة الأرجح، وتوقع الأهداف
6) مستوى الثقة ونقاط عدم اليقين
إذا لم تجد معلومة (مثل التشكيلة الرسمية) فاذكر ذلك صراحة ولا تخترع شيئًا.
التوقعات احتمالية وليست مضمونة. اجعل الرد أقل من 3000 حرف."""


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            s = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        s = {}
    s.setdefault("sent", [])
    s.setdefault("count", {})
    return s


def save_state(s):
    s["sent"] = s["sent"][-300:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)


def fetch_events(http):
    now = datetime.now(timezone.utc)
    days = [now.strftime("%Y%m%d"), (now + timedelta(days=1)).strftime("%Y%m%d")]
    events = {}
    for slug, league in LEAGUES.items():
        for d in days:
            try:
                r = http.get(
                    f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard",
                    params={"dates": d},
                )
                r.raise_for_status()
                data = r.json()
            except Exception as e:
                print("schedule fetch failed:", slug, d, e)
                continue
            for ev in data.get("events", []):
                comp = ev["competitions"][0]
                names = {c["homeAway"]: c["team"]["displayName"] for c in comp["competitors"]}
                events[f'{slug}:{ev["id"]}'] = {
                    "id": f'{slug}:{ev["id"]}',
                    "league": league,
                    "home": names.get("home", "?"),
                    "away": names.get("away", "?"),
                    "start": datetime.fromisoformat(ev["date"].replace("Z", "+00:00")),
                    "state": ev["status"]["type"]["state"],
                }
    return list(events.values())


def wants(e):
    if not TEAMS:
        return True
    names = f'{e["home"]} {e["away"]}'.lower()
    return any(t in names for t in TEAMS)


def analyze(http, e):
    kick = e["start"].astimezone(TZ).strftime("%H:%M - %d/%m/%Y")
    prompt = (
        f'المباراة: {e["home"]} ضد {e["away"]}\n'
        f'البطولة: {e["league"]}\n'
        f"موعد الانطلاق: {kick} (بتوقيت {TZ.key})\n"
        "ابحث عن آخر الأخبار والتشكيلات والغيابات ثم حلل المباراة."
    )
    last = None
    for model in MODELS:
        for search in (True, False):
            body = {
                "systemInstruction": {"parts": [{"text": SYSTEM}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            }
            if search:
                body["tools"] = [{"google_search": {}}]
            try:
                r = http.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": GEMINI_KEY},
                    json=body,
                )
                r.raise_for_status()
                parts = r.json()["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts).strip()
                if text:
                    print("model used:", model, "| search:", search)
                    if not search:
                        text = "⚠️ بدون بحث في الويب، فقد تكون المعلومات غير محدثة.\n\n" + text
                    return text
            except Exception as ex:
                last = ex
                print("model failed:", model, "| search:", search, "|", ex)
    raise RuntimeError(f"all models failed: {last}")


def send(http, text):
    for i in range(0, len(text), 4000):
        r = http.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            json={"chat_id": CHAT_ID, "text": text[i:i + 4000]},
        )
        r.raise_for_status()


def main():
    state = load_state()
    now = datetime.now(timezone.utc)
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    used = state["count"].get(today, 0)
    state["count"] = {today: used}

    with httpx.Client(timeout=90) as http:
        due = [
            e for e in fetch_events(http)
            if e["state"] == "pre"
            and e["id"] not in state["sent"]
            and MIN_BEFORE <= (e["start"] - now).total_seconds() / 60 <= MAX_BEFORE
            and wants(e)
        ]
        due.sort(key=lambda e: e["start"])
        for e in due:
            if used >= MAX_PER_DAY:
                print("daily cap reached")
                break
            try:
                text = analyze(http, e)
                header = f'🔔 تنطلق بعد قليل: {e["home"]} ضد {e["away"]}\n{e["league"]}\n\n'
                send(http, header + text)
            except Exception as ex:
                print("failed:", e["id"], ex)
                continue
            state["sent"].append(e["id"])
            used += 1
            state["count"][today] = used

    save_state(state)


if __name__ == "__main__":
    main()
