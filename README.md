# Digest giornaliero Security × AI (IEEE · ACM · Springer)

Ogni giorno lo script:

1. interroga **Crossref** filtrando per editore (IEEE = member 263, ACM = 320, Springer = 297) gli articoli di rivista e di conferenza indicizzati negli ultimi 2 giorni;
2. tiene solo quelli che contengono **sia** termini di sicurezza **sia** termini di IA (titolo + abstract);
3. li ordina per pertinenza e sceglie i **5 migliori**, al massimo 2 per editore;
4. recupera da **Semantic Scholar** l'abstract quando Crossref non ce l'ha;
5. con **Claude** (API Anthropic) scrive la scheda in italiano: *Perché è importante · Riassunto · Risultati*;
6. salva `output/digest-AAAA-MM-GG.{html,md,json}` e, se richiesto, lo invia per email;
7. ricorda i DOI già inviati (`seen_dois.json`) per non riproporli.

## Installazione

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY="sk-ant-..."        # senza chiave: report con l'abstract originale
export CONTACT_EMAIL="nome@universita.it"    # consigliato da Crossref (polite pool)
python digest.py
```

Opzioni: `-n 5` (numero di articoli), `--days 2` (finestra), `--per-publisher 2`, `--email`, `--no-history`.
Modello: variabile `DIGEST_MODEL` (predefinito `claude-sonnet-5-5`).

## Email

```bash
export SMTP_HOST=smtp.gmail.com SMTP_PORT=587
export SMTP_USER=tuo@gmail.com SMTP_PASSWORD="password-per-app"
export DIGEST_TO="tuo@universita.it"
python digest.py --email
```

## Esecuzione automatica ogni giorno

**cron (Linux/macOS)** – `crontab -e`:

```
15 7 * * * cd /percorso/paper-digest && /usr/bin/python3 digest.py --email >> digest.log 2>&1
```

(le variabili d'ambiente vanno messe in testa al crontab o in un file `.env` caricato dal comando).

**GitHub Actions** – carica la cartella in un repository privato, aggiungi i segreti
(`ANTHROPIC_API_KEY`, `CONTACT_EMAIL`, `SMTP_*`, `DIGEST_TO`) in *Settings → Secrets → Actions*:
il workflow in `.github/workflows/daily-digest.yml` gira ogni mattina e salva lo storico nel repository.

## Personalizzazione

- `QUERIES`: le ricerche inviate a Crossref (aggiungi p.es. `"satellite security machine learning"`).
- `SECURITY_TERMS` / `AI_TERMS`: i filtri tematici.
- `PUBLISHERS`: aggiungi altri editori per member id Crossref (es. Elsevier = 78).

## Limiti da sapere

- La scheda è costruita **solo dall'abstract**: i risultati riportati sono quelli dichiarati lì; il prompt vieta di inventare cifre.
- Alcuni articoli Springer non depositano l'abstract in Crossref: in quel caso interviene Semantic Scholar, e se manca anche lì la scheda lo segnala.
- "Più importante" = più pertinente al tema e completo di abstract: per articoli appena usciti non esistono ancora citazioni su cui basarsi.
