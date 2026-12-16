"""Posting details for new items, so the Claude task can judge fit without opening pages.

For each new posting (and each posting of a source read for the first time) this adds item["details"]:
  location, abroad, work_mode, dutch (+ evidence), years, sql / api / python mentions,
  seniority, page_says_filled, and a trimmed text excerpt (intro + requirements section).

Text comes from the job-board feed when it includes the description (Greenhouse, Ashby,
Recruitee, Lever, Personio, Booking); otherwise the posting page is opened in the browser
and its JobPosting JSON-LD (or the visible page text) is used.
"""
import html
import json
import re

from watch import NL_PLACES, REMOTE_EU, is_label

MAX_PAGES = 30          # posting pages opened per run (feeds with text don't count)
EXCERPT = 2500          # characters of text passed to the task per posting

NICE = re.compile(r"\b(plus|bonus|nice[- ]to[- ]have|advantage|preferred|asset|beneficial|desirable|pré|pluspunt)\b", re.I)
REQ = re.compile(r"\b(fluent|fluency|native|excellent|good|strong|proficien\w*|business[- ]level|professional|"
                 r"written and (spoken|verbal)|spoken and written|verbal and written|must|required|mandatory|"
                 r"essential|necessary|prerequisite|speak|vloeiend|uitstekend|goede?|vereist|verplicht|beheersing)\b", re.I)
DUTCH_WORDS = {"jij", "jouw", "je", "wij", "we", "het", "een", "voor", "zijn", "ons", "onze", "bij", "werk",
               "ervaring", "functie", "wat", "wie", "naar", "ook", "niet", "heb", "hebt", "binnen", "vacature"}
REQ_HEAD = re.compile(r"(what you (bring|need|have|'ll need)|requirements|qualifications|who you are|about you|"
                      r"your profile|you have|you bring|what we('re| are) looking for|must[- ]haves?|"
                      r"wat (breng|vragen|neem) |wie ben jij|jouw profiel|functie-?eisen)", re.I)


def clean(raw):
    """HTML (possibly entity-escaped) or plain text -> one-space plain text with line breaks kept."""
    t = html.unescape(html.unescape(raw or ""))
    t = re.sub(r"(?i)<\s*(br|/p|/li|/h\d|/div|li)[^>]*>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[ \t\r\f\v ]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t).strip()


def in_nl(loc):
    low = (loc or "").lower()
    return any(p in low for p in NL_PLACES) or bool(REMOTE_EU.search(loc or ""))


FOREIGN = re.compile(
    r"\b(london|uk|united kingdom|england|scotland|ireland|dublin|berlin|munich|m[uü]nchen|hamburg|frankfurt|cologne|"
    r"germany|deutschland|paris|france|madrid|barcelona|valencia|spain|lisbon|porto|portugal|milan|rome|florence|italy|"
    r"brussels|antwerp|ghent|belgium|luxembourg|zurich|geneva|switzerland|vienna|austria|copenhagen|denmark|"
    r"stockholm|sweden|oslo|norway|helsinki|finland|warsaw|krak[oó]w|poland|prague|czech|budapest|hungary|"
    r"bucharest|romania|sofia|bulgaria|athens|greece|istanbul|turkey|tallinn|estonia|vilnius|lithuania|riga|latvia|"
    r"kyiv|ukraine|tel aviv|israel|dubai|uae|india|hyderabad|bangalore|bengaluru|pune|mumbai|delhi|singapore|"
    r"hong kong|china|shanghai|tokyo|japan|sydney|melbourne|australia|toronto|vancouver|canada|new york|"
    r"san francisco|chicago|austin|seattle|boston|usa|united states|mexico|s[aã]o paulo|brazil|cape town|"
    r"johannesburg|south africa|manila|philippines|kuala lumpur|malaysia)\b", re.I)


def abroad(loc):
    """True only if the location names a place outside NL and no Dutch / remote-Europe option; else False or None."""
    loc = (loc or "").strip()
    if not loc:
        return None
    if in_nl(loc) or re.search(r"remote[^|/]{0,20}\b(europe|emea|eu)\b|\b(europe|emea)\b[^|/]{0,20}remote", loc, re.I):
        return False
    return True if FOREIGN.search(loc) else None


def snippet(text, m, width=70):
    s, e = max(0, m.start() - width), min(len(text), m.end() + width)
    return " ".join(text[s:e].split())


def dutch_language(text):
    words = re.findall(r"[a-zà-ÿ]+", (text or "").lower())
    if len(words) < 5:
        return False
    return sum(w in DUTCH_WORDS for w in words) / len(words) > 0.08


def dutch_need(text, title=""):
    """('required' | 'nice-to-have' | 'mentioned - check' | 'Dutch-language posting' | 'not mentioned', evidence)."""
    found = {}
    for sent in re.split(r"(?<=[.!?;])\s+|\n", text or ""):
        if not re.search(r"\b(dutch|nederlands|nederlandse)\b", sent, re.I):
            continue
        if NICE.search(sent):
            found.setdefault("nice-to-have", sent)
        elif REQ.search(sent):
            found.setdefault("required", sent)
        else:
            found.setdefault("mentioned - check", sent)
    for level in ("required", "nice-to-have", "mentioned - check"):
        if level in found:
            return level, " ".join(found[level].split())[:200]
    if dutch_language(title) or dutch_language((text or "")[:1500]):
        return "Dutch-language posting", ""
    return "not mentioned", ""


def excerpt(text):
    if len(text) <= EXCERPT:
        return text
    m = REQ_HEAD.search(text, 300)
    if m:
        head = text[:800]
        return head + " [...] " + text[m.start():m.start() + EXCERPT - 800]
    return text[:EXCERPT]


def analyse(title, location, text):
    text = clean(text)
    low = text.lower()
    dutch, ev = dutch_need(text, title)
    d = {
        "location": location or "",
        "abroad": abroad(location),
        "work_mode": next((m for m, p in [("remote", r"fully remote|remote[- ]first|\bremote\b"),
                                           ("hybrid", r"\bhybrid\b|\bhybride\b"),
                                           ("on-site", r"on-?site|office[- ]based|in the office|op kantoor")]
                           if re.search(p, low)), ""),
        "dutch": dutch,
        "dutch_evidence": ev,
        "years": [snippet(text, m, 40) for m in
                  re.finditer(r"\b\d{1,2}\s*(?:\+|-|–|to)?\s*\d{0,2}\s*\+?\s*(?:years|yrs|jaar)\b", low)][:3],
        "sql": bool(re.search(r"\bsql\b|bigquery|\bdbt\b", low)),
        "api": bool(re.search(r"\bapis?\b|postman|\brest\b|webhooks?|\bjson\b", low)),
        "python": bool(re.search(r"\bpython\b", low)),
        "seniority": ", ".join(sorted({m.lower().rstrip(".") for m in re.findall(
            r"\b(senior|sr\.?|lead|principal|head|director|staff|junior|jr|intern|internship|associate|vp|medior)\b",
            title or "", re.I)})),
        "page_says_filled": bool(re.search(r"has been filled|no longer (available|accepting)|vacature is (gesloten|vervuld)", low)),
        "text": excerpt(text),
    }
    return d


# ---------- posting pages (when the feed gave no text) ----------
JSONLD_JS = """() => {
  const out = [];
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    try { out.push(JSON.parse(s.textContent)); } catch (e) {}
  }
  return out;
}"""


def _jobposting(blobs):
    stack = list(blobs)
    while stack:
        b = stack.pop()
        if isinstance(b, list):
            stack += b
        elif isinstance(b, dict):
            t = b.get("@type")
            if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                return b
            stack += [v for k, v in b.items() if k == "@graph"]
    return None


def _ld_location(jp):
    locs = jp.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    parts = []
    for l in locs:
        a = (l or {}).get("address") or {}
        if isinstance(a, str):
            parts.append(a)
        else:
            c = a.get("addressCountry")
            c = c.get("name") if isinstance(c, dict) else c
            parts.append(", ".join(x for x in [a.get("addressLocality"), c] if x))
    loc = " / ".join(p for p in parts if p)
    if str(jp.get("jobLocationType", "")).upper() == "TELECOMMUTE":
        loc = (loc + " (remote)").strip()
    return loc


def from_page(page, url):
    """Return (text, location, title) from a posting page."""
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass
    page.wait_for_timeout(1500)
    jp = _jobposting(page.evaluate(JSONLD_JS))
    if jp and jp.get("description"):
        return clean(jp["description"]), _ld_location(jp), jp.get("title") or _heading(page)
    body = page.inner_text("body")
    return body, "", _heading(page)


def _heading(page):
    """Job title as shown on the posting page: first heading that isn't a label, else the tab title."""
    for t in page.locator("h1, h2").all_inner_texts()[:5] + [page.title()]:
        t = " ".join((t or "").split())
        if t and not is_label(t):
            return t[:150]
    return ""


def enrich(items, browser_ctx_factory):
    """Add item['details'] to each real posting in items. Returns (with_text, without_text)."""
    todo = [it for it in items if not str(it.get("id", "")).startswith(("page-", "list-"))]
    need_page = [it for it in todo if not it.get("text")]
    pages_opened, failed = 0, 0
    if need_page:
        try:
            with browser_ctx_factory() as ctx:
                for it in need_page:
                    if pages_opened >= MAX_PAGES:
                        break
                    page = ctx.new_page()
                    try:
                        text, loc, title = from_page(page, it["url"])
                        it["text"] = text
                        if title and is_label(it.get("title")):
                            it["title"] = title      # the careers page gave only a label ("Job")
                        if loc:
                            it["page_location"] = loc
                    except Exception:
                        failed += 1
                    finally:
                        pages_opened += 1
                        page.close()
        except Exception:
            pass
    with_text = 0
    for it in todo:
        text = it.pop("text", "") or ""
        loc = it.pop("page_location", "") or it.get("location") or ""   # posting page beats card text
        if text.strip():
            with_text += 1
            it["details"] = analyse(it.get("title", ""), loc, text)
        else:
            it["details"] = {"location": loc, "abroad": abroad(loc), "text": "",
                             "note": "no description captured - open the page"}
    return with_text, len(todo) - with_text
