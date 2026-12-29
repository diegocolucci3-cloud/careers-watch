"""Posting details for new items, so the Claude task can judge fit without opening pages.

For each new posting (and each posting of a source read for the first time) this adds item["details"]:
  location, abroad, work_mode, dutch (+ evidence), years, sql / api / python mentions,
  seniority, page_says_filled, and a text excerpt (opening lines, duties, requirements; perks left out).

Text comes from the job-board feed when it includes the description (Greenhouse, Ashby,
Recruitee, Lever, Personio, Booking); otherwise the posting page is opened in the browser
and its JobPosting JSON-LD (or the visible page text) is used.
"""
import html
import json
import os
import re

from watch import NL_PLACES, REMOTE_EU, is_label

MAX_PAGES = int(os.environ.get("MAX_PAGES", "30"))   # posting pages opened per run (feeds with text don't count)
EXCERPT = 5000          # characters of text passed to the task per posting
MIN_TEXT = 200          # shorter "descriptions" are placeholders (Bol's feed only holds "x"): open the page instead
INTRO = 600             # of which: opening lines, when the rest has to be cut

NICE = re.compile(r"\b(plus|bonus|nice[- ]to[- ]have|advantage|preferred|asset|beneficial|desirable|pré|pluspunt)\b", re.I)
REQ = re.compile(r"\b(fluent|fluency|native|excellent|good|strong|proficien\w*|business[- ]level|professional|"
                 r"written and (spoken|verbal)|spoken and written|verbal and written|must|required|mandatory|"
                 r"essential|necessary|prerequisite|speak|vloeiend|uitstekend|goede?|vereist|verplicht|beheersing)\b", re.I)
DUTCH_WORDS = {"jij", "jouw", "je", "wij", "we", "het", "een", "voor", "zijn", "ons", "onze", "bij", "werk",
               "ervaring", "functie", "wat", "wie", "naar", "ook", "niet", "heb", "hebt", "binnen", "vacature"}
# Section headings. Matched at the start of a short line only: the same words turn up in the middle of
# sentences ("translate requirements into ...", "you have no problem ..."), where the text was cut before.
REQ_HEAD = re.compile(
    r"what (do )?(you|you'll|you will|we) ?(need|bring|have|ask|expect|look for)|what (we're|we are|are we) looking for|"
    r"what you('ll| will) (need|bring)|(minimum |basic |preferred |key |job |role )?(requirements?|qualifications?)\b|"
    r"who (you are|are you)|about you\b|(your|the|ideal|candidate) ?(candidate )?profile|you (have|bring)\b|you('re| are) (someone|a )|"
    r"(must|nice)[- ]?(to )?haves?|(your )?(skills|experience)\b|(is this|does this sound like) you|this is you|"
    r"what will you (bring|need)|who (are we|we are|we're) looking for|how about you|even better if|"
    r"how to succeed|knowledge and skills|wie zoeken (we|wij)|succesfactoren|mooi meegenomen|"
    r"wat (breng|vragen|neem|verwachten|heb) |wie ben jij|dit ben jij|dit breng|jouw profiel|jij (hebt|bent)|functie-?eisen", re.I)
DUTY_HEAD = re.compile(
    r"what (you'll|you will|will you|you|you'd) ?(be )?(do|doing|ship|own|work on|deliver|be responsible)|"
    r"(your |the |key |main |core |job |role )*(responsibilities|duties|tasks|accountabilities|impact|mission|role|challenge|job)\b|"
    r"roles? (and|&) responsibilities|rol(len)? en verantwoordelijkheden|your ownership|you will:?$|key result areas|about (the|this) (role|job|position)|in this role|the (opportunity|position)|"
    r"(these are|as an? .{3,60}you)|how you('ll| will) (make|contribute)|day[- ]to[- ]day|a (typical )?day|job description|"
    r"wat ga (je|jij) doen|wat (je|jij) (gaat )?doe|jouw (rol|functie|taken|werk)|de (functie|rol)|dit ga (je|jij)|(over )?de vacature", re.I)
PERK_HEAD = re.compile(
    r"what (we|we'll|we will|you'll|you will|you|you can|do we|'s in it)( can)? ?(offer|get|give|gain|receive|expect from us|for you)|what's in it|"
    r"what's in (it|store)|(our |your |the )?(perks|benefits)|why (join|you'll love|work|us|choose)|we offer|our offer|"
    r"(diversity|equal opportunit|inclusion)|about (us|our company|the company)|"
    r"at \w+, this is how we play|(how to apply|application process|recruitment process|hiring process|interview process|next steps)|"
    r"rewards and benefits|beloning(en)? en|working at \w+$|additional information$|"
    r"wat (wij|we) bieden|wat bieden (wij|we)|wat (krijg|bieden)|dit (krijg|bieden)|(onze )?arbeidsvoorwaarden|ons aanbod|over ons|solliciteren", re.I)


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


def heading(line):
    """'req' | 'duty' | 'perk' if the line is a section heading, else None."""
    l = re.sub(r"^[^\w']+", "", line.replace("\u2019", "'")).strip()
    if not l or len(l) > 70 or l.endswith((".", ",", ";")) or len(l.split()) > 11:
        return None
    for kind, pat in (("perk", PERK_HEAD), ("req", REQ_HEAD), ("duty", DUTY_HEAD)):
        m = pat.match(l)
        # a bullet like "Experience with Jira" or "You have 3 years ..." is content, not a heading
        if m and (len(l) - m.end() <= 25 or l.endswith((":", "?"))) and not re.search(r"\d", l):
            if kind != "req" or l.endswith((":", "?")) or not re.match(r"(?i)(you (have|bring)|jij (hebt|bent)|skills|experience)\b.{8,}", l):
                return kind
    return None


def cut(t, n):
    """At most n characters, ending at a line or sentence end where possible."""
    if len(t) <= n:
        return t
    p = max(t.rfind("\n", 0, n), t.rfind(". ", 0, n) + 1)
    return t[:p if p > n * 0.6 else n].rstrip() + " [...]"


def excerpt(text):
    """The posting without its perks, about-us and how-to-apply sections. If that is still too long:
    opening lines + duties + requirements, each with its own share, so neither pushes the other out."""
    if len(text) <= EXCERPT:
        return text
    parts, kind = [["intro", ""]], None
    for line in text.split("\n"):
        k = heading(line)
        if k and k != kind:
            parts.append([k, ""])
            kind = k
        parts[-1][1] += line + "\n"
    body = "\n".join(p[1].strip() for p in parts if p[0] != "perk").strip()
    if len(body) < 600:              # the headings misled us: better too much than too little
        body, parts = text, [["intro", text]]
    if len(body) <= EXCERPT:
        return body
    sec = {k: "\n".join(p[1].strip() for p in parts if p[0] == k) for k in ("intro", "duty", "req")}
    if not (sec["duty"] or sec["req"]):
        # no headings at all (text in one block): start plus the end, where requirements usually are
        return cut(body, EXCERPT * 3 // 5) + "\n" + body[-(EXCERPT * 2 // 5):]
    # without a duties heading the duties sit in the opening text, so that gets the larger share
    intro = cut(sec["intro"].strip(), INTRO if sec["duty"] and sec["req"] else EXCERPT // 2)
    room = EXCERPT - len(intro)
    duty, req = sec["duty"], sec["req"]
    d_room = max(room // 2, room - len(req))
    r_room = max(room // 2, room - len(duty))
    return "\n".join(x for x in (intro, cut(duty, d_room), cut(req, r_room)) if x)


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
        text = clean(jp["description"])
        if len(text) < 400:                  # some sites put only a teaser in the structured data (Picnic)
            body = page.inner_text("body")
            text = body if len(body) > len(text) else text
        return text, _ld_location(jp), jp.get("title") or _heading(page)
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
    need_page = [it for it in todo if len(clean(it.get("text"))) < MIN_TEXT]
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
        if len(clean(text)) >= MIN_TEXT:
            with_text += 1
            it["details"] = analyse(it.get("title", ""), loc, text)
        else:
            it["details"] = {"location": loc, "abroad": abroad(loc), "text": "",
                             "note": "no description captured - open the page"}
    return with_text, len(todo) - with_text
