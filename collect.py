"""Збирає позитивні новини з RSS, фільтрує й перекладає через Claude, пише news.json."""
import json, os, re, html
from datetime import datetime, timezone
from pathlib import Path
import feedparser
from anthropic import Anthropic

FEEDS_WORLD = [
    "https://www.goodnewsnetwork.org/feed/",
    "https://www.positive.news/feed/",
    "https://www.optimistdaily.com/feed/",
    "https://reasonstobecheerful.world/feed/",
]
# Українські джерела: загальні новини, тому Claude відбирає з них тільки позитивне
FEEDS_UA = [
    "https://www.ukrinform.ua/rss/block-lastnews",
    "https://suspilne.media/rss/all.rss",
    "https://rss.unian.net/site/news_ukr.rss",
    "https://mezha.media/feed/",
    "https://ukrainer.net/feed/",
]
MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")
MAX_NEW_WORLD = 12   # скільки нових світових статей обробляти за запуск
MAX_NEW_UA = 15      # скільки нових українських статей обробляти за запуск
KEEP = 300
NEWS, SEEN = Path("news.json"), Path("processed.json")

PROMPT = """Ти редактор застосунку з позитивними новинами. Нижче стаття з RSS.
Відповідай ТІЛЬКИ одним JSON-об'єктом без пояснень:
{"positive": true/false, "country": "ISO-код з 2 літер або null", "country_uk": "назва країни українською або Світ",
 "category": "n|e|h|p|a", "emoji": "один смайлик за темою",
 "title_uk": "короткий заголовок українською", "text_uk": "2-3 речення українською"}
positive=true лише для справжньої, реальної, життєстверджувальної новини. false для реклами, думок, добірок, оглядів товарів, негативу.
category: n=природа і тварини, e=екологія і енергія, h=здоров'я, p=люди і суспільство, a=авто і транспорт.
У text_uk переказуй своїми словами і використовуй ТІЛЬКИ факти з наданого тексту, нічого не вигадуй.
Якщо тексту замало, щоб переказати конкретні факти (є лише заголовок чи анонс), став positive=false.
У text_uk ніколи не пиши слів «стаття», «заголовок», «фрагмент», «у тексті»: розповідай прямо, ніби це новина.

Заголовок: {title}
Текст: {summary}"""

UA_HINT = """
Це українське джерело з новинами на будь-які теми. Шукай позитивне поза війною: наука, технології, культура, освіта, спорт, економіка, відбудова, волонтерство, здоров'я, природа, цікаві люди.
Новини про бойові дії, удари, втрати, мобілізацію, політику, корупцію, суди й кримінал — positive=false, навіть якщо вони «успішні».
Країна: ua."""

def clean(t):
    return html.unescape(re.sub(r"<[^>]+>", " ", t or "")).strip()[:1500]

def flag(cc):
    if cc and len(cc) == 2 and cc.isalpha():
        return "".join(chr(0x1F1E6 + ord(c) - 65) for c in cc.upper())
    return "🌍"

def load(p):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []

def gather(urls, per_feed, limit, seen):
    queues = []
    for url in urls:
        try:
            entries = feedparser.parse(url).entries[:per_feed]
            queues.append([e for e in entries if e.get("link") and e.link not in seen])
        except Exception as ex:
            print("Пропускаю", url, ex)
    out = []
    while any(queues) and len(out) < limit:   # по черзі з кожного джерела
        for q in queues:
            if q and len(out) < limit:
                out.append(q.pop(0))
    return out

def process(client, entries, ua, seen, added):
    for e in entries:
        try:
            prompt = PROMPT.replace("{title}", clean(e.get("title"))).replace("{summary}", clean(e.get("summary")))
            if ua:
                prompt += UA_HINT
            r = client.messages.create(model=MODEL, max_tokens=4000, messages=[{"role": "user", "content": prompt}])
            txt = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
            d = json.loads(re.search(r"\{.*\}", txt, re.S).group(0))
            seen.add(e.link)
            if not d.get("positive"):
                continue
            added.append({"f": flag("ua" if ua else d.get("country")),
                          "c": "Україна" if ua else (d.get("country_uk") or "Світ"),
                          "t": d["title_uk"], "x": d["text_uk"], "u": e.link,
                          "e": d.get("emoji") or "✨",
                          "k": d.get("category") if d.get("category") in "nehpa" else "p",
                          "d": datetime.now(timezone.utc).strftime("%Y-%m-%d")})
        except Exception as ex:
            print("Помилка обробки", e.get("link"), ex)

def main():
    client = Anthropic()
    news, seen = load(NEWS), set(load(SEEN))
    added = []
    process(client, gather(FEEDS_WORLD, 8, MAX_NEW_WORLD, seen), False, seen, added)
    n_world = len(added)
    process(client, gather(FEEDS_UA, 25, MAX_NEW_UA, seen), True, seen, added)
    news = (added + news)[:KEEP]
    NEWS.write_text(json.dumps(news, ensure_ascii=False, indent=1), encoding="utf-8")
    SEEN.write_text(json.dumps(sorted(seen)[-3000:]), encoding="utf-8")
    print(f"Додано {len(added)} нових (світ: {n_world}, Україна: {len(added) - n_world}), усього {len(news)}")

main()
