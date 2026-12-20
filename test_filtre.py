"""Teste de regresie pentru filtrele botului (cazuri reale din jurnalul postărilor).

Rulare locală:  DRY_RUN=1 python -m pytest -q test_filtre.py   (sau: DRY_RUN=1 python test_filtre.py)
Nu folosesc rețeaua, Facebook sau Gemini.
"""
import os
import sys

os.environ.setdefault("DRY_RUN", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import news_bot as nb  # noqa: E402
import relevance as r  # noqa: E402
import revista  # noqa: E402


def test_recomandari_in_titluri_excluse():
    for t in ["Citi Cuts Korea's Kospi Target by 25% on Earnings Uncertainty",
              "Bank of America sets S&P 500 year-end target of 7,800",
              "The S&P 500 will rise 21% next year, according to these strategists",
              "Morgan Stanley strategist says peak hawkishness is serving up a second ‘fat pitch’ for stocks",
              "Bill Ackman is steering clear of Nvidia’s stock",
              "Despite the stock-market selloff, fund managers are still bullish",
              "JPMorgan raises Nvidia price target"]:
        assert r.is_recommendation(t.lower()), t


def test_stiri_legitime_trec():
    for t in ["Fed Expected to Raise Rates, Signal 2027 Hikes", "IMF cuts Romania growth forecast for 2027",
              "Fitch upgrades Romania outlook", "Sphera menține ținta de EBITDA de 130-145 mil. lei",
              "UniCredit Upgraded by S&P as Commerzbank to Lower Italy Exposure", "Hidroelectrica raises dividend"]:
        assert not r.is_recommendation(t.lower()), t


def test_text_generat():
    assert nb.violates_no_advice("Agenția Moody's recomandă continuarea consolidării fiscale.") == []
    assert nb.violates_no_advice("Analistul recomandă păstrarea acțiunilor Hidroelectrica.")
    assert nb.violates_no_advice("Bank of America a stabilit o țintă de 7.800 pentru indicele S&P 500.")
    assert nb.violates_no_advice("Oppenheimer prognozează că indicele va atinge 8.550 de puncte.")
    assert nb.violates_no_advice("Indicele BET a închis la 34.437 de puncte, în creștere cu 0,6%.") == []
    assert nb.violates_no_advice("BNR estimează că inflația va coborî la 4,5% în 2027.") == []
    assert nb.model_artifacts("de la 7500anterior... wait, de la 10000 anterior")
    assert nb.model_artifacts("Profit de 3,2mld lei, BET la 34.453 puncte. #BVB") == []


def test_categorie_sp500_nu_e_rating():
    assert r.determine_category(r._norm("19 stocks up 5% as the S&P 500 sank")) != "rating"
    assert r.determine_category(r._norm("UniCredit Upgraded by S&P")) == "rating"
    assert "rating" not in nb.entities({"title": "S&P 500 sank this week"})


def test_acelasi_eveniment():
    same = [("Bursă. Acţionarii Electrica au aprobat contractarea unor împrumuturi de până la 355 mil. euro",
             "Electrica primeşte undă verde pentru atragerea de finanţări de până la 355 milioane euro"),
            ("Clujenii de la AROBS cumpără cu 8,8 milioane de euro o companie germană",
             "Bursă. Compania clujeană Arobs plăteşte 8,8 mil. euro cash pentru o firmă germană")]
    for a, b in same:
        assert nb.same_event(nb.event_sig(a), nb.event_sig(b)), (a, b)
    diff = [("Electrica a semnat o finanțare de până la 500 de milioane de euro",
             "Electrica primeşte undă verde pentru finanţări de până la 355 milioane euro"),
            ("Toţi indicii de la Bursa de Valori, pe plus la finele şedinţei de joi; Romgaz în urcare",
             "Bursa câştigă peste 1% vineri; Romgaz în urcare la finele şedinţei")]
    for a, b in diff:
        assert not nb.same_event(nb.event_sig(a), nb.event_sig(b)), (a, b)


def test_tidy_post():
    t = nb.tidy_post("🏦 Casa Albă: Kevin Hassett consideră că e un moment nepotrivit pentru majorarea ratelor dobânzilor. "
                     "Oficialul spune că probabilitatea ca Rezervei Federale să majoreze scade.")
    first, blank = t.split("\n")[:2]
    assert len(first) < 140 and blank == "" and "Rezerva Federală" in t


def test_video_si_revista():
    assert r.is_video("https://www.bloomberg.com/news/videos/2026-12-09/x")
    assert r.VIDEO_TALK.search("Van Saun: Economy is on a Good Trajectory")
    assert not revista.eligible({"title": "Luigi Mangione Sentenced to 35 Years in Prison", "link": "https://x/a",
                                 "category": "general", "score": 80})
    reps = [{"title": "Un cercetător important din divizia Google pentru inteligență artificială demisionează",
             "link": "https://a", "category": "tech", "score": 65},
            {"title": "The Guardian: Un cercetător şi-a dat demisia din divizia Google de inteligență artificială",
             "link": "https://b", "category": "tech", "score": 64}]
    assert len(revista.select(reps, 70)) == 1


def test_pr_fara_impact_exclus():
    for t in ["Banca Transilvania donează câte 10 euro pentru copiii talentați",
              "BNR lansează luni un set de monede cu tema 160 de ani de la urcarea pe tronul României a lui Carol I",
              "Lăcrămioara Isărescu, fiica guvernatorului BNR, va consilia startup-ul românesc FlowX.AI"]:
        assert r.PR_NOISE.search(t), t
    for t in ["Dobânzi neimpozabile de până la 7,75% și două tranșe speciale dedicate donatorilor de sânge",
              "BRD SocGen are acordul acţionarilor pentru un program de emisiuni de obligaţiuni",
              "Costin Iordache primește mandat de doi ani în funcția de director financiar la Electrica"]:
        assert not r.PR_NOISE.search(t), t


def test_nume_proprii_fara_cod_bursier():
    a = "Municipiul Constanta listeaza astazi la BVB prima sa emisiune de obligatiuni"
    b = "Constanța vine pe piața de capital cu cea mai mare emisiune municipală listată la BVB: 110 mil."
    assert nb.same_event(nb.event_sig(a), nb.event_sig(b))
    c = "Ministerul Finanţelor a împrumutat 500 de milioane de lei de la bănci printr-o emisiune de obligaţiuni"
    d = "Ministerul Finanţelor a publicat regulile pentru programul TechUp România, cu un buget de peste 5 mld. lei"
    assert not nb.same_event(nb.event_sig(c), nb.event_sig(d))


def test_plafon_subiecte_macro(monkeypatch=None):
    import time
    now = time.time()
    log = [{"kind": "news", "ts": now - 60 * i, "title": t} for i, t in enumerate(
        ["Fed Expected to Raise Rates", "Fed’s Goolsbee Says Inflation Stalled", "Pimco Says Fed Fight Working"])]
    old = nb.extras.load_log
    nb.extras.load_log = lambda: log
    try:
        assert "Fed" in nb.topics_at_cap()
        log.pop()
        assert "Fed" not in nb.topics_at_cap()
    finally:
        nb.extras.load_log = old


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK", name)
