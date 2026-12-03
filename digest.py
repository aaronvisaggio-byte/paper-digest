#!/usr/bin/env python3
"""
Daily digest: i 5 articoli del giorno su Computer Security + Intelligenza Artificiale
pubblicati da IEEE, ACM e Springer, con URL e scheda in italiano:
  - Perché è importante
  - Riassunto
  - Risultati raggiunti

Fonti
  - Crossref REST API (gratuita, senza chiave): metadati di IEEE, ACM e Springer
    filtrati per editore (member id Crossref).
  - Semantic Scholar API (gratuita): abstract/TL;DR quando Crossref non li ha.
  - Anthropic API (opzionale, ANTHROPIC_API_KEY): genera la scheda in italiano.
    Senza chiave lo script produce comunque il report con l'abstract originale.

Uso
  python digest.py                 # report di oggi in ./output
  python digest.py --days 3 -n 5   # finestra di 3 giorni, 5 articoli
  python digest.py --email         # invia anche per email (variabili SMTP_*)
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import smtplib
import sys
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import requests

# ---------------------------------------------------------------- configurazione

# Member id Crossref degli editori
PUBLISHERS = {
    "263": "IEEE",
    "320": "ACM",
    "297": "Springer",
}

# Query di ricerca (Crossref ordina per pertinenza rispetto a questi termini)
QUERIES = [
    "security machine learning",
    "cybersecurity artificial intelligence",
    "adversarial attack deep learning",
    "intrusion detection neural network",
    "large language model security",
    "privacy federated learning",
]

# Un articolo è tenuto solo se contiene almeno un termine di ciascun gruppo
SECURITY_TERMS = [
    "security", "secure", "cyber", "attack", "adversarial", "intrusion", "malware",
    "privacy", "threat", "vulnerab", "anomaly detection", "phishing", "ransomware",
    "botnet", "jailbreak", "prompt injection", "backdoor", "poisoning", "forensic",
    "authentication", "encryption", "cryptograph", "zero trust", "exploit", "fraud",
    "spoofing", "ddos", "firewall", "penetration", "side-channel", "watermark",
]
AI_TERMS = [
    "artificial intelligence", "machine learning", "deep learning", "neural network",
    "large language model", "llm", "transformer", "reinforcement learning",
    "federated learning", "generative", "gpt", "classifier", "graph neural",
    "convolutional", "lstm", "autoencoder", "diffusion model", "foundation model",
    " ai ", "ai-", "-ai ", "agent", "explainab", "gan ", "random forest",
]

USER_AGENT = "PaperDigest/1.0 (mailto:{email})"
CROSSREF_URL = "https://api.crossref.org/works"
S2_URL = "https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}"

BASE_DIR = Path(__file__).resolve().parent
SEEN_FILE = BASE_DIR / "seen_dois.json"
OUTPUT_DIR = BASE_DIR / "output"

MODEL = os.environ.get("DIGEST_MODEL", "claude-sonnet-5-5")


# ---------------------------------------------------------------- utilità

def log(msg: str) -> None:
    print(f"[{dt.datetime.now():%H:%M:%S}] {msg}", file=sys.stderr)


def http_get(url: str, params: dict | None = None, retries: int = 3) -> dict | None:
    contact = os.environ.get("CONTACT_EMAIL") or "anonymous@example.org"
    headers = {"User-Agent": USER_AGENT.format(email=contact)}
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=30)
            if r.status_code == 200:
                return r.json()
            if r.status_code == 404:
                return None
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt * 2)
                continue
            log(f"HTTP {r.status_code} su {url}")
            return None
        except requests.RequestException as e:
            log(f"Errore di rete ({e}); nuovo tentativo")
            time.sleep(2 ** attempt * 2)
    return None


def clean_abstract(raw: str | None) -> str:
    """Crossref restituisce l'abstract in JATS XML: tolgo i tag."""
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    text = re.sub(r"^\s*(abstract|summary)\s*[:.]?\s*", "", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def contains_any(text: str, terms: list[str]) -> int:
    t = f" {text.lower()} "
    return sum(1 for term in terms if term in t)


def load_seen() -> set[str]:
    if SEEN_FILE.exists():
        try:
            return set(json.loads(SEEN_FILE.read_text()))
        except json.JSONDecodeError:
            return set()
    return set()


def save_seen(seen: set[str]) -> None:
    SEEN_FILE.write_text(json.dumps(sorted(seen), indent=0))


# ---------------------------------------------------------------- raccolta

def fetch_crossref(days: int, rows: int = 60) -> list[dict]:
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    until = dt.date.today().isoformat()
    filters = [f"member:{m}" for m in PUBLISHERS] + [
        f"from-index-date:{since}",          # indicizzati di recente in Crossref
        f"until-pub-date:{until}",           # niente articoli "futuri" (fascicoli 2027)
        f"from-pub-date:{(dt.date.today() - dt.timedelta(days=120)).isoformat()}",
        "type:journal-article",
        "type:proceedings-article",
    ]
    found: dict[str, dict] = {}
    for q in QUERIES:
        data = http_get(CROSSREF_URL, {
            "query.bibliographic": q,
            "filter": ",".join(filters),
            "rows": rows,
            "sort": "relevance",
            "select": "DOI,title,abstract,container-title,member,published,"
                      "author,URL,type,score,publisher",
        })
        if not data:
            continue
        for item in data.get("message", {}).get("items", []):
            doi = item.get("DOI", "").lower()
            if not doi:
                continue
            prev = found.get(doi)
            if prev is None or item.get("score", 0) > prev.get("score", 0):
                found[doi] = item
        time.sleep(1)  # cortesia verso il "polite pool" di Crossref
    log(f"Crossref: {len(found)} candidati unici")
    return list(found.values())


def enrich_with_s2(doi: str) -> tuple[str, str]:
    """Abstract e TL;DR da Semantic Scholar, se disponibili."""
    headers_key = os.environ.get("S2_API_KEY")
    url = S2_URL.format(doi=doi)
    params = {"fields": "abstract,tldr,citationCount"}
    if headers_key:
        try:
            r = requests.get(url, params=params, headers={"x-api-key": headers_key},
                             timeout=30)
            data = r.json() if r.status_code == 200 else None
        except requests.RequestException:
            data = None
    else:
        data = http_get(url, params)
        time.sleep(1.1)  # senza chiave: ~1 richiesta al secondo
    if not data:
        return "", ""
    tldr = (data.get("tldr") or {}).get("text", "") if data.get("tldr") else ""
    return data.get("abstract") or "", tldr or ""


def normalise(item: dict) -> dict:
    authors = item.get("author", []) or []
    names = [" ".join(filter(None, [a.get("given"), a.get("family")])) for a in authors]
    if len(names) > 4:
        names = names[:3] + ["et al."]
    date_parts = (item.get("published") or {}).get("date-parts", [[None]])[0]
    pub_date = "-".join(f"{p:02d}" if i else str(p)
                        for i, p in enumerate(date_parts) if p)
    doi = item["DOI"].lower()
    return {
        "doi": doi,
        "url": f"https://doi.org/{doi}",
        "title": " ".join((item.get("title") or ["(senza titolo)"])[0].split()),
        "venue": (item.get("container-title") or [""])[0],
        "publisher": PUBLISHERS.get(str(item.get("member")), item.get("publisher", "")),
        "authors": ", ".join(names),
        "date": pub_date,
        "type": "Rivista" if item.get("type") == "journal-article" else "Conferenza",
        "abstract": clean_abstract(item.get("abstract")),
        "tldr": "",
        "crossref_score": item.get("score", 0),
    }


def select_top(items: list[dict], n: int, seen: set[str], per_publisher: int) -> list[dict]:
    scored = []
    for raw in items:
        p = normalise(raw)
        if p["doi"] in seen:
            continue
        text = f"{p['title']} {p['abstract']}"
        sec, ai = contains_any(text, SECURITY_TERMS), contains_any(text, AI_TERMS)
        if not (sec and ai):
            continue
        # Pertinenza: punteggio Crossref + copertura dei due temi + bonus abstract
        p["score"] = (p["crossref_score"] + 3 * min(sec, 4) + 3 * min(ai, 4)
                      + (5 if p["abstract"] else 0)
                      + (2 if p["type"] == "Rivista" else 0))
        scored.append(p)
    scored.sort(key=lambda x: x["score"], reverse=True)

    chosen, count = [], {}
    for p in scored:                      # prima passata: equilibrio tra editori
        if count.get(p["publisher"], 0) < per_publisher:
            chosen.append(p)
            count[p["publisher"]] = count.get(p["publisher"], 0) + 1
        if len(chosen) == n:
            break
    for p in scored:                      # se mancano articoli, riempio senza vincolo
        if len(chosen) == n:
            break
        if p not in chosen:
            chosen.append(p)
    log(f"Selezionati {len(chosen)} articoli su {len(scored)} pertinenti")
    return chosen


# ---------------------------------------------------------------- sintesi

PROMPT = """Sei un esperto di cybersecurity e intelligenza artificiale. Ti do i metadati \
e l'abstract di un articolo scientifico. Scrivi in italiano una scheda per un lettore \
esperto, basandoti SOLO sul testo fornito: non inventare numeri, dataset o risultati.

Rispondi esclusivamente con un oggetto JSON con queste chiavi:
- "perche_importante": 2-3 frasi sul problema affrontato e sul suo impatto pratico \
o scientifico;
- "riassunto": 3-4 frasi su approccio e metodo;
- "risultati": 2-3 frasi sui risultati riportati, con le cifre presenti nell'abstract; \
se l'abstract non riporta risultati concreti, scrivi "L'abstract non riporta risultati \
quantitativi." e descrivi il contributo dichiarato;
- "parole_chiave": lista di 3-5 parole chiave in inglese.

Titolo: {title}
Sede: {venue} ({publisher}, {type})
Abstract: {abstract}
TL;DR (Semantic Scholar): {tldr}
"""


def summarise(paper: dict) -> dict:
    fallback = {
        "perche_importante": "",
        "riassunto": paper["abstract"] or paper["tldr"] or "Abstract non disponibile.",
        "risultati": "",
        "parole_chiave": [],
    }
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return fallback
    if not (paper["abstract"] or paper["tldr"]):
        fallback["riassunto"] = "Abstract non disponibile: apri il link per i dettagli."
        return fallback
    try:
        import anthropic
        client = anthropic.Anthropic()
        msg = client.messages.create(
            model=MODEL,
            max_tokens=900,
            messages=[{"role": "user", "content": PROMPT.format(**paper)}],
        )
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        match = re.search(r"\{.*\}", text, re.S)
        return json.loads(match.group(0)) if match else fallback
    except Exception as e:  # noqa: BLE001 - il report deve uscire comunque
        log(f"Sintesi non riuscita per {paper['doi']}: {e}")
        return fallback


# ---------------------------------------------------------------- output

def render_markdown(papers: list[dict], day: str) -> str:
    out = [f"# Security × AI — digest del {day}\n"]
    for i, p in enumerate(papers, 1):
        s = p["summary"]
        out.append(f"## {i}. {p['title']}\n")
        out.append(f"*{p['authors']}* — **{p['venue']}** ({p['publisher']}, "
                   f"{p['type']}, {p['date']})  ")
        out.append(f"URL: {p['url']}\n")
        if s.get("perche_importante"):
            out.append(f"**Perché è importante.** {s['perche_importante']}\n")
        out.append(f"**Riassunto.** {s.get('riassunto', '')}\n")
        if s.get("risultati"):
            out.append(f"**Risultati.** {s['risultati']}\n")
        if s.get("parole_chiave"):
            out.append(f"*Parole chiave:* {', '.join(s['parole_chiave'])}\n")
    return "\n".join(out)


def render_html(papers: list[dict], day: str) -> str:
    e = html.escape
    cards = []
    for i, p in enumerate(papers, 1):
        s = p["summary"]
        rows = []
        if s.get("perche_importante"):
            rows.append(f"<h4>Perché è importante</h4><p>{e(s['perche_importante'])}</p>")
        rows.append(f"<h4>Riassunto</h4><p>{e(s.get('riassunto', ''))}</p>")
        if s.get("risultati"):
            rows.append(f"<h4>Risultati</h4><p>{e(s['risultati'])}</p>")
        tags = "".join(f"<span class='tag'>{e(k)}</span>"
                       for k in s.get("parole_chiave", []))
        cards.append(f"""
<article>
  <div class="meta"><span class="pub {e(p['publisher'].lower())}">{e(p['publisher'])}</span>
    {e(p['type'])} · {e(p['date'])}</div>
  <h3>{i}. <a href="{e(p['url'])}">{e(p['title'])}</a></h3>
  <p class="venue">{e(p['authors'])}<br><em>{e(p['venue'])}</em></p>
  {''.join(rows)}
  <div>{tags}</div>
  <p class="url"><a href="{e(p['url'])}">{e(p['url'])}</a></p>
</article>""")
    return f"""<!DOCTYPE html>
<html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Security × AI — {day}</title>
<style>
 body{{font-family:Georgia,'Times New Roman',serif;max-width:820px;margin:2rem auto;
   padding:0 1rem;color:#1d1d1f;background:#fafaf7;line-height:1.55}}
 header h1{{font-size:1.7rem;margin:0}} header p{{color:#666;margin:.2rem 0 2rem}}
 article{{background:#fff;border:1px solid #e4e2dc;border-radius:8px;padding:1.2rem 1.5rem;
   margin-bottom:1.4rem}}
 h3{{margin:.3rem 0 .4rem;font-size:1.15rem}} h3 a{{color:#1d1d1f;text-decoration:none}}
 h3 a:hover{{text-decoration:underline}}
 h4{{font-family:system-ui,sans-serif;font-size:.78rem;text-transform:uppercase;
   letter-spacing:.06em;color:#555;margin:1rem 0 .2rem}}
 h4+p{{margin-top:0}}
 .meta,.venue,.url{{font-family:system-ui,sans-serif;font-size:.82rem;color:#666}}
 .pub{{font-weight:600;padding:.1rem .45rem;border-radius:4px;color:#fff;margin-right:.3rem}}
 .ieee{{background:#00629b}} .acm{{background:#c8102e}} .springer{{background:#d2691e}}
 .tag{{display:inline-block;font-family:system-ui,sans-serif;font-size:.72rem;
   background:#f0eee8;border-radius:3px;padding:.1rem .4rem;margin:.1rem .2rem 0 0}}
 .url a{{color:#00629b;word-break:break-all}}
</style></head><body>
<header><h1>Security × AI — digest del {day}</h1>
<p>{len(papers)} articoli da IEEE, ACM e Springer</p></header>
{''.join(cards) if cards else '<p>Nessun nuovo articolo pertinente oggi.</p>'}
</body></html>"""


def send_email(html_body: str, md_body: str, day: str) -> None:
    # GitHub Actions passa i segreti mancanti come stringhe vuote: "or" gestisce entrambi i casi
    host = os.environ.get("SMTP_HOST") or ""
    port = int(os.environ.get("SMTP_PORT") or 587)
    user = os.environ.get("SMTP_USER") or ""
    password = os.environ.get("SMTP_PASSWORD") or ""
    to = [a.strip() for a in (os.environ.get("DIGEST_TO") or "").split(",") if a.strip()]
    missing = [name for name, val in [("SMTP_HOST", host), ("SMTP_USER", user),
                                      ("SMTP_PASSWORD", password), ("DIGEST_TO", to)]
               if not val]
    if missing:
        log(f"Email non inviata: segreti vuoti o mancanti -> {', '.join(missing)}")
        return
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Security × AI — digest del {day}"
    msg["From"] = os.environ.get("DIGEST_FROM") or user
    msg["To"] = ", ".join(to)
    msg.attach(MIMEText(md_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    with smtplib.SMTP(host, port, timeout=60) as s:
        s.starttls()
        s.login(user, password)
        s.sendmail(msg["From"], to, msg.as_string())
    log(f"Email inviata a {', '.join(to)}")


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-n", "--num", type=int, default=5, help="articoli da estrarre")
    ap.add_argument("--days", type=int, default=2,
                    help="finestra (giorni) di indicizzazione Crossref")
    ap.add_argument("--per-publisher", type=int, default=2,
                    help="massimo articoli per editore (equilibrio)")
    ap.add_argument("--email", action="store_true", help="invia il digest via email")
    ap.add_argument("--no-history", action="store_true",
                    help="non escludere gli articoli già inviati nei giorni precedenti")
    args = ap.parse_args()

    day = dt.date.today().isoformat()
    seen = set() if args.no_history else load_seen()

    candidates = fetch_crossref(args.days)
    papers = select_top(candidates, args.num, seen, args.per_publisher)

    for p in papers:
        if not p["abstract"] or len(p["abstract"]) < 200:
            abstract, tldr = enrich_with_s2(p["doi"])
            p["abstract"] = p["abstract"] or abstract
            p["tldr"] = tldr
        log(f"Sintesi: {p['title'][:70]}…")
        p["summary"] = summarise(p)

    OUTPUT_DIR.mkdir(exist_ok=True)
    md, page = render_markdown(papers, day), render_html(papers, day)
    (OUTPUT_DIR / f"digest-{day}.md").write_text(md, encoding="utf-8")
    (OUTPUT_DIR / f"digest-{day}.html").write_text(page, encoding="utf-8")
    (OUTPUT_DIR / f"digest-{day}.json").write_text(
        json.dumps(papers, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"Report salvato in {OUTPUT_DIR}/digest-{day}.html")

    if args.email and papers:
        send_email(page, md, day)

    if not args.no_history:
        save_seen(seen | {p["doi"] for p in papers})

    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
