"""„Citatul zilei” – o postare evidențiată pe Pagină, al cărei text botul îl schimbă în fiecare dimineață.

Citatele sunt din investitori celebri, cu atribuire documentată (scrisori către acționari, cărți, interviuri,
discursuri). Am evitat citatele cu atribuire nesigură (ex. „dobânda compusă – a opta minune”, pusă pe seama lui
Einstein) și formulările care sună a sfat de investiții. Traducerile în română sunt ale noastre.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

FILE = Path(__file__).parent / "citat.json"

# (text tradus, autor, sursa)
QUOTES = [
    ("Riscul vine din a nu ști ce faci.", "Warren Buffett", "citat frecvent atribuit, din interviurile sale"),
    ("Prețul este ceea ce plătești. Valoarea este ceea ce primești.", "Warren Buffett",
     "scrisoarea către acționarii Berkshire Hathaway, 2008"),
    ("Abia când se retrage valul afli cine înota fără costum de baie.", "Warren Buffett",
     "scrisoarea către acționarii Berkshire Hathaway, 2001"),
    ("Perioada noastră preferată de deținere este pentru totdeauna.", "Warren Buffett",
     "scrisoarea către acționarii Berkshire Hathaway, 1988"),
    ("Încercăm pur și simplu să fim temători când alții sunt lacomi și lacomi doar când alții sunt temători.",
     "Warren Buffett", "scrisoarea către acționarii Berkshire Hathaway, 1986"),
    ("Cineva stă astăzi la umbră pentru că altcineva a plantat un copac cu mult timp în urmă.", "Warren Buffett",
     "citat frecvent atribuit, din interviurile sale"),
    ("Investițiile nu sunt un joc în care cel cu IQ 160 îl învinge pe cel cu IQ 130.", "Warren Buffett",
     "interviu BusinessWeek, 1999"),
    ("Pe termen scurt, piața este o mașină de vot; pe termen lung, este un cântar.", "Benjamin Graham",
     "citat de Warren Buffett în scrisoarea către acționari, 1993"),
    ("Problema principală a investitorului – și chiar cel mai mare dușman al său – este, probabil, el însuși.",
     "Benjamin Graham", "„Investitorul inteligent”"),
    ("O operațiune de investiție este una care, după o analiză temeinică, promite siguranța capitalului și un "
     "randament adecvat. Operațiunile care nu îndeplinesc aceste cerințe sunt speculative.", "Benjamin Graham",
     "„Security Analysis” (cu David Dodd)"),
    ("Investiția este cea mai inteligentă atunci când seamănă cel mai mult cu o afacere.", "Benjamin Graham",
     "„Investitorul inteligent”, capitolul 20"),
    ("Marja de siguranță depinde întotdeauna de prețul plătit.", "Benjamin Graham", "„Investitorul inteligent”"),
    ("Să știi ce deții și de ce îl deții.", "Peter Lynch", "„One Up on Wall Street”"),
    ("În spatele fiecărei acțiuni se află o companie. Află ce face.", "Peter Lynch", "„One Up on Wall Street”"),
    ("Investitorii au pierdut mult mai mulți bani pregătindu-se pentru corecții sau încercând să le anticipeze "
     "decât în corecțiile propriu-zise.", "Peter Lynch", "citat frecvent atribuit, din interviurile sale"),
    ("În meseria asta, dacă ești bun, ai dreptate de șase ori din zece.", "Peter Lynch", "„Beating the Street”"),
    ("Banii mari nu sunt în cumpărare și vânzare, ci în așteptare.", "Charlie Munger", "„Poor Charlie's Almanack”"),
    ("Inversează, inversează mereu.", "Charlie Munger", "citându-l pe matematicianul Carl Jacobi"),
    ("Petrece fiecare zi încercând să fii puțin mai înțelept decât erai când te-ai trezit.", "Charlie Munger",
     "discursul de la University of Southern California, 2007"),
    ("Prima regulă a dobânzii compuse: nu o întrerupe niciodată fără motiv.", "Charlie Munger",
     "citat frecvent atribuit, din adunările Berkshire Hathaway"),
    ("Timpul este prietenul tău; impulsul este dușmanul tău.", "John C. Bogle", "fondatorul Vanguard"),
    ("Bursa este o distragere uriașă de la afacerea investițiilor.", "John C. Bogle",
     "„The Little Book of Common Sense Investing”"),
    ("Cele mai periculoase cuvinte în investiții sunt: „de data asta e altfel”.", "Sir John Templeton",
     "fondatorul Templeton Funds"),
    ("Piețele în creștere se nasc din pesimism, cresc pe scepticism, se maturizează pe optimism și mor în euforie.",
     "Sir John Templeton", "„16 reguli pentru succes în investiții”"),
    ("Dacă vrei rezultate mai bune decât mulțimea, trebuie să faci lucrurile diferit de mulțime.",
     "Sir John Templeton", "fondatorul Templeton Funds"),
    ("Bursa e plină de oameni care știu prețul tuturor lucrurilor, dar valoarea a nimic.", "Philip Fisher",
     "„Common Stocks and Uncommon Profits”"),
    ("Investițiile în valoare sunt, în esență, căsătoria dintre spiritul contrar și un calculator.", "Seth Klarman",
     "fondatorul Baupost Group"),
    ("Nu poți prezice. Te poți pregăti.", "Howard Marks", "memo-urile Oaktree Capital"),
    ("Să fii prea devreme e greu de deosebit de a greși.", "Howard Marks", "memo-urile Oaktree Capital"),
    ("Cine trăiește după globul de cristal va ajunge să mănânce cioburi.", "Ray Dalio", "fondatorul Bridgewater"),
    ("Cea mai importantă calitate a unui investitor este temperamentul, nu intelectul.", "Warren Buffett",
     "citat frecvent atribuit, din interviurile sale"),
    ("Cumpăr pornind de la ideea că bursa s-ar putea închide a doua zi și n-ar mai redeschide timp de cinci ani.",
     "Warren Buffett", "citat frecvent atribuit, din interviurile sale"),
]


def quote_for(day: date) -> tuple[str, str, str]:
    return QUOTES[day.toordinal() % len(QUOTES)]


def post_text(day: date) -> str:
    text, author, source = quote_for(day)
    return "\n".join([f"💬 Citatul zilei – {day.strftime('%d.%m.%Y')}", "", f"„{text}”", "", f"— {author}",
                      f"({source}; traducere proprie)", "", "Un citat nou în fiecare dimineață, din investitori celebri.",
                      "#CitatulZilei #Investitii"])


def load() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save(d: dict) -> None:
    FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
