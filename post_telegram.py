"""Публікує одну «Новину дня» в Telegram-канал."""
import json, os, html, random, urllib.request, urllib.parse
from datetime import datetime, timezone
from pathlib import Path

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT = os.environ["TELEGRAM_CHAT_ID"]            # наприклад @my_good_news
SITE = os.environ.get("SITE_URL", "https://oldvetal.github.io/good-news/")
NEWS, POSTED = Path("news.json"), Path("posted.json")

def load(p):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []

def api(method, data):
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}",
                                 data=urllib.parse.urlencode(data).encode())
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def pick(news, posted):
    fresh = [n for n in news if n.get("u") and n["u"] not in posted]
    if not fresh:
        return None
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    recent = [n for n in fresh if n.get("d") == today] or fresh[:10]   # news: найновіші першими
    best = sorted(recent, key=lambda n: n.get("m", 0), reverse=True)[:3]   # найнастрійніші
    return random.choice([n for n in best if n.get("i")] or best)

def message(n):
    return (f"{n['f']} <b>{html.escape(n['t'])}</b>\n\n{html.escape(n['x'])}\n\n"
            f"<a href=\"{html.escape(n['u'])}\">Читати джерело</a> · <a href=\"{html.escape(SITE)}\">Ще новини в застосунку</a>\n"
            f"🤖 Переказ зроблено ШІ")

def main():
    news, posted = load(NEWS), load(POSTED)
    n = pick(news, posted)
    if not n:
        print("Немає нових новин для публікації")
        return
    text = message(n)
    sent = False
    if n.get("i") and len(text) <= 1024:
        try:
            api("sendPhoto", {"chat_id": CHAT, "photo": n["i"], "caption": text, "parse_mode": "HTML"})
            sent = True
        except Exception as ex:
            print("Фото не вийшло, шлю текстом:", ex)
    if not sent:
        api("sendMessage", {"chat_id": CHAT, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"})
    posted.append(n["u"])
    POSTED.write_text(json.dumps(posted[-500:]), encoding="utf-8")
    print("Опубліковано:", n["t"])

if __name__ == "__main__":
    main()
