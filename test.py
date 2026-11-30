from datetime import datetime, timezone

import httpx

import notify

with httpx.Client(timeout=120) as http:
    notify.send(http, "✅ اختبار: تيليجرام يعمل. جارٍ تحليل مباراة تجريبية...")
    now = datetime.now(timezone.utc)
    upcoming = sorted(
        (e for e in notify.fetch_events(http) if e["state"] == "pre" and e["start"] > now),
        key=lambda e: e["start"],
    )
    if upcoming:
        e = upcoming[0]
    else:
        e = {"home": "Real Madrid", "away": "Barcelona", "league": "Spanish La Liga", "start": now}
    text = notify.analyze(http, e)
    notify.send(http, f'🧪 اختبار: {e["home"]} ضد {e["away"]}\n\n{text}')
    print("done")
