"""Support inbox: sorts every customer email, drafts the reply from your own help articles, and queues it for a person to approve.

Run:  python3 run.py     (reads sample/inbox/*.txt, sample/help-articles.md and sample/customers.csv, writes to out/)

For each email it works out the topic (weighted keywords), how urgent it is, the tone, and the help article that fits
best (TF-IDF cosine similarity, written here in plain Python). A reply is drafted only when the topic is routine and
the article matches well. Complaints, anything that mentions a regulator, a lawyer or the press, vulnerable customers,
safety issues and weak matches go to a person, with the reason. Nothing is ever sent: a person approves every reply.
"""
import csv, glob, html, io, math, os, re
from collections import Counter
from email.message import EmailMessage
from email.utils import parseaddr

import common
from common import IN, OUT, Problems, a_date, a_datetime, number, one_line, read_rows, read_text, slug, stop, write

COMPANY = "Brightfield Energy"
REPLY_FROM = "help@example.com"
MIN_CONFIDENCE = 0.30                 # below this similarity no reply is drafted
GOOD_CONFIDENCE = 0.50                # from here the match is called "strong"

# ---- topic: weighted keywords (a phrase in the subject line counts double) ------------------------------------------
TOPICS = {
    "Power cut": {"power cut": 5, "no power": 5, "no electricity": 5, "outage": 4, "blackout": 4, "lights went out": 3,
                  "power is off": 4, "power off": 4, "lost power": 4},
    "Complaint": {"complaint": 5, "complain": 4, "unacceptable": 3, "disgraceful": 3, "appalling": 3, "ombudsman": 3,
                  "regulator": 3, "compensation": 3, "fed up": 2},
    "Moving home": {"moving home": 5, "moving house": 5, "move out": 4, "moving out": 4, "new address": 4, "move in": 3,
                    "moving": 2, "tenancy": 3, "new house": 3, "new flat": 3},
    "Cancelling": {"cancel": 4, "cancellation": 4, "switch supplier": 4, "switch to another": 4, "switch away": 4,
                   "close my account": 5, "exit fee": 4, "end my contract": 4, "leaving": 2},
    "Direct debit": {"direct debit": 5, "payment date": 4, "monthly payment": 3, "monthly amount": 3, "payday": 2},
    "Meter reading": {"meter reading": 5, "reading": 2, "meter": 2, "smart meter": 3},
    "Refund": {"refund": 5, "in credit": 4, "money back": 4, "overpaid": 3, "credit": 2},
    "Paying your bill": {"payment plan": 5, "instalments": 4, "installments": 4, "struggling to pay": 5, "cannot pay": 4,
                         "can't pay": 4, "afford": 3, "behind on": 3, "arrears": 4, "spread": 2},
    "Billing": {"bill": 3, "standing charge": 4, "unit rate": 4, "statement": 3, "charges": 2, "charged": 2, "invoice": 2,
                "kwh": 2, "higher": 1},
    "Spam": {"lottery": 5, "winner": 3, "prize": 4, "click here": 4, "bitcoin": 5, "crypto": 4, "seo": 4, "unsubscribe": 3,
             "limited offer": 3, "act now": 3, "guaranteed": 2, "investment opportunity": 5, "congratulations": 2},
}
ROUTINE = ("Billing", "Meter reading", "Direct debit", "Moving home", "Cancelling", "Refund", "Paying your bill")
ABOUT = {"Billing": "your bill", "Meter reading": "your meter reading", "Direct debit": "your direct debit",
         "Moving home": "moving home", "Cancelling": "leaving us", "Refund": "a refund", "Paying your bill": "paying your bill"}
BASE_URGENCY = {"Power cut": 60, "Complaint": 35, "Paying your bill": 25, "Cancelling": 20, "Refund": 15}

# ---- words that send an email to a person ---------------------------------------------------------------------------
ESCALATE = {"a regulator": ("regulator", "ombudsman", "watchdog", "trading standards"),
            "a lawyer": ("lawyer", "solicitor", "legal action", "take you to court", "small claims", "sue you"),
            "the press": ("newspaper", "journalist", "the press", "the papers", "local paper", "go public")}
VULNERABLE = ("elderly", "pensioner", "disabled", "disability", "wheelchair", "oxygen", "dialysis", "medical equipment",
              "stairlift", "carer", "dementia", "terminally ill", "live alone", "on my own", "newborn", "priority services",
              "partially sighted", "registered blind")
SAFETY = ("sparks", "sparking", "burning smell", "smell burning", "smell of burning", "smell gas", "smell of gas",
          "exposed wire", "bare wire", "electric shock", "on fire", "smoke", "carbon monoxide", "fallen cable", "cable down")
URGENT_WORDS = ("urgent", "immediately", "asap", "as soon as possible", "emergency", "today", "still waiting", "right now")
ANGRY = ("angry", "furious", "disgusted", "unacceptable", "appalling", "ridiculous", "useless", "terrible", "worst",
         "fed up", "disgraceful", "rubbish", "a joke", "sick of", "ignored", "shocking", "awful", "nobody")
KIND = ("thanks", "thank you", "please", "grateful", "appreciate", "kind", "happy", "cheers")

STOP = set("""a about above after again all also am an and any are as at be because been before being below between both but
by can could did do does doing down during each few for from further had has have having he her here hers him his how i if in
into is it its just me more most my no nor not now of off on once only or other our ours out over own same she should so some
such than that the their them then there these they this those through to too under until up very was we were what when where
which while who whom why will with would you your yours hello hi dear thanks thank please regards sincerely get got like need
want know us one""".split())


def tokens(text):
    """Lower-case words with the commonest endings trimmed, so 'readings' and 'reading' are the same word."""
    out = []
    for w in re.findall(r"[a-z]+", text.lower().replace("'", "")):
        if w in STOP or len(w) < 2:
            continue
        for end in ("ments", "ment", "ings", "ing", "ies", "ed", "es", "s"):
            if w.endswith(end) and len(w) - len(end) >= 4:
                w = w[:-len(end)]
                break
        out.append(w)
    return out


def count(text, phrase):
    return len(re.findall(r"(?<![a-z])" + re.escape(phrase), text))


def found(text, phrases):
    return [p for p in phrases if count(text, p)]


# ---- retrieval: TF-IDF and cosine similarity over the help articles -------------------------------------------------
def read_articles(path, problems):
    articles, current = [], None
    for line in read_text(path).split("\n"):
        if line.startswith("## "):
            current = {"title": one_line(line[3:]), "steps": []}
            articles.append(current)
            continue
        step = re.match(r"\s*(?:\d+[.)]|[-*])\s+(.+)", line)
        if current is not None and step:
            current["steps"].append(one_line(step.group(1)))
    good = []
    for a in articles:
        if not a["title"] or not a["steps"]:
            problems.add(f"help-articles.md: {a['title'] or 'an article with no title'}", "it has no numbered steps, so it cannot be used in a reply")
        else:
            good.append(a)
    return good


def weigh(words, idf):
    tf = Counter(w for w in words if w in idf)
    return {w: (1 + math.log(n)) * idf[w] for w, n in tf.items()}


def cosine(a, b):
    dot = sum(v * b.get(w, 0.0) for w, v in a.items())
    na, nb = math.sqrt(sum(v * v for v in a.values())), math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


class Library:
    """The help articles as TF-IDF vectors. rank(text) gives every article with its similarity, best first."""

    def __init__(self, articles):
        self.articles = articles
        docs = [tokens((a["title"] + " ") * 3 + " ".join(a["steps"])) for a in articles]      # the title counts three times
        df = Counter(w for d in docs for w in set(d))
        self.idf = {w: math.log((len(docs) + 1) / (n + 1)) + 1 for w, n in df.items()}
        self.vectors = [weigh(d, self.idf) for d in docs]

    def rank(self, text):
        q = weigh(tokens(text), self.idf)
        scored = [(cosine(q, v), i) for i, v in enumerate(self.vectors)]
        return [(round(s, 3), self.articles[i]) for s, i in sorted(scored, key=lambda x: (-x[0], x[1]))]


# ---- reading the inbox ----------------------------------------------------------------------------------------------
def read_email(path):
    """One email file as a dictionary. Raises ValueError with a plain reason when it cannot be answered."""
    text = read_text(path).strip("\n")
    head, _, body = text.partition("\n\n")
    headers = {}
    for line in head.split("\n"):
        m = re.match(r"([A-Za-z-]+):\s*(.*)$", line)
        if not m:                                              # not a header block at all: the whole file is the message
            headers, body = {}, text
            break
        headers[m.group(1).lower()] = one_line(m.group(2))
    if "from" not in headers:
        raise ValueError("it has no From: line, so there is nobody to reply to")
    shown, address = parseaddr(headers["from"])
    address = address.lower()
    if not re.fullmatch(r"[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+", address):
        raise ValueError(f"the From: address '{headers['from']}' is not an email address")
    body = body.strip()
    if not body and not headers.get("subject"):
        raise ValueError("it has no subject and no message")
    try:
        when = a_datetime(headers.get("date", ""))
    except ValueError:
        when = None                                            # still answered; it just sorts after dated emails
    return {"file": os.path.basename(path), "from": address, "shown": one_line(shown), "when": when,
            "subject": headers.get("subject", "") or "(no subject)", "body": body}


def read_customers(path, problems):
    people = {}
    if not os.path.exists(path):
        problems.add("customers.csv", "the file is missing, so every reply uses a neutral greeting")
        return people
    for n, row in enumerate(read_rows(path), 2):
        address = one_line(row.get("email")).lower()
        if "@" not in address:
            problems.add(f"customers.csv row {n}", f"'{address}' is not an email address")
            continue
        if address in people:
            problems.add(f"customers.csv row {n}", f"{address} is listed twice; the first row was kept")
            continue
        try:
            tickets = int(number(row.get("open_tickets") or "0", "open_tickets"))
        except ValueError as e:
            problems.add(f"customers.csv row {n}", f"{e}; counted as 0")
            tickets = 0
        try:
            since = a_date(row.get("since")).isoformat()
        except ValueError:
            since = ""
        people[address] = {"name": one_line(row.get("name")), "plan": one_line(row.get("plan")), "since": since, "tickets": max(0, tickets)}
    return people


# ---- deciding ---------------------------------------------------------------------------------------------------------
def topic_scores(subject, body):
    s, b = subject.lower(), body.lower()
    return {t: sum(w * (2 * min(count(s, k), 1) + min(count(b, k), 2)) for k, w in words.items()) for t, words in TOPICS.items()}


def tone_of(text):
    low = text.lower()
    score = sum(min(count(low, w), 2) for w in KIND) - 2 * sum(min(count(low, w), 2) for w in ANGRY)
    if low.count("!") >= 3:
        score -= 1
    if len(re.findall(r"\b[A-Z]{4,}\b", text)) >= 3:
        score -= 1
    return score, ("Angry" if score <= -4 else "Frustrated" if score <= -1 else "Calm")


def urgency_word(score):
    return "Urgent" if score >= 70 else "High" if score >= 45 else "Normal" if score >= 20 else "Low"


def decide(case, customer, library):
    """Fill in topic, urgency, tone, best article, route and reason for one sender's emails."""
    mails = case["emails"]
    subject = " ".join(m["subject"] for m in mails)
    body = "\n".join(m["body"] for m in mails)
    text = (subject + "\n" + body).lower()
    scores = topic_scores(subject, body)
    best = max(TOPICS, key=lambda t: (scores[t], -list(TOPICS).index(t)))
    topic = best if scores[best] >= 3 else "Other"
    spam = scores["Spam"] >= 10 or (scores["Spam"] >= 6 and customer is None)
    if spam:
        topic = "Spam"
    elif topic == "Spam":                                      # a known customer using one of those words is not spam
        rest = {t: v for t, v in scores.items() if t != "Spam"}
        best = max(rest, key=lambda t: (rest[t], -list(TOPICS).index(t)))
        topic = best if rest[best] >= 3 else "Other"
    tone_score, tone = tone_of(subject + "\n" + body)
    ranked = library.rank(subject + " " + subject + " " + body)          # the subject line counts twice
    confidence, article = ranked[0]
    mentions = [who for who, words in ESCALATE.items() if found(text, words)]
    vulnerable = found(text, VULNERABLE)
    age = [int(a) for a in re.findall(r"\b(?:i am|i'm|aged|age)\s+(\d{2,3})\b", text)]
    if any(75 <= a <= 120 for a in age):
        vulnerable.insert(0, f"age {max(a for a in age if a <= 120)}")
    safety = found(text, SAFETY)
    if topic == "Power cut":
        safety.insert(0, "loss of supply")
    complaint = topic == "Complaint" or scores["Complaint"] >= 5

    plan = (customer or {}).get("plan", "")
    hurry = found(text, URGENT_WORDS)
    urgency = BASE_URGENCY.get(topic, 10) + min(20, 10 * len(hurry)) + min(30, 15 * (len(mails) - 1))
    urgency += 10 if plan.lower().startswith("business") else 0
    urgency += min(10, 5 * (customer or {}).get("tickets", 0))
    urgency += (25 if safety else 0) + (20 if vulnerable else 0) + (15 if mentions else 0) + (10 if tone == "Angry" else 0)
    if spam:
        urgency = 0

    reasons = []
    if spam:
        route = "spam"
        reasons.append("It reads like spam" + ("" if customer else " and the sender is not a customer") + ", so it was set aside.")
    else:
        if safety:
            reasons.append("it is a safety issue (" + ", ".join(safety[:3]) + ")")
        if complaint:
            reasons.append("it is a complaint")
        if mentions:
            reasons.append("it mentions " + " and ".join(mentions))
        if vulnerable:
            reasons.append("the customer may be vulnerable (" + ", ".join(vulnerable[:3]) + ")")
        if not reasons and topic not in ROUTINE:
            reasons.append("the topic is not one of the routine ones")
        if not (safety or complaint or mentions or vulnerable) and confidence < MIN_CONFIDENCE:
            reasons.append(f"no help article matches well enough (best match {confidence:.2f}, needs {MIN_CONFIDENCE:.2f})")
        if reasons:
            route = "person"
            reasons = ["Needs a person because " + "; ".join(reasons) + "."]
        else:
            route = "draft"
            reasons = [f"Drafted because {topic.lower()} is a routine topic and the article matches well ({confidence:.2f})."]
        if len(mails) > 1:
            reasons.append(f"This person has written {len(mails)} times, which raised the urgency.")
    case.update(topic=topic, scores=scores, tone=tone, tone_score=tone_score, article=article, confidence=confidence, ranked=ranked,
                urgency=urgency, urgency_word=urgency_word(urgency) if not spam else "None", route=route, reason=" ".join(reasons),
                customer=customer, hurry=hurry)


def draft_text(case):
    """The reply: greeting, the article's own steps, nothing else promised."""
    c, a = case["customer"], case["article"]
    first = one_line(c["name"]).split(" ")[0] if c and one_line(c["name"]) else ""
    lines = [f"Hello {first}," if first else "Hello,", "",
             f"Thank you for your email about {ABOUT.get(case['topic'], 'your account')}."
             + (" I am sorry you have had to write to us more than once." if len(case["emails"]) > 1 else ""), "",
             f"Here are the steps from our help article \"{a['title']}\":", ""]
    lines += [f"{n}. {step}" for n, step in enumerate(a["steps"], 1)]
    lines += ["", "If these steps do not answer your question, just reply to this email.", "", "Kind regards,", "Customer support", COMPANY]
    return "\n".join(lines) + "\n"


def save_draft(case, position):
    name = (case["customer"] or {}).get("name") or case["from"].split("@")[0]
    rel = f"drafts/{position}-{slug(name, 'customer')}.eml"
    mail = EmailMessage()
    mail["To"], mail["From"] = one_line(case["from"]), REPLY_FROM
    mail["Subject"] = one_line("Re: " + case["emails"][0]["subject"])[:200]
    mail["X-Status"] = "Draft - waiting for a person to approve"
    mail.set_content(case["draft"], cte="8bit")                 # plain lines, easy to read in any mail app
    path = os.path.join(OUT, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(bytes(mail))
    return rel


# ---- the report page --------------------------------------------------------------------------------------------------
CSS = """
:root{--bg:#f5f5f7;--ink:#1d1d1f;--dim:#6e6e73;--card:rgba(255,255,255,.72);--inner:rgba(255,255,255,.6);--line:rgba(0,0,0,.1);
--accent:#0071e3;--link:#0066cc;--chip:rgba(0,0,0,.06);--tint:rgba(0,113,227,.1);--w1:rgba(0,113,227,.2);--w2:rgba(142,142,160,.22)}
@media (prefers-color-scheme:dark){:root{--bg:#0a0a0c;--ink:#f5f5f7;--dim:#a1a1a6;--card:rgba(30,30,34,.66);--inner:rgba(255,255,255,.05);
--line:rgba(255,255,255,.14);--link:#4aa8ff;--chip:rgba(255,255,255,.1);--tint:rgba(41,151,255,.18);--w1:rgba(0,113,227,.3);--w2:rgba(120,120,150,.2)}}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",Inter,system-ui,sans-serif;
font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}
body::before{content:"";position:fixed;inset:-80px;z-index:-1;filter:blur(40px);background:radial-gradient(42% 36% at 12% 4%,var(--w1),transparent 72%),
radial-gradient(40% 34% at 92% 10%,var(--w2),transparent 72%),radial-gradient(46% 40% at 60% 100%,var(--w1),transparent 74%)}
.wrap{max-width:1100px;margin:0 auto;padding:32px 16px 48px}
h1{font-size:28px;line-height:1.15;letter-spacing:-.02em;margin:0 0 8px;font-weight:700}
h2{font-size:20px;letter-spacing:-.01em;margin:32px 0 12px;font-weight:600}
h3{font-size:15px;margin:0;font-weight:600;overflow-wrap:anywhere}
p{margin:0}.dim{color:var(--dim)}.small{font-size:13px}
.glass{background:var(--card);border:1px solid var(--line);border-radius:16px;-webkit-backdrop-filter:blur(24px) saturate(1.6);
backdrop-filter:blur(24px) saturate(1.6);box-shadow:0 1px 2px rgba(0,0,0,.04),0 8px 24px rgba(0,0,0,.05)}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:24px 0 12px}
.kpi{padding:16px}.kpi b{display:block;font-size:28px;line-height:1.1;letter-spacing:-.02em;font-weight:700}
.kpi span{display:block;font-size:13px;margin-top:4px}.kpi small{display:block;font-size:12px;color:var(--dim);margin-top:2px}
.kpi.lead b{color:var(--link)}
.note{padding:12px 16px;margin-top:12px;font-size:13px;color:var(--dim)}
.case{padding:16px;margin-bottom:16px}
.top{display:flex;gap:12px;align-items:flex-start;justify-content:space-between;flex-wrap:wrap}
.who{display:flex;gap:12px;align-items:flex-start;min-width:0}
.num{flex:none;min-width:32px;height:32px;padding:0 8px;border-radius:10px;background:var(--chip);display:flex;align-items:center;justify-content:center;font-weight:600;font-size:13px}
.chips{display:flex;gap:8px;flex-wrap:wrap}
.chip{font-size:12px;font-weight:600;padding:4px 10px;border-radius:999px;background:var(--chip);white-space:nowrap}
.chip.solid{background:var(--accent);color:#fff}.chip.tint{background:var(--tint);color:var(--link)}.chip.line{background:none;border:1px solid var(--line);color:var(--dim)}
.facts{display:grid;grid-template-columns:repeat(4,1fr);gap:12px 16px;margin:16px 0 0}
.facts div{min-width:0}.facts dt{font-size:12px;color:var(--dim)}.facts dd{margin:2px 0 0;font-weight:600;overflow-wrap:anywhere}
.facts dd small{font-weight:400;color:var(--dim);font-size:12px}
.meter{height:4px;border-radius:2px;background:var(--chip);margin-top:6px;overflow:hidden}.meter i{display:block;height:100%;background:var(--accent);border-radius:2px}
.why{margin-top:16px;padding-top:12px;border-top:1px solid var(--line);font-size:14px}
.why b{font-weight:600}
.box{margin-top:12px;border:1px solid var(--line);border-radius:12px;background:var(--inner);padding:12px 16px}
.box .label{font-size:12px;color:var(--dim);margin-bottom:8px;overflow-wrap:anywhere}
pre{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;font-size:14px}
details{margin-top:12px;font-size:14px}summary{cursor:pointer;color:var(--link);font-weight:600;font-size:13px}
details pre{margin-top:8px;color:var(--dim)}details .mail+.mail{margin-top:12px;padding-top:12px;border-top:1px solid var(--line)}
ul.plain{margin:0;padding:12px 16px 12px 32px}ul.plain li{margin:4px 0;overflow-wrap:anywhere}
@media (max-width:760px){.facts{grid-template-columns:repeat(2,1fr)}}
@media (max-width:700px){.kpis{gap:8px}.kpi{padding:12px}.kpi b{font-size:22px}}
@media (max-width:480px){.kpis{grid-template-columns:repeat(2,1fr)}h1{font-size:24px}}
"""


def when_text(m):
    return f"{m['when']:%d %b %Y, %H:%M}" if m["when"] else "no date"


def case_card(case, position):
    e = html.escape
    c = case["customer"]
    name = c["name"] if c and c["name"] else "Not in the customer list"
    urgent_class = {"Urgent": "solid", "High": "tint"}.get(case["urgency_word"], "")
    route_chip = ("<span class='chip tint'>Reply drafted for approval</span>" if case["route"] == "draft"
                  else "<span class='chip line'>Needs a person</span>")
    conf = case["confidence"]
    strength = "strong match" if conf >= GOOD_CONFIDENCE else "good match" if conf >= MIN_CONFIDENCE else "weak match"
    mails = case["emails"]
    received = when_text(mails[-1]) if len(mails) == 1 else f"{len(mails)} emails, latest {when_text(mails[-1])}"
    plan = e(c["plan"]) if c and c["plan"] else "Unknown"
    parts = [f"<article class='glass case'><div class='top'><div class='who'><span class='num'>{position}</span><div>"
             f"<h3>{e(mails[0]['subject'])}</h3><p class='small dim'>{e(name)} &middot; {e(case['from'])} &middot; {e(received)}</p></div></div>"
             f"<div class='chips'><span class='chip {urgent_class}'>{e(case['urgency_word'])} urgency</span>{route_chip}</div></div>",
             "<dl class='facts'>"
             f"<div><dt>Topic</dt><dd>{e(case['topic'])}</dd></div>"
             f"<div><dt>Urgency</dt><dd>{e(case['urgency_word'])} <small>score {case['urgency']}</small></dd></div>"
             f"<div><dt>Tone and plan</dt><dd>{e(case['tone'])} <small>{plan}</small></dd></div>"
             f"<div><dt>{'Article used' if case['route'] == 'draft' else 'Closest article'}</dt><dd>{e(case['article']['title'])} "
             f"<small>confidence {conf:.2f}, {strength}</small><div class='meter'><i style='width:{min(100, round(conf * 100))}%'></i></div></dd></div>"
             "</dl>",
             f"<p class='why'><b>Why:</b> {e(case['reason'])}</p>"]
    if case["route"] == "draft":
        parts.append(f"<div class='box'><p class='label'>Draft reply, waiting for approval &middot; {e(case['draft_file'])}</p><pre>{e(case['draft'])}</pre></div>")
    originals = "".join(f"<div class='mail'><p class='small dim'>{e(m['file'])} &middot; {e(when_text(m))} &middot; {e(m['subject'])}</p><pre>{e(m['body'])}</pre></div>" for m in mails)
    parts.append(f"<details><summary>Show the customer's email{'s' if len(mails) > 1 else ''}</summary>{originals}</details></article>")
    return "".join(parts)


def page(queue, spam, problems, totals, newest):
    e = html.escape
    kpis = (f"<section class='kpis' aria-label='Headline numbers'>"
            f"<div class='glass kpi'><b>{totals['read']}</b><span>Emails read</span><small>{totals['cases']} conversations</small></div>"
            f"<div class='glass kpi lead'><b>{totals['drafts']}</b><span>Replies drafted for approval</span><small>covering {totals['drafted_emails']} emails</small></div>"
            f"<div class='glass kpi'><b>{totals['person']}</b><span>Need a person</span><small>{totals['person_emails']} emails</small></div>"
            f"<div class='glass kpi'><b>{totals['share']}%</b><span>Share drafted</span><small>{totals['drafted_emails']} of {totals['read']} emails</small></div></section>")
    cards = "".join(case_card(c, n) for n, c in enumerate(queue, 1)) or "<p class='glass note'>There is nothing in the queue.</p>"
    extra = ""
    if spam:
        items = "".join(f"<li><b>{e(c['emails'][0]['subject'])}</b> <span class='dim'>from {e(c['from'])} &middot; {e(c['reason'])}</span></li>" for c in spam)
        extra += f"<h2>Set aside as spam ({sum(len(c['emails']) for c in spam)})</h2><div class='glass'><ul class='plain'>{items}</ul></div>"
    if problems.items:
        items = "".join(f"<li><b>{e(w)}</b> <span class='dim'>{e(y)}</span></li>" for w, y in problems.items)
        extra += f"<h2>Could not be used ({len(problems.items)})</h2><div class='glass'><ul class='plain'>{items}</ul></div>"
    upto = f"Inbox up to {newest:%d %B %Y, %H:%M}. " if newest else ""
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>Support inbox queue</title><style>{CSS}</style></head><body><main class='wrap'>"
            f"<h1>Support inbox</h1><p class='dim'>{e(upto)}Most urgent first.</p>{kpis}"
            "<p class='glass note'>Nothing has been sent. Every draft waits for a person to approve it, and each reply uses only the steps "
            "written in the help article it names.</p>"
            f"<h2>Queue ({len(queue)})</h2>{cards}{extra}</main></body></html>")


def cell(value):
    """A spreadsheet cell that can never be read as a formula."""
    s = one_line(value)
    return "'" + s if s and s[0] in "=+-@" else s


def main():
    problems = Problems()
    inbox = os.path.join(IN, "inbox")
    paths = sorted(glob.glob(os.path.join(inbox, "*.txt")))
    if not paths:
        stop("There are no emails to read: put one .txt file per email in the inbox folder.")
    articles_path = os.path.join(IN, "help-articles.md")
    if not os.path.exists(articles_path):
        stop("The help articles file (help-articles.md) is missing, so no reply can be drafted.")
    articles = read_articles(articles_path, problems)
    if not articles:
        stop("No help article with a '## Title' and numbered steps was found in help-articles.md.")
    library = Library(articles)
    customers = read_customers(os.path.join(IN, "customers.csv"), problems)

    cases = {}
    for p in paths:
        try:
            m = read_email(p)
        except ValueError as err:
            problems.add("inbox/" + os.path.basename(p), str(err))
            continue
        cases.setdefault(m["from"], {"from": m["from"], "emails": []})["emails"].append(m)
    read = sum(len(c["emails"]) for c in cases.values())
    last = common.datetime.max
    for c in cases.values():                                   # the same person writing again is one conversation
        c["emails"].sort(key=lambda m: (m["when"] or last, m["file"]))
        decide(c, customers.get(c["from"]), library)
    order = lambda c: (-c["urgency"], c["emails"][0]["when"] or last, c["emails"][0]["file"])
    queue = sorted((c for c in cases.values() if c["route"] != "spam"), key=order)
    spam = sorted((c for c in cases.values() if c["route"] == "spam"), key=order)

    folder = os.path.join(OUT, "drafts")                       # drafts from an earlier run never linger
    for old in glob.glob(os.path.join(folder, "*.eml")):
        os.remove(old)
    for n, c in enumerate(queue, 1):
        c["position"], c["draft_file"] = n, ""
        if c["route"] == "draft":
            c["draft"] = draft_text(c)
            c["draft_file"] = save_draft(c, n)
    for c in spam:
        c["position"], c["draft_file"] = "", ""

    drafted = [c for c in queue if c["route"] == "draft"]
    person = [c for c in queue if c["route"] == "person"]
    drafted_emails = sum(len(c["emails"]) for c in drafted)
    totals = {"read": read, "cases": len(cases), "drafts": len(drafted), "drafted_emails": drafted_emails, "person": len(person),
              "person_emails": sum(len(c["emails"]) for c in person), "share": round(100 * drafted_emails / read) if read else 0}
    dates = [m["when"] for c in cases.values() for m in c["emails"] if m["when"]]

    out = io.StringIO()
    sheet = csv.writer(out, lineterminator="\n")
    sheet.writerow(["queue_position", "file", "received", "from", "customer", "plan", "topic", "urgency", "urgency_score", "tone",
                    "emails_from_sender", "article", "confidence", "route", "reason", "draft_file"])
    for c in queue + spam:
        who = c["customer"] or {}
        for m in c["emails"]:
            sheet.writerow([cell(x) for x in (c["position"], m["file"], f"{m['when']:%Y-%m-%d %H:%M}" if m["when"] else "", c["from"],
                            who.get("name", ""), who.get("plan", ""), c["topic"], c["urgency_word"], c["urgency"], c["tone"], len(c["emails"]),
                            "" if c["route"] == "spam" else c["article"]["title"], "" if c["route"] == "spam" else f"{c['confidence']:.2f}",
                            {"draft": "draft for approval", "person": "needs a person", "spam": "spam"}[c["route"]], c["reason"], c["draft_file"])])
    write(os.path.join(OUT, "routing.csv"), out.getvalue())
    write(os.path.join(OUT, "queue.html"), page(queue, spam, problems, totals, max(dates) if dates else None))
    problems.save()
    spam_n = sum(len(c["emails"]) for c in spam)
    print(f"Read {read} emails: {len(drafted)} replies drafted for approval ({totals['share']}% of emails), {len(person)} need a person, "
          f"{spam_n} set aside as spam; nothing was sent.{problems.tail()}")


if __name__ == "__main__":
    main()
