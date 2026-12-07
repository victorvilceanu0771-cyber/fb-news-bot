# Bot de știri – Pagina „Victor Vîlceanu finanțe”

Publică automat știri financiare (România, piețe internaționale, forex și macro) pe Pagina de Facebook. Rulează pe GitHub Actions: verifică sursele la fiecare 5 minute, între 07:00 și 22:00. Publică cel mult 8 postări pe zi, cu o pauză de cel puțin 30 de minute între ele; știrile cu scor ≥ 85 pot sări peste pauză. Fiecare postare conține un rezumat AI scris în română și linkul către sursă.

## Fișiere
| Fișier | Rol |
|---|---|
| `news_bot.py` | scriptul: RSS → grupare pe subiect → scor de relevanță → Gemini redactează → Graph API |
| `relevance.py` | algoritmul de relevanță (port al motorului de scoring din FinAnalytix Pro) |
| `feeds.json` | lista surselor RSS; poți adăuga sau scoate surse |
| `posted.json` | istoricul postărilor, ca nimic să nu apară de două ori |
| `orar.py`, `schedule.json` | orele învățate pentru revistă, recapitularea de vineri și lecția zilnică |
| `lectii.json` | lecțiile zilnice de educație financiară (scrise manual, în ordine, de la simplu la complex) |
| `.github/workflows/news.yml` | programarea |

## 1. Tokenul Paginii (îl generezi tu, nu îl trimiți nimănui)
1. Deschide **developers.facebook.com/tools/explorer**.
2. Dreapta sus: **Meta App** → `Stiri Victor Vilceanu finante`.
3. **User or Page** → *Get User Access Token*. Bifează `pages_show_list`, `pages_manage_posts`, `pages_read_engagement` → **Generate Access Token** → alege Pagina „Victor Vîlceanu finanțe”.
4. Apasă pe ⓘ de lângă token → **Open in Access Token Tool** → **Extend Access Token**. Copiază tokenul lung (valabil 60 de zile).
5. Înapoi în Explorer, lipește tokenul lung în câmpul *Access Token* și rulează `GET me/accounts`. Copiază câmpul `access_token` din dreptul Paginii. Acesta este **Page Access Token** și, obținut astfel, nu expiră.

## 2. Cheia Gemini
**aistudio.google.com/apikey** → *Create API key*.

## 3. GitHub
1. Creează un repository **privat**, de exemplu `fb-news-bot`, și încarcă toate fișierele (inclusiv folderul `.github`).
2. **Settings → Secrets and variables → Actions → New repository secret**:
   - `FB_PAGE_TOKEN` = tokenul de la pasul 1
   - `GEMINI_API_KEY` = cheia de la pasul 2
3. **Actions** → *Stiri pe Pagina Facebook* → **Run workflow**, cu `dry_run = 1`. În log vezi postarea fără să fie publicată.
4. Dacă textul arată bine, rulează încă o dată cu `dry_run = 0`. Postarea apare pe Pagină, iar de aici rularea programată merge singură.

## Ajustări rapide
- Mai multe postări pe rulare: în `news.yml`, la `env`, adaugă `POSTS_PER_RUN: "2"`.
- Alt orar: modifici liniile `cron`. Orele sunt în UTC; România este UTC+2 iarna și UTC+3 vara.
- O sursă care nu mai merge e doar sărită și apare în log ca „[sursă ignorată]”.

## Notă
Fiecare postare se încheie cu mențiunea „Informație cu caracter general, nu reprezintă recomandare de investiții.”. Scriptul îi cere lui Gemini să nu facă recomandări și să nu inventeze cifre, dar postările nu sunt verificate de un om înainte de publicare.

## Algoritmul de relevanță (`relevance.py`)
Fiecare subiect primește un scor 0–100, cu motivele afișate în log:
- **filtre de intrare:** doar știri financiare; sunt respinse sportul, mondenul, faptele diverse și teaserele promoționale;
- **credibilitatea sursei:** oficială 30 / financiară de reputație 22 / generală 12;
- **emitenți listați** (BVB + mari companii globale): +16…20, plus +12 pentru eveniment structural (fuziune, listare, dividend, AGA) sau +8 pentru unul operațional (rezultate, contract, emisiune);
- **termeni cheie** specifici (emitenți, BNR/Fed/BCE, agenții de rating, indici) sau generici: până la +30;
- **categorie strategică** (rating, Fed/BCE, macro, BVB): până la +15;
- **recență:** până la +10; **confirmare din 3+ surse:** +8; **viteză de propagare:** până la +15;
- **penalizări:** conținut lipsă sau scurt, fiscalitate locală fără impact bursier; plafon de 65 dacă știrea nu are instrument, emitent sau autoritate financiară.

Niveluri: **CRITIC ≥ 80**, **RIDICAT ≥ 60**, MODERAT. Se publică doar subiectele cu scor ≥ `MIN_SCORE` (implicit 60). Nu se publică două postări la rând din aceeași categorie.


## Garanții de calitate (actualizat 26.11.2026)

- **Exactitate:** fiecare cifră din postare trebuie să apară în textul sursei; altfel postarea e rescrisă o dată, apoi respinsă.
- **Știri respinse:** o știre care nu trece verificările e marcată și nu mai e încercată; botul trece la următoarea.
- **Fără repostări:** un subiect publicat în ultimele 48h nu se mai publică, chiar dacă apare reformulat în altă sursă.
- **Emitent doar pomenit:** dacă o companie listată apare în titlu fără eveniment financiar, scorul rămâne sub prag.
- **Ora României reală** (cu ora de vară) pentru intervalul de publicare și postările programate.
- **Recapitularea și raportul** exclud postările șterse de pe Pagină.
- **Moderare:** ascunde spam (telefoane, WhatsApp/Telegram, „profit garantat” etc.); sumele de bani și linkurile către surse oficiale nu sunt considerate spam; verifică și răspunsurile la comentarii.
- **Istoric sigur:** salvarea posted.json reîncearcă dacă repo-ul s-a modificat între timp.


## Automatizări programate (actualizat 29.11.2026)

| Ce | Când (ora României) | Unde |
|---|---|---|
| Știri cu scor ≥ 60 | permanent, 07:00–22:00, pauză minimă 10 min | Pagina Facebook |
| Revista presei (scor 40–59, linkuri în comentariu) | 3 ore învățate din statistici (inițial 09:00, 14:00, 19:00) | Pagina Facebook |
| Cursul BNR | zilele lucrătoare, după 13:15 | Pagina Facebook |
| Calendarul săptămânii (`calendar.json`, surse oficiale) | luni, 08:00 | Pagina Facebook |
| Topul săptămânal BVB: 5 creșteri și 5 scăderi, piața reglementată, rulaj ≥ 100.000 lei (`topbvb.py`, date din sumarele zilnice BVB) | sâmbătă, 10:00–13:00 | Pagina Facebook |
| Recapitularea săptămânii | vineri, oră învățată între 17:00 și 20:00 (inițial 18:00) | Pagina Facebook |
| Lecția zilnică de educație financiară (`lectii.json`, surse oficiale; alertă când mai sunt ≤ 14) | zilnic, oră învățată (inițial 12:00) | Pagina Facebook |
| Orele de postare (`orar.py` → `schedule.json`) | recalculate duminica la 07:00 din interacțiunile ultimelor 28 de zile | raport pe e-mail doar când se schimbă ceva |
| Rezumatul zilei | 21:30 | issue GitHub (e-mail), închis automat |
| Raportul săptămânal / lunar | vineri seara / pe 1 ale lunii | issue GitHub (e-mail) |
| Alerte (token, Gemini, surse, publicare, fără postări, calendar) | la nevoie | issue GitHub cu eticheta `alerta-bot`, închis automat |

Arhiva completă a postărilor este în `posts_log.csv`. În Google Sheets:
`=IMPORTDATA("https://raw.githubusercontent.com/victorvilceanu0771-cyber/fb-news-bot/main/posts_log.csv")`

Teste manuale: Actions → Run workflow → `extras` = `revista`, `calendar`, `zilnic`, `lunar`, `bnr`, `weekly`, `report`, `lectie`, `orar`, `topbvb` sau `moderate` (cu `dry_run` = 1 nu se publică nimic).
