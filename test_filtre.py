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
              "Lăcrămioara Isărescu, fiica guvernatorului BNR, va consilia startup-ul românesc FlowX.AI",
              "INFORMARE CU PRIVIRE LA PRELUCRAREA DATELOR CU CARACTER PERSONAL ÎN CADRUL ACȚIUNILOR DE VERIFICARE",
              "BNR organizează concurs pentru ocuparea unor posturi vacante"]:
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


# ---------------------------------------------------------------- evenimentele emitenților BVB

import bvbevents  # noqa: E402
import stiai  # noqa: E402
from datetime import date as _date  # noqa: E402

_PDF_REZ = ("Raport trimestrial T3 2026. Rezultate consolidate (mii lei). Cifra de afaceri 1.234.567 față de 1.100.000 "
            "în T3 2025. Profitul net 98.765 față de 120.000. EBITDA 210.000 față de 205.500. " * 5)


def _fake_pdf(text):
    return lambda url: (b"", text)


def test_clasificare_rapoarte():
    assert bvbevents.classify("Raportul trimestrial T3 2026", "Altele") == "rezultate"
    assert bvbevents.classify("Rezultate financiare preliminare 2026", "Altele") == "rezultate"
    assert bvbevents.classify("Calendar financiar 2027", "Calendar Financiar") is None
    assert bvbevents.classify("Convocare AGAO 22.01.2027", "Adunarea Generala a Actionarilor") == "aga"
    assert bvbevents.classify("Hotarari AGAO", "Adunarea Generala a Actionarilor") is None
    assert bvbevents.classify("Decizie ASF - aprobare document oferta publica de vanzare", "Oferte Publice") == "oferta"
    assert bvbevents.classify("Reluare tranzactionare - ora 15:00", "Oferte Publice") is None
    assert bvbevents.classify("Notificare - rezultate oferta publica de cumparare", "Oferte Publice") is None
    assert bvbevents.classify("Plata cupon 4", "Altele") is None


def test_rezultate_verificate_in_pdf():
    ev = {"symbol": "H2O", "company": "S.P.E.E.H. HIDROELECTRICA S.A.", "pdf": "https://m.bvb.ro/x.pdf"}
    old = bvbevents._download_pdf
    bvbevents._download_pdf = _fake_pdf(_PDF_REZ)
    try:
        ok = {"perioada": "T3 2026", "nivel": "consolidat", "unitate": "mii lei", "eticheta_venituri": "Cifra de afaceri",
              "venituri": "1.234.567", "venituri_anterior": "1.100.000", "profit_net": "98.765",
              "profit_net_anterior": "120.000", "ebitda": "", "ebitda_anterior": ""}
        t = bvbevents.results_post(ev, lambda p: ok)
        assert t and "1.234.567 mii lei" in t and "+12,2%" in t and "-17,7%" in t and not nb.violates_no_advice(t)
        bad = dict(ok, profit_net="99.999")  # cifră care nu apare în PDF
        assert bvbevents.results_post(ev, lambda p: bad) is None
    finally:
        bvbevents._download_pdf = old


def test_aga_verificata_in_pdf():
    text = ("Convocator AGOA. Consiliul convoacă AGOA pentru data de 22.01.2027, data de referință 12.01.2027. "
            "Punctul 2: aprobarea distribuirii unui dividend brut de 0,4500 lei pe acțiune, data de înregistrare "
            "05.02.2027, ex-date 04.02.2027, data plății 26.02.2027. Punctul 3: aprobarea auditorului. " * 3)
    ev = {"symbol": "SNP", "company": "OMV PETROM S.A.", "pdf": "https://m.bvb.ro/y.pdf", "url": ""}
    old = bvbevents._download_pdf
    bvbevents._download_pdf = _fake_pdf(text)
    try:
        res = {"tip": "AGOA", "data_aga": "22.01.2027", "data_referinta": "12.01.2027",
               "puncte": [{"tip": "dividend", "descriere": "distribuirea unui dividend brut", "valoare": "0,4500",
                           "data_inregistrare": "05.02.2027", "data_ex": "04.02.2027", "data_plata": "26.02.2027"},
                          {"tip": "altul", "descriere": "auditor"}]}
        det = bvbevents.aga_details(ev, lambda p: res)
        post = bvbevents.aga_post(ev, det)
        assert "0,4500 lei/acțiune" in post and "ultima zi cu drept 03.02.2027" in post and "auditor" not in post
        assert bvbevents.aga_details(ev, lambda p: dict(res, data_aga="23.01.2027")) is None  # dată inexistentă
        assert bvbevents.aga_details(ev, lambda p: dict(res, puncte=[{"tip": "altul"}])) == {"skip": True}
    finally:
        bvbevents._download_pdf = old


def test_stiai_ca():
    days = {f"2026-12-{x:02d}": [["TLV", 30 + i, 30, 1.0 if i % 2 else -0.5, 5_000_000, 0, 0],
                                  ["SNG", 8, 8, 0.4, 2_000_000, 0, 0]]
            for i, x in enumerate([1, 2, 3, 4, 7, 8, 9, 10, 11, 14, 15, 16])}
    t = stiai.build({"days": days, "names": {"TLV": "BANCA TRANSILVANIA"}}, _date(2026, 12, 23))
    assert t and t.startswith("💡 Știai că") and not nb.violates_no_advice(t)


def test_tranzactii_deals():
    import bvbdata
    rows = [{"Symbol": "EAI", "Name": "Electro-Alfa International S.A.", "Market": "DEALS", "Value": "6177600.0000",
             "Close": "15.8400", "Volume": "390000"},
            {"Symbol": "XYZ", "Name": "Mic SA", "Market": "DEALS", "Value": "50000", "Close": "1", "Volume": "1"},
            {"Symbol": "TLV", "Name": "Banca Transilvania", "Market": "REGS", "Value": "9000000", "Close": "36",
             "Volume": "1"}]
    assert bvbdata._deals(rows, {}) == [["EAI", 6177600.0, 15.84, 390000]]


def test_agenda_emitenti():
    import bvbinfo
    from datetime import date
    old = bvbinfo.financial_calendar, bvbinfo.dividends
    bvbinfo.financial_calendar = lambda: [{"date": date(2027, 2, 24), "symbol": "TLV", "company": "BANCA TRANSILVANIA S.A.",
                                           "event": "Rezultate preliminare 2026"}]
    bvbinfo.dividends = lambda: [{"symbol": "SNP", "company": "OMV PETROM S.A.", "dividend_txt": "0,05", "dividend": 0.05,
                                  "ex": date(2027, 2, 25), "pay": date(2027, 3, 10), "record": date(2027, 2, 26)}]
    try:
        t = bvbinfo.week_agenda_post(date(2027, 2, 22), [{"date": date(2027, 2, 26), "symbol": "SNG",
                                                         "company": "ROMGAZ", "event": "AGOA: Dividend"}])
        assert "Rezultate preliminare 2026" in t and "ultima zi cu drept" in t and "AGOA: Dividend" in t
        assert "plata dividendului" not in t  # plata e în martie, în afara săptămânii
    finally:
        bvbinfo.financial_calendar, bvbinfo.dividends = old


def test_format_postari_evenimente():
    import bvbevents
    ev = {"symbol": "BVB", "company": "BURSA DE VALORI BUCURESTI", "pdf": "https://x.pdf", "url": ""}
    det = {"tip": "AGEA", "data_aga": "2027-01-08", "data_referinta": "",
           "puncte": [{"tip": "majorare_capital", "valoare": "32.055.260 lei", "data_inregistrare": "28.01.2027",
                       "data_ex": "27.01.2027"},
                      {"tip": "majorare_capital", "descriere": "Mandatarea Consiliului Bursei sa aprobe ca Bursa de "
                       "Valori Bucuresti S.A., in calitate de actionar al CCP.RO, sa participe la majorarea capitalului",
                       "data_inregistrare": "28.01.2027", "data_ex": "27.01.2027"}]}
    t = bvbevents.aga_post(ev, det)
    assert t.count("ultima zi cu drept") == 1 and "#BVB #BVB" not in t and "capi\n" not in t and "…" in t
    o = bvbevents.offer_post({"symbol": "MIB", "company": "MIB", "pdf": "p", "url": ""},
                             {"tip": "ofertă publică de cumpărare", "emitent": "MIB", "instrument": "acțiuni proprii",
                              "inceput": "2026-12-28", "sfarsit": "2027-01-14", "pret": "18,50 lei/acțiune",
                              "moneda": "lei", "valoare": "", "dobanda": "", "intermediar": ""})
    assert "18,50 lei/acțiune" in o and "acțiune lei" not in o


def test_cota_zilnica_de_stiri():
    from datetime import datetime
    old_dt, old_log = nb.ro_dt, nb.extras.load_log
    try:
        for hour, expected in [(7, 2), (12, 6), (22, 12)]:
            fixed = datetime(2026, 12, 23, hour, 0, tzinfo=nb.ro_dt().tzinfo)
            nb.ro_dt = lambda ts=None, fixed=fixed: fixed if ts is None else old_dt(ts)
            nb.extras.load_log = lambda: []
            assert nb.news_quota() == (0, expected), (hour, nb.news_quota())
    finally:
        nb.ro_dt, nb.extras.load_log = old_dt, old_log


def test_bilantul_anului():
    import cifre
    from datetime import date
    old = cifre.indices_performance, cifre.eur_series
    cifre.indices_performance = lambda: {n: {"ytd": v} for n, v in
                                         [("BET", 18.4), ("BET-TR", 24.1), ("BET-FI", 9.8), ("BET-NG", -3.2)]}
    cifre.eur_series = lambda y: {"2025-12-31": 5.0950, "2026-12-30": 5.1234}
    try:
        text, image = cifre.year_post(date(2026, 12, 31))
        assert "BET: +18,40%" in text and "BET-NG: -3,20%" in text and "+0,56%" in text and image
        assert not nb.violates_no_advice(text)
    finally:
        cifre.indices_performance, cifre.eur_series = old


def test_grafic_variatii():
    import grafice
    d = {"days": {"2026-12-23": [["SAFE", 1, 1, 4.6, 200000, 0, 0], ["BRD", 1, 1, -2.9, 900000, 0, 0],
                                 ["MIC", 1, 1, 9.0, 5000, 0, 0], ["TLV", 1, 1, 0.5, 9e6, 0, 0],
                                 ["SNP", 1, 1, -0.4, 5e6, 0, 0]]}}
    mv = grafice.movers(d, "2026-12-23")
    assert mv == [("SAFE", 4.6), ("TLV", 0.5), ("SNP", -0.4), ("BRD", -2.9)]  # MIC are rulaj prea mic
    assert grafice.bars("t", "s", mv, "src")[:4] == b"\x89PNG"


def test_preluat_din_finanalytix():
    import time
    now = time.time()
    sc = lambda t: r.score_item({"title": t, "summary": "Detalii despre eveniment și cifre. " * 6,
                                 "link": "https://www.profit.ro/x", "source": "Profit.ro", "ts": now})["score"]
    assert sc("Hidroelectrica a recepționat bateriile cu capacitate de 72 MWh de la Crucea Nord") >= 70
    assert sc("Polițiștii au descins la un restaurant din Capitală într-un dosar de înșelăciune") == 0


def test_telegram_abonare_si_filtru(tmp_path, monkeypatch):
    import telegram_bot as tg
    monkeypatch.setattr(tg, "TOKEN", "123:test")
    monkeypatch.setattr(tg, "STATE", tmp_path / "telegram.json")
    subs = {}
    priv = {"id": 11, "type": "private"}

    def press(cid, data):
        return tg.handle({"callback_query": {"id": "c", "data": data,
                                             "message": {"chat": {"id": cid, "type": "private"}, "message_id": 5}}},
                         subs)

    acts = tg.handle({"message": {"chat": priv, "text": "/start"}}, subs)
    assert acts[0][0] == "menu" and subs == {}
    # bife multiple: România + Educație
    a1 = press(11, "sub:t:ro")
    assert ("backfill", 11, ["ro"]) in a1
    a2 = press(11, "sub:t:edu")
    assert not any(a[0] == "backfill" for a in a2)  # educația nu are știri de recuperat
    assert subs["11"] == ["ro", "edu"]
    press(11, "sub:t:ro")  # debifare
    assert subs["11"] == ["edu"]
    press(22, "sub:world")  # buton din meniul vechi
    press(33, "sub:all")
    subs["44"] = "ro"  # format vechi salvat
    # grupurile și datele străine sunt ignorate
    tg.handle({"message": {"chat": {"id": -5, "type": "group"}, "text": "/start"}}, subs)
    press(11, "sub:t:hack")
    assert subs["11"] == ["edu"] and subs["22"] == ["world"] and subs["33"] == ["ro", "world", "edu"]
    assert sorted(tg.recipients(subs, "ro")) == ["33", "44"]
    assert sorted(tg.recipients(subs, "world")) == ["22", "33"]
    assert sorted(tg.recipients(subs, "edu")) == ["11", "33"]
    press(11, "sub:t:edu")  # ultima bifă scoasă = dezabonare
    assert "11" not in subs
    tg.handle({"message": {"chat": {"id": 22, "type": "private"}, "text": "/stop"}}, subs)
    assert "22" not in subs
    # starea e salvată criptat: alegerile nu apar în clar
    tg.save({"offset": 9, "subs": subs})
    raw = (tmp_path / "telegram.json").read_text()
    assert "subs" not in raw and "world" not in raw and tg.load()["subs"] == subs


def test_telegram_ultimele_stiri(monkeypatch):
    import news_bot as nb
    log = [
        {"kind": "news", "post_id": "1", "region": "ro", "text": "Știre RO veche", "source": "ZF", "link": "https://a"},
        {"kind": "revista", "post_id": "2", "text": "Revista"},
        {"kind": "news", "post_id": "3", "region": "world", "text": "Știre externă", "message": "MESAJ EXTERN"},
        {"kind": "news", "post_id": "4", "region": "ro", "text": "Știre RO nouă", "message": "MESAJ RO"},
        {"kind": "rejected", "region": "ro", "text": "respinsă"},
    ]
    monkeypatch.setattr(nb.extras, "load_log", lambda: log)
    ro = nb.recent_news_messages({"ro"}, 3)
    assert ro[-1] == "MESAJ RO" and "Știre RO veche" in ro[0] and "📰 Sursa: ZF" in ro[0] and len(ro) == 2
    assert nb.recent_news_messages({"world"}, 3) == ["MESAJ EXTERN"]
    assert nb.recent_news_messages({"ro", "world"}, 2) == ["MESAJ EXTERN", "MESAJ RO"]


def test_anunt_o_singura_data(monkeypatch):
    import news_bot as nb
    calls = []
    monkeypatch.setattr(nb, "DRY_RUN", False)
    monkeypatch.setattr(nb, "publish", lambda text, link, tg="edu": calls.append((link, tg)) or "p1")
    monkeypatch.setattr(nb.extras, "append_log", lambda e: None)
    posted = []
    nb.run_anunturi(posted)
    nb.run_anunturi(posted)
    assert calls == [("https://t.me/VilceanuFinanteBot", None)] and "an:telegram-bot-2026-12" in posted


def test_moderare_fara_date_personale_in_loguri(monkeypatch):
    import extras
    lines = []

    class R:
        def __init__(self, d): self.d = d
        def json(self): return self.d

    feed = {"data": [{"id": "p1", "comments": {"data": [
        {"id": "c1", "message": "Sunați-mă la 0722 123 456 pentru profit", "from": {"id": "u1", "name": "Ion Popescu"}},
        {"id": "c2", "message": "Bună știre, mulțumesc", "from": {"id": "u2", "name": "Maria"}},
    ]}}]}
    monkeypatch.setattr(extras.requests, "get", lambda url, params=None, timeout=0:
                        R({"id": "page"}) if url.endswith("/me") else R(feed))
    monkeypatch.setattr(extras.requests, "post", lambda url, data=None, timeout=0: R({"success": True}))
    posted = []
    assert extras.moderate_comments("tok", "v21.0", posted, lines.append, False) == 1
    out = "\n".join(lines)
    assert "Ion Popescu" not in out and "0722" not in out and "Sunați" not in out
    assert "c1" in out and "număr de telefon" in out and "h:c1" in posted


def test_telegram_nota_confidentialitate():
    import telegram_bot as tg
    acts = tg.handle({"message": {"chat": {"id": 5, "type": "private"}, "text": "/start"}}, {})
    assert tg.PRIVACY_URL in acts[0][2]


def test_telegram_butoane_schimbare_si_renuntare():
    import telegram_bot as tg
    subs = {}

    def msg(text):
        return tg.handle({"message": {"chat": {"id": 9, "type": "private"}, "text": text}}, subs)

    def press(data):
        return tg.handle({"callback_query": {"id": "c", "data": data,
                                             "message": {"chat": {"id": 9, "type": "private"}, "message_id": 1}}}, subs)

    a = press("sub:t:world")  # prima abonare: primește tastatura fixă
    assert ("text", 9, tg.WELCOME_SUB, tg.REPLY_KB) in a and subs["9"] == ["world"]
    a = msg(tg.BTN_CHANGE)  # butonul „Schimbă ce primesc” deschide meniul cu bife
    assert a[0][0] == "menu" and "sub:t:ro" in str(a[0][3])
    a = msg(tg.BTN_STOP)  # butonul „Renunț” cere confirmare, nu dezabonează direct
    assert a[0][0] == "menu" and "sub:stop" in str(a[0][3]) and subs["9"] == ["world"]
    a = press("sub:keep")
    assert subs["9"] == ["world"] and "Rămâi abonat" in a[-1][3]
    msg(tg.BTN_STOP)
    a = press("sub:stop")
    assert "9" not in subs and ("text", 9, tg.STOP_TEXT, tg.REMOVE_KB) in a
    # debifarea ultimei categorii ascunde și tastatura
    press("sub:t:edu")
    a = press("sub:t:edu")
    assert "9" not in subs and ("text", 9, tg.STOP_TEXT, tg.REMOVE_KB) in a


def test_reclame_doar_marcaje_reale():
    P = r.is_promo
    for text in ["NuScale: după ce Nuclearelectrica a renunțat la parteneriatul pentru proiectul de la Doicești",
                 "Piața de publicitate online a crescut cu 12% în 2026", "Abonamentele la energie se scumpesc",
                 "Electrica și Enel semnează un parteneriat strategic pentru rețele inteligente"]:
        assert not P(text), text
    for text in ["Articol susținut de Banca X: cum economisești", "Material realizat în parteneriat cu Fondul Y",
                 "(P) Cele mai bune oferte de credit", "Advertorial: investește inteligent", "Conținut sponsorizat",
                 "Articolul complet este disponibil doar pentru abonați", "Citește mai mult la Profit Insider"]:
        assert P(text), text


def test_video_cu_rezumat_nu_e_penalizat():
    import time
    base = {"title": "Stocks Slide as Oil Surges on Fresh War Worries", "source": "Bloomberg Markets",
            "link": "https://www.bloomberg.com/news/videos/2026-12-31/stocks-slide", "ts": time.time(), "region": "world"}
    lung = r.score_item(dict(base, summary="US stocks and Treasuries tumbled as crude oil climbed on the last day of "
                                           "the year, with tensions in the Middle East, doubts over the technology sector and "
                                           "expectations of Federal Reserve rate hikes. The S&P 500 fell 0.9%."))
    scurt = r.score_item(dict(base, summary="Markets wrap."))
    assert not any("Clip video" in x for x in lung["reasons"]) and any("Clip video" in x for x in scurt["reasons"])


def test_fereastra_de_dimineata():
    import news_bot as nb
    assert nb.max_age_hours(7) == 11 and nb.max_age_hours(8) == 11
    assert nb.max_age_hours(9) == 8 and nb.max_age_hours(21) == 8


def test_telegram_emitentii_mei():
    import telegram_bot as tg
    known = {"TLV", "SNP", "H2O", "BRD"}
    subs = {}

    def msg(text, cid=4):
        return tg.handle({"message": {"chat": {"id": cid, "type": "private"}, "text": text}}, subs, known)

    a = msg("tlv, SNP")  # doar simboluri = adăugare; abonat nou: primește tastatura și nota de confidențialitate
    assert subs["4"] == {"c": [], "s": ["TLV", "SNP"]}
    assert any(x[0] == "text" and tg.PRIVACY_URL in x[2] for x in a)
    a = msg("/urmaresc XYZ BRD")
    assert subs["4"]["s"] == ["TLV", "SNP", "BRD"] and "XYZ" in a[0][2]
    assert msg("Bună ziua") and subs["4"]["s"] == ["TLV", "SNP", "BRD"]  # textul obișnuit nu adaugă nimic
    a = msg(tg.BTN_SYMS)
    assert "sym:del:TLV" in str(a[0][3])
    tg.handle({"callback_query": {"id": "c", "data": "sym:del:TLV",
                                  "message": {"chat": {"id": 4, "type": "private"}, "message_id": 2}}}, subs, known)
    msg("/renunt snp")
    assert subs["4"]["s"] == ["BRD"]
    subs["5"] = ["ro"]
    subs["6"] = {"c": ["edu"], "s": ["H2O"]}
    assert sorted(tg.recipients(subs, None, {"BRD"})) == ["4"]
    assert sorted(tg.recipients(subs, "ro", {"H2O"})) == ["5", "6"]
    assert sorted(tg.recipients(subs, "edu", {"BRD", "H2O"})) == ["4", "6"]
    msg("/renunt BRD")
    assert "4" not in subs  # fără categorii și fără emitenți = dezabonat


def test_simboluri_din_postari():
    import news_bot as nb
    nb._KNOWN_SYMS = {"TLV", "SNP", "H2O", "BRD", "BVB", "EL"}
    try:
        assert nb.post_symbols("📊 TLV (Banca Transilvania): rezultate\n\n#TLV #BVB #rezultate") == {"TLV"}
        assert nb.post_symbols("Dividende\n\n• SNP (OMV Petrom): 0,04 lei\n• 05.01 – BRD (BRD): AGA") == {"SNP", "BRD"}
        assert nb.post_symbols("EL ESTE o știre despre BVB fără simboluri") == set()
    finally:
        nb._KNOWN_SYMS = None


def test_reamintiri_personale():
    import news_bot as nb
    from datetime import date
    today = date(2027, 3, 1)  # luni
    divs = [{"symbol": "SNP", "ex": date(2027, 3, 2), "dividend_txt": "0,04"},   # azi e ultima zi cu drept
            {"symbol": "H2O", "ex": date(2027, 3, 3), "dividend_txt": "5,00"},   # mâine
            {"symbol": "TLV", "ex": date(2027, 3, 10), "dividend_txt": "1,00"}]  # prea departe
    agas = [{"symbol": "BRD", "date": date(2027, 3, 3), "event": "AGAO: Dividend"}]
    cal = [{"symbol": "TLV", "date": date(2027, 3, 2), "event": "Publicare raport anual"}]
    it = nb.reminder_items(today, divs, agas, cal)
    assert "azi este ultima zi cu drept" in it["SNP"][0] and "0,04" in it["SNP"][0]
    assert "următoarea zi de tranzacționare" in it["H2O"][0]
    assert "BRD" in it and "TLV" in it and len(it["TLV"]) == 1 and "raport" in it["TLV"][0]


def test_sezonul_de_raportari(tmp_path, monkeypatch):
    import bvbevents
    import time
    from datetime import date
    monkeypatch.setattr(bvbevents, "FILE", tmp_path / "ev.json")
    now = time.time()
    rez = lambda v, vp, p, pp: {"perioada": "anul 2026 (preliminar)", "unitate": "mil. lei", "nivel": "consolidat",
                               "randuri": [["Cifra de afaceri", v, vp], ["Profit net", p, pp]]}
    d = {"indici": {}, "events": {
        "a": {"symbol": "TLV", "company": "BANCA TRANSILVANIA S.A.", "kind": "rezultate", "status": "publicat",
              "ts": now, "posted_at": [now], "rez": rez("1.100", "1.000", "500", "400")},
        "b": {"symbol": "SNP", "company": "OMV PETROM S.A.", "kind": "rezultate", "status": "publicat",
              "ts": now, "posted_at": [now], "rez": rez("900", "1.000", "-50", "100")},
        "c": {"symbol": "H2O", "company": "HIDROELECTRICA", "kind": "rezultate", "status": "sarit",
              "ts": now, "posted_at": [], "rez": rez("1", "1", "1", "1")}}}
    bvbevents.save(d)
    text, chart, syms = bvbevents.season_post(date.today())
    assert syms == ["SNP", "TLV"] and "H2O" not in text
    assert "profit net +25,0%" in text and "cifra de afaceri +10,0%" in text
    assert "profit net: -50 față de 100 mil. lei" in text  # la pierdere nu calculăm procent
    assert chart == [("TLV", 25.0)] and "Sursa" in text
    assert bvbevents.season_post(date.today(), min_rows=3) is None


def test_quiz_banca_si_reguli():
    import quiz
    import news_bot as nb
    from datetime import date
    items = quiz.bank()
    assert len(items) >= 20
    for q in items:
        assert not nb.violates_no_advice(q["q"] + " " + " ".join(q["o"]) + " " + q["e"]), q["q"]
    sat, sun = date(2027, 1, 2), date(2027, 1, 3)
    assert quiz.pick(sat) == quiz.pick(sun)  # sâmbătă întrebarea, duminică răspunsul la aceeași întrebare
    q = quiz.pick(sat)
    assert q["q"] in quiz.question_post(sat) and f"{quiz.LETTERS[q['a']]}) {q['o'][q['a']]}" in quiz.answer_post(sun)


def test_telegram_explica_emitentii_mei():
    import telegram_bot as tg
    acts = tg.handle({"message": {"chat": {"id": 8, "type": "private"}, "text": "/start"}}, {})
    assert "TLV SNP" in acts[0][2] and "/emitenti" in acts[0][2]


def test_anunt_editare_o_singura_data(monkeypatch):
    import news_bot as nb
    calls = []

    class R:
        ok = True
        def json(self): return {"success": True}

    monkeypatch.setattr(nb, "DRY_RUN", False)
    monkeypatch.setattr(nb, "publish", lambda *a, **k: "p1")
    monkeypatch.setattr(nb.extras, "append_log", lambda e: None)
    monkeypatch.setattr(nb.requests, "post", lambda url, data=None, timeout=0: calls.append((url, data["message"])) or R())
    posted = ["an:telegram-bot-2026-12"]
    nb.run_anunturi(posted)
    nb.run_anunturi(posted)
    assert len(calls) == 1 and calls[0][0].endswith("1042739588919164_122133592785119031")
    assert "TLV SNP H2O" in calls[0][1] and "an:telegram-bot-2027-01-emitenti" in posted


def test_quiz_raspuns_pe_telegram():
    import telegram_bot as tg
    import quiz
    from datetime import date
    q = quiz.pick(date(2027, 1, 2))
    good = "ABC"[q["a"]]
    bad = "ABC"[(q["a"] + 1) % 3]

    def msg(text, qq=q):
        return tg.handle({"message": {"chat": {"id": 3, "type": "private"}, "text": text}}, {"3": ["edu"]}, set(), qq)

    assert msg(good.lower())[0][2].startswith("✅ Corect!")
    a = msg(f"{bad})")[0][2]
    assert a.startswith("❌") and f"Răspunsul corect: {good})" in a and q["e"] in a
    assert msg(f"Răspuns: {good}")[0][2].startswith("✅")
    assert "niciun quiz" in msg("A", None)[0][2]
    assert msg("Am o întrebare")[0][0] == "menu"  # textul obișnuit nu e luat drept răspuns


def test_quiz_sondaj_telegram(tmp_path, monkeypatch):
    import telegram_bot as tg
    import quiz
    for q in quiz.bank():  # limitele Telegram pentru sondaje
        assert len(tg.poll_explanation(q)) <= 200 and all(len(o) <= 100 for o in q["o"])
        assert len(f"🧠 Quiz-ul săptămânii: {q['q']}") <= 300
    monkeypatch.setattr(tg, "TOKEN", "1:x")
    monkeypatch.setattr(tg, "STATE", tmp_path / "t.json")
    tg.save({"offset": 0, "subs": {"1": ["edu"], "2": ["ro"], "3": {"c": [], "s": ["TLV"]}}})
    calls = []
    monkeypatch.setattr(tg, "_call", lambda m, **k: calls.append((m, k)) or {"ok": True})
    q = quiz.bank()[0]
    assert tg.send_quiz_poll(q) == 1
    m, k = calls[0]
    assert m == "sendPoll" and k["chat_id"] == 1 and k["type"] == "quiz" and k["correct_option_id"] == q["a"]


def test_quiz_doar_pe_telegram(monkeypatch):
    import news_bot as nb
    from datetime import datetime
    fb, tgc = [], []
    monkeypatch.setattr(nb, "DRY_RUN", False)
    monkeypatch.setattr(nb, "publish", lambda *a, **k: fb.append(a) or "p")
    monkeypatch.setattr(nb, "publish_photo", lambda *a, **k: fb.append(a) or "p")
    monkeypatch.setattr(nb.telegram_bot, "send_quiz_poll", lambda q, log=print: tgc.append(q["q"]) or 1)
    posted = []
    nb.run_quiz(posted, datetime(2027, 1, 9, 12, 30), [])   # sâmbătă
    nb.run_quiz(posted, datetime(2027, 1, 9, 13, 0), [])    # a doua rulare: nu se repetă
    nb.run_quiz(posted, datetime(2027, 1, 10, 12, 30), [])  # duminică: nimic
    assert fb == [] and len(tgc) == 1 and "tg:quiz-poll:2027-01" in posted


def test_citatul_zilei():
    import citate
    from datetime import date, timedelta
    texts = {citate.post_text(date(2027, 1, 1) + timedelta(days=i)) for i in range(len(citate.QUOTES))}
    assert len(texts) == len(citate.QUOTES)  # fiecare zi din ciclu are alt citat
    for q, author, source in citate.QUOTES:
        t = f"„{q}” — {author}"
        assert not nb.violates_no_advice(t), t
        assert author and source


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK", name)
