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
| `bvb_daily.json` | arhiva zilnică a tranzacțiilor BVB (ultimele ~60 de zile), completată după fiecare ședință |
| `insider.json`, `titluri.json`, `bnr_eur.json` | rapoartele conducerii, ofertele de titluri de stat, cursul EUR zilnic |
| `prag.json`, `testprag.py` | testul pragului de publicare (70 în loc de 60, 09.12–22.12.2026), cu raport automat la final și revenire la 60 |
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

### Audit 20.12.2026
- **Același eveniment, altă formulare (36h):** același emitent/subiect + aceeași cifră sau 3 cuvinte-cheie comune = știre deja publicată (ex. Electrica 355 mil. euro, AROBS 8,8 mil. euro, BCE 2,75%).
- **Prognoze de piață ale terților:** excluse și ținte/prognoze pentru indici (S&P 500, Nasdaq, Kospi), „bullish/bearish”, „fat pitch”; verificate și în textul generat.
- **„Recomandă” instituțional** (Moody's, FMI, Comisia) nu mai respinge știrea; e interzis doar lângă termeni de investiții.
- **S&P 500 ≠ S&P (rating):** nu mai e categorie „rating” și nu mai blochează știrile de rating.
- **Clipuri video:** emisiunile/interviurile video sunt excluse; celelalte clipuri au −8 la scor. Revista nu mai preia clipuri, știri penale/politice și nici același subiect de două ori.
- **Gemini supraîncărcat (503):** trece la modelele de rezervă; o eroare temporară nu mai marchează rularea ca eșuată (fără e-mailuri „Run failed”). După 3 eșecuri la rând vine alerta.
- **Format:** titlul e mereu pe rândul lui; corecturi automate pentru „Rezerva Federală”.
- **Jurnal:** posts_log.json păstrează și textul publicat, pentru audit.
- **Comunicate de imagine** (donații, sponsorizări, monede aniversare, numiri onorifice) sunt excluse.
- **Plafon pe subiect macro:** cel mult 3 știri pe zi despre Fed, BCE, BNR, Nvidia, Trump, inflație, S&P 500, OPEC, FMI (`TOPIC_DAILY_CAP`); știrile urgente (scor ≥ 85) trec oricum.
- **Dubluri fără cod bursier:** numele proprii din titlurile românești (ex. Constanța, NuScale) intră în amprenta evenimentului.
- **Teste:** `DRY_RUN=1 python -m pytest -q test_filtre.py` – cazuri reale din jurnal; rulează-le după orice modificare de filtru.


## Automatizări programate (actualizat 29.11.2026)

| Ce | Când (ora României) | Unde |
|---|---|---|
| Știri cu scor ≥ 60 | permanent, 07:00–22:00, pauză minimă 10 min | Pagina Facebook |
| Revista presei (scor 40–59, linkuri în comentariu) | 3 ore învățate din statistici (inițial 09:00, 14:00, 19:00) | Pagina Facebook |
| Cursul BNR | zilele lucrătoare, după 13:15 | Pagina Facebook |
| Calendarul săptămânii (`calendar.json`, surse oficiale) | luni, 08:00 | Pagina Facebook |
| Topul săptămânal BVB: 5 creșteri și 5 scăderi, piața reglementată, rulaj ≥ 100.000 lei (`topbvb.py`, date din sumarele zilnice BVB) | sâmbătă, 10:00–13:00 | Pagina Facebook |
| Dividendele săptămânii (BVB – Info dividende): sumă brută, randament la ultima închidere, ultima zi cu drept, data ex, înregistrare, plată | luni, 09:30–12:00 | Pagina Facebook |
| „Azi este ultima zi cu drept la dividend” | zilele de tranzacționare, 09:00–12:00, doar când e cazul | Pagina Facebook |
| Calendarul emitenților BVB (calendarul financiar BVB) | secțiune în „Calendarul săptămânii”, luni | Pagina Facebook |
| Maxime/minime pe 52 de săptămâni (valorile oficiale BVB de pe pagina fiecărei acțiuni) și rulaj neobișnuit (≥3× media pe 20 de ședințe, ≥200.000 lei, din `bvb_daily.json`, disponibil după primele 20 de ședințe arhivate) | în postarea „Închiderea BVB” | Pagina Facebook |
| Tranzacțiile conducerii (art. 19 MAR), colectate din rapoartele curente BVB în `insider.json`; detaliile din PDF doar dacă cifrele se regăsesc în document | duminică, 11:00–14:00 | Pagina Facebook |
| Titluri de stat Fidelis/Tezaur (`titluri.py`): anunțul ofertei, cu dobânzile verificate în articol, și reamintirea din ziua dinaintea închiderii | la apariție | Pagina Facebook |
| „Cifrele lunii” – imagine cu indicii BVB (1 lună, anul curent) și cursul EUR/RON BNR (`cifre.py`) | prima zi de tranzacționare a lunii, 09:30–12:00 | Pagina Facebook |
| Recapitularea săptămânii | vineri, oră învățată între 17:00 și 20:00 (inițial 18:00) | Pagina Facebook |
| Lecția zilnică de educație financiară (`lectii.json`, surse oficiale; alertă când mai sunt ≤ 14) | zilnic, oră învățată (inițial 12:00) | Pagina Facebook |
| Orele de postare (`orar.py` → `schedule.json`) | recalculate duminica la 07:00 din interacțiunile ultimelor 28 de zile | raport pe e-mail doar când se schimbă ceva |
| Rezumatul zilei | 21:30 | issue GitHub (e-mail), închis automat |
| Raportul săptămânal / lunar | vineri seara / pe 1 ale lunii | issue GitHub (e-mail) |
| Alerte (token, Gemini, surse, publicare, fără postări, calendar) | la nevoie | issue GitHub cu eticheta `alerta-bot`, închis automat |

Arhiva completă a postărilor este în `posts_log.csv`. În Google Sheets:
`=IMPORTDATA("https://raw.githubusercontent.com/victorvilceanu0771-cyber/fb-news-bot/main/posts_log.csv")`

Teste manuale: Actions → Run workflow → `extras` = `revista`, `calendar`, `zilnic`, `lunar`, `bnr`, `weekly`, `report`, `lectie`, `orar`, `topbvb`, `dividende`, `ultimazi`, `conducere`, `cifre`, `titluri` sau `moderate` (cu `dry_run` = 1 nu se publică nimic).

## Evenimentele emitenților BVB (adăugat 20.12.2026)

| Ce | Când | Fișier |
|---|---|---|
| Rezultate financiare (venituri, profit net, EBITDA vs perioada comparabilă), doar BET-Plus | la publicarea raportului (08:00–21:00) | `bvbevents.py` |
| Convocări AGA cu puncte importante (dividend, majorare de capital, răscumpărare, fuziune, delistare) + reamintire cu 2 zile de tranzacționare înainte | la publicare | `bvbevents.py` |
| Oferte publice (perioadă, preț/dobândă, valoare) + reamintire cu o zi înainte de închidere | la publicare | `bvbevents.py` |
| Randamentul dividendului (dividend / ultimul preț de închidere) | în postările de dividende | `bvbinfo.py` (exista deja) |
| Tranzacții negociate mari (piața DEALS, peste 1 mil. lei) | în postarea de închidere a bursei | `bvbdata.py`, `extras.py` |
| Agenda emitenților pentru săptămâna următoare (calendar financiar, dividende, AGA) | duminică 18:00 (secțiunea BVB a ieșit din calendarul de luni) | `bvbinfo.py` |
| „Știai că?” – o cifră reală din ultimele ședințe, rotită săptămânal | miercuri 12:00 | `stiai.py` |

- Cifrele și datele extrase cu Gemini din PDF sunt **verificate în textul documentului**; dacă una nu se regăsește, postarea nu se publică. Textul e construit de cod, nu scris liber de AI.
- Limite: cel mult 8 postări de evenimente pe zi, la cel puțin 20 de minute una de alta; rapoartele mai vechi de 72h nu se mai publică; PDF-urile scanate (fără text) sunt sărite.
- Starea se păstrează în `bvb_evenimente.json` (componența BET-Plus, reîmprospătată săptămânal, și rapoartele văzute).
- Test manual: Actions → Run workflow cu `dry_run=1` și `extras=evenimente,agenda,stiai`.

## Modificări 23.12.2026 (după testul pragului)
- **Prag 70 permanent** (testul 9–22.12: +90% interacțiuni/zi, +32% persoane atinse/zi) și **cel mult 12 știri pe zi** (`MAX_NEWS_PER_DAY`), cotă deschisă treptat între 07:00 și 22:00; știrile urgente (scor ≥ 85) trec oricum.
- **Grafice ca imagini** (`grafice.py`): închiderea BVB (cele mai mari variații ale zilei, aceleași cifre ca în text) și topul săptămânal.
- **Întrebări pentru comentarii** la lecția zilnică și la „Știai că?”.
- **Bilanțul anului** pe 31 decembrie (15:00–21:00): indicii BVB de la începutul anului și cursul EUR/RON BNR, cu grafic (`cifre.year_post`).

## Notificări Telegram cu filtru (BVB / externe / educație)

Modulul `telegram_bot.py` trimite postările de pe Pagină și abonaților botului @VilceanuFinanteBot,
după categoriile bifate de fiecare (se pot bifa mai multe):

- 🇷🇴 România / BVB — știrile din România și evenimentele emitenților BVB;
- 🌍 Externe — știrile internaționale;
- 📚 Educație și rezumate — revista presei, lecția zilei, calendarul, topurile BVB, „Știai că…”, bilanțuri (cu grafice).

Detalii:
- Abonatul scrie `/start` și bifează categorii; `/setari` schimbă alegerea, `/stop` oprește și șterge datele.
- Când bifează o categorie de știri, primește imediat ultimele 3 știri publicate din ea.
- Răspunsurile vin la următoarea rulare (cel mult ~5 minute, între 07:00 și 22:00).
- Fiecare postare publicată pe Pagină cu `publish()`/`publish_photo()` ajunge pe Telegram în categoria dată de
  argumentul `tg` (implicit „edu”; știrile folosesc regiunea, citatul fixat nu se trimite).
- Se păstrează doar ID-ul conversației și alegerile, criptate în `telegram.json` cu o cheie derivată din token.
- Activare: secretul `TELEGRAM_BOT_TOKEN` (sau `VILCEANUFINANTEBOT`) în Settings → Secrets and variables → Actions.

## Emitenții mei, reamintiri, sezonul de raportări, quiz

- **Emitenții mei (Telegram):** abonatul scrie simboluri (ex. `TLV SNP`) sau `/urmaresc TLV`; `/renunt TLV` sau butonul
  „📌 Emitenții mei” îi scoate. Primește toate postările Paginii despre acei emitenți (detectate din hashtag-uri și din
  rândurile „• SIMBOL (Companie)”), plus rapoartele curente de la BVB care nu devin postare pe Pagină.
- **Reamintiri personale:** zilnic, 08:00–11:00, în zilele de tranzacționare: ultima zi cu drept la dividend (azi / următoarea
  zi), AGA în următoarele 4 zile și rezultatele anunțate în calendarul financiar BVB, doar pentru emitenții urmăriți.
- **Sezonul de raportări:** 19:30–22:00, dacă azi s-au publicat pe Pagină rezultatele a cel puțin 2 emitenți, un tabel cu
  variațiile veniturilor și ale profitului net (din cifrele verificate în PDF; la pierderi nu se calculează procent) și un grafic.
- **Quiz-ul săptămânii: doar pe Telegram** (pe Facebook răspunsurile nu pot fi anonime). Sâmbătă 12:00–15:00, abonații
  la „Educație și rezumate” primesc un sondaj-quiz cu 3 variante: după bifare văd imediat varianta corectă și explicația,
  iar răspunsurile sunt anonime. Merge și răspunsul prin literă (A/B/C) trimisă botului. Banca de întrebări: `quiz.json`.
