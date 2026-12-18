"""Збирає позитивні новини з RSS, фільтрує й перекладає через Claude, пише news.json."""
import json, os, re, html
from datetime import datetime, timezone
from pathlib import Path
import urllib.request
import feedparser
try:
    import trafilatura
except ImportError:
    trafilatura = None
from anthropic import Anthropic

FEEDS_WORLD = [   # «добрі» сайти: майже все підходить
    "https://www.goodnewsnetwork.org/feed/",
    "https://www.positive.news/feed/",
    "https://www.optimistdaily.com/feed/",
    "https://reasonstobecheerful.world/feed/",
]
FEEDS_GENERAL = [   # загальні сайти: заголовки спершу відбираємо, потім обробляємо
    "https://www.sciencealert.com/feed",
    "https://www.zmescience.com/feed/",
    "https://news.mongabay.com/feed/",
    "https://www.sciencedaily.com/rss/top/science.xml",
    "https://www.sciencedaily.com/rss/health_medicine.xml",
    "https://electrek.co/feed/",
    "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml",
    "https://www.nasa.gov/rss/dyn/breaking_news.rss",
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
MAX_NEW_WORLD = 25   # скільки нових статей із «добрих» сайтів обробляти за запуск
MAX_NEW_GENERAL = 15 # скільки нових статей із загальних сайтів
MAX_NEG = 3          # новини з негативністю вище цього числа відкидаються (0-10)
MIN_MOOD = 2         # новини з настроєм нижче цього числа відкидаються (0-10)
MAX_NEW_UA = 15      # скільки нових українських статей обробляти за запуск
KEEP = 300
NEWS, SEEN = Path("news.json"), Path("processed.json")
BROWSER = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

PROMPT = """Ти редактор застосунку з гарними новинами. Мета: людина читає новину й не відчуває тривоги, смутку чи злості.
Нижче стаття з RSS. Відповідай ТІЛЬКИ одним JSON-об'єктом без пояснень:
{"negativity": число 0-10, "mood": число 0-10, "reason": "до 8 слів: чому такі оцінки",
 "country": "ISO-код з 2 літер або null", "country_uk": "назва країни українською або Світ",
 "category": "n|e|h|p|a", "emoji": "один смайлик за темою",
 "title_uk": "короткий заголовок українською", "text_uk": "2-3 речення українською"}
negativity: 0 = у новині немає нічого тривожного чи сумного; 10 = насильство, війна, смерть, катастрофа.
mood: 0 = нейтрально або нудно; 10 = дуже радісна, зворушлива, надихаюча.
Правила:
- Новина підходить, якщо її головна думка не негативна. Нейтральні добрі новини теж підходять (відкрили, запустили, знайшли, відбудували, ухвалили корисне).
- Історія зі складним початком і добрим фіналом підходить, якщо головний саме добрий фінал (одужала, врятували, відбудували).
- Нейтральна добра новина (відкриття, запуск, дослідження) має mood 3-5, а не 0.
- Не підходять: війна, насильство, злочини, смерті, аварії й катастрофи як головна тема, скандали, політичні сварки, страхи й загрози, реклама, думки, добірки, огляди товарів.
- Якщо тексту замало, щоб переказати конкретні факти (є лише заголовок чи анонс), став mood=0.
- category: n=природа і тварини, e=екологія і енергія, h=здоров'я, p=люди і суспільство, a=авто і транспорт.
- У text_uk переказуй своїми словами, використовуй ТІЛЬКИ факти з наданого тексту, нічого не вигадуй.
- У text_uk ніколи не пиши слів «стаття», «заголовок», «фрагмент», «у тексті»: розповідай прямо, ніби це новина.
Приклади оцінок:
«Дівчинка, якій давали тижні життя, повністю одужала» -> negativity 2, mood 9
«У місті відкрили новий міст через річку» -> negativity 0, mood 4
«Вчені знайшли нову планету» -> negativity 0, mood 6
«Обстріл пошкодив лікарню» -> negativity 9, mood 0
«Пожежа знищила ліс, загинули десятки тварин» -> negativity 8, mood 0

Заголовок: {title}
Текст: {summary}"""

UA_HINT = """
Це українське джерело з новинами на будь-які теми. Шукай позитивне поза війною: наука, технології, культура, освіта, спорт, економіка, відбудова, волонтерство, здоров'я, природа, цікаві люди.
Новини про бойові дії, удари, втрати, мобілізацію, політику, корупцію, суди й кримінал — негативність став не менше 7, навіть якщо вони «успішні».
Країна: ua."""

def fulltext(url):
    """Відкриває статтю й повертає її основний текст (або порожній рядок, якщо не вийшло)."""
    if trafilatura is None:
        return ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": BROWSER})
        with urllib.request.urlopen(req, timeout=15) as r:
            page = r.read(1_500_000).decode("utf-8", "ignore")
        return (trafilatura.extract(page) or "")[:3500]
    except Exception:
        return ""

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

def image_of(e):
    """Шукає картинку новини в RSS (тільки https)."""
    for key in ("media_content", "media_thumbnail"):
        for m in e.get(key, []) or []:
            if str(m.get("url", "")).startswith("https://"):
                return m["url"]
    for l in e.get("links", []) or []:
        if str(l.get("type", "")).startswith("image") and str(l.get("href", "")).startswith("https://"):
            return l["href"]
    body = (e.get("content") or [{}])[0].get("value", "") + (e.get("summary") or "")
    m = re.search(r'<img[^>]+src=["\']([^"\']+)', body)
    return m.group(1) if m and m.group(1).startswith("https://") else None

def gather(urls, per_feed, limit, seen):
    queues = []
    for url in urls:
        try:
            feed = feedparser.parse(url, agent=BROWSER)
            entries = feed.entries[:per_feed]
            print(f"Джерело {url}: статей {len(entries)}")
            queues.append([e for e in entries if e.get("link") and e.link not in seen])
        except Exception as ex:
            print("Пропускаю", url, ex)
    out = []
    while any(queues) and len(out) < limit:   # по черзі з кожного джерела
        for q in queues:
            if q and len(out) < limit:
                out.append(q.pop(0))
    return out

def preselect(client, entries, seen, keep):
    """Один дешевий запит на пачку заголовків: лишає тільки ті, що можуть бути позитивними."""
    chosen = []
    for start in range(0, len(entries), 50):
        chunk = entries[start:start + 50]
        lines = "\n".join(f"{i}. {clean(e.get('title'))[:140]}" for i, e in enumerate(chunk))
        prompt = ("Нижче заголовки новин. Поверни JSON-масив номерів тих, що можуть бути позитивними "
                  "й не про війну, політику, кримінал, суди чи катастрофи: наука, технології, культура, освіта, спорт, "
                  "економіка, відбудова, волонтерство, здоров'я, природа, цікаві люди, досягнення. "
                  "Не більше 10 номерів. Відповідай тільки масивом, наприклад [1,5,8].\n\n" + lines)
        try:
            r = client.messages.create(model=MODEL, max_tokens=4000, messages=[{"role": "user", "content": prompt}])
            txt = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
            ids = json.loads(re.search(r"\[.*?\]", txt, re.S).group(0))
            picked = {i for i in ids if isinstance(i, int) and 0 <= i < len(chunk)}
        except Exception as ex:
            print("Помилка відбору", ex)
            continue
        for i, e in enumerate(chunk):
            if i in picked:
                chosen.append(e)
            else:
                seen.add(e.link)
    print(f"Відібрано з {len(entries)} заголовків: {len(chosen)}")
    return chosen[:keep]

def num(v, default):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default

def process(client, entries, ua, seen, added):
    for e in entries:
        try:
            body = fulltext(e.link)
            if len(body) < 300:
                body = clean(e.get("summary"))
            prompt = PROMPT.replace("{title}", clean(e.get("title"))).replace("{summary}", body)
            if ua:
                prompt += UA_HINT
            r = client.messages.create(model=MODEL, max_tokens=4000, messages=[{"role": "user", "content": prompt}])
            txt = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
            d = json.loads(re.search(r"\{.*\}", txt, re.S).group(0))
            seen.add(e.link)
            neg, mood = num(d.get("negativity"), 10), num(d.get("mood"), 0)
            if neg > MAX_NEG or mood < MIN_MOOD:
                print(f"Відхилено (негативність {neg:g}, настрій {mood:g}, {d.get('reason', '')}): {clean(e.get('title'))[:80]}")
                continue
            added.append({"f": flag("ua" if ua else d.get("country")),
                          "c": "Україна" if ua else (d.get("country_uk") or "Світ"),
                          "t": d["title_uk"], "x": d["text_uk"], "u": e.link,
                          "e": d.get("emoji") or "✨",
                          "k": d.get("category") if d.get("category") in "nehpa" else "p",
                          "n": neg, "m": mood, "i": image_of(e), "d": datetime.now(timezone.utc).strftime("%Y-%m-%d")})
        except Exception as ex:
            print("Помилка обробки", e.get("link"), ex)

def dedupe(client, news, added):
    """Прибирає повтори: спершу за схожістю заголовків, потім одним запитом до Claude."""
    from difflib import SequenceMatcher
    known = [n["t"] for n in news[:80]]
    uniq = []
    for a in added:
        if all(SequenceMatcher(None, a["t"].lower(), t.lower()).ratio() < 0.8 for t in known + [u["t"] for u in uniq]):
            uniq.append(a)
    if not uniq or not known:
        return uniq
    old = "\n".join("- " + t for t in known)
    new = "\n".join(f"{i}. {a['t']} — {a['x'][:120]}" for i, a in enumerate(uniq))
    prompt = ("Є список вже опублікованих новин і список нових. Поверни JSON-масив номерів НОВИХ новин, які розповідають "
              "про ту саму подію, що вже опублікована або що нова новина з меншим номером. Якщо повторів немає, поверни []. "
              "Відповідай тільки масивом.\n\nОпубліковані:\n" + old + "\n\nНові:\n" + new)
    try:
        r = client.messages.create(model=MODEL, max_tokens=4000, messages=[{"role": "user", "content": prompt}])
        txt = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
        drop = {i for i in json.loads(re.search(r"\[.*?\]", txt, re.S).group(0)) if isinstance(i, int)}
        print(f"Дублів відкинуто: {len(drop)}")
        return [a for i, a in enumerate(uniq) if i not in drop]
    except Exception as ex:
        print("Помилка перевірки дублів", ex)
        return uniq

def main():
    client = Anthropic()
    news, seen = load(NEWS), set(load(SEEN))
    added = []
    process(client, gather(FEEDS_WORLD, 20, MAX_NEW_WORLD, seen), False, seen, added)
    process(client, preselect(client, gather(FEEDS_GENERAL, 25, 150, seen), seen, MAX_NEW_GENERAL), False, seen, added)
    n_world = len(added)
    ua_entries = gather(FEEDS_UA, 30, 150, seen)
    process(client, preselect(client, ua_entries, seen, MAX_NEW_UA), True, seen, added)
    added = dedupe(client, news, added)
    news = (added + news)[:KEEP]
    NEWS.write_text(json.dumps(news, ensure_ascii=False, indent=1), encoding="utf-8")
    SEEN.write_text(json.dumps(sorted(seen)[-4000:]), encoding="utf-8")
    print(f"Додано {len(added)} нових (світ: {n_world}, Україна: {len(added) - n_world}), усього {len(news)}")

main()
