"""Tests für eingang.py mit echten
Dateien und Datenbank, aber ohne Modell, Watch-Folder-Threads und Papierkorb."""
from __future__ import annotations

import json
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

import eingang as eingang_modul
import ollama_bootstrap
import pdf_aufteilen
import ui_fenster
from database import Database
from eingang import Betrieb, Eingang, EingangFehler, Nachfrage
from extraction import ExtractionError, ExtractionResult
from single_instance import SingleInstance
from ui_daten import Uebersicht
from watcher import EingangsordnerWatcher

SPAETER = (date.today() + timedelta(days=30)).isoformat()


class Watcher(EingangsordnerWatcher):
    """Wie der echte, aber ohne Überwachung: Dateien meldet der Test selbst."""

    def start(self) -> None:
        for pfad in self.bestehende_dateien():
            self._on_stable_file(pfad)

    def stop(self) -> None:
        pass


class Umgebung:
    def __init__(self, ordner: Path) -> None:
        self.ordner = ordner
        self.eingang, self.ziel = ordner / "Eingang", ordner / "Archiv"
        self.eingang.mkdir()
        self.ziel.mkdir()
        self.einstellen(str(self.eingang), str(self.ziel))
        self.db = Database()
        self.antworten: dict[str, dict] = {}
        self.papierkorb: list[Path] = []
        self.bereit_aufgerufen = 0
        self.e = Eingang(
            self.db, extrahieren=self._extrahieren, bereitstellen=self._bereitstellen, watcher_fabrik=Watcher,
            papierkorb=self._wegwerfen,
        )

    def einstellen(self, eingang: str | None, ziel: str | None) -> None:
        (self.ordner / "settings.json").write_text(
            json.dumps({"eingangsordner": eingang, "zielordner": ziel}), encoding="utf-8"
        )

    def _bereitstellen(self, *_a, **_k) -> None:
        self.bereit_aufgerufen += 1

    def _extrahieren(self, pfad: Path) -> ExtractionResult:
        antwort = self.antworten.get(pfad.name, {})
        if "fehler" in antwort:
            raise ExtractionError(antwort["fehler"], hilfe_url=antwort.get("hilfe"))
        daten = {"absender": f"Amt {pfad.stem}", "betreff": f"Schreiben {pfad.stem}", "datum": "2026-03-04",
                 "kategorie": "Behoerde", "hat_frist": False, "frist_datum": None, "frist_art": None,
                 "konfidenz": 0.95, "empfaenger": None, "kurzzusammenfassung": "Text", **antwort}
        return ExtractionResult(data=daten, quelle_datei=pfad)

    def _wegwerfen(self, pfade) -> None:
        self.papierkorb += pfade
        for p in pfade:
            p.unlink()

    def datei(self, name: str, inhalt: bytes | None = None) -> Path:
        pfad = self.eingang / name
        pfad.write_bytes(inhalt if inhalt is not None else name.encode())
        return pfad

    def starte(self) -> dict[str, str]:
        """Startet, wartet bis alles verarbeitet ist; Liefert Kennungen je Dateiname."""
        self.e.starten()
        return self.warte()

    def warte(self) -> dict[str, str]:
        ende = time.time() + 20
        while True:
            liste = self.e.eintraege()
            if self.e.bereit and not any(x["status"] in ("wartet", "analysiert") for x in liste):
                return {x["datei"]: x["id"] for x in liste}
            assert time.time() < ende, (self.e.meldung, liste)
            time.sleep(0.05)

    def kurz(self, name: str) -> dict:
        return next(x for x in self.e.eintraege() if x["datei"] == name)


@pytest.fixture
def u(isolierte_umgebung, monkeypatch):
    monkeypatch.setattr(eingang_modul, "stop_ollama_server", lambda: None)
    monkeypatch.setattr(eingang_modul, "selbstheilung_sperren", lambda: None)  # wirkt sonst auf andere Tests
    monkeypatch.setattr(eingang_modul, "should_erfasse_volltext", lambda: False)
    umgebung = Umgebung(isolierte_umgebung)
    yield umgebung
    umgebung.e.stoppen()


def _felder(u, kennung: str, **aenderungen) -> dict:
    return {**u.e.detail(kennung)["felder"], **aenderungen}


def _pdf(pfad: Path, texte: list[str]) -> Path:
    d = pymupdf.open()
    for text in texte:
        d.new_page().insert_textbox(pymupdf.Rect(50, 50, 545, 790), text, fontsize=11)
    d.save(pfad)
    d.close()
    return pfad


STAPEL = ["Stadtwerke Sehr geehrte Frau Muster, erfunden.", "Amt Beispiel Guten Tag, erfunden."]


class TestStart:
    @pytest.mark.parametrize("eingang, ziel", [(None, None), ("gibt/es/nicht", "x")])
    def test_ohne_ordner_kein_start(self, u, eingang, ziel):
        u.einstellen(eingang, ziel)

        with pytest.raises(EingangFehler):
            u.e.starten()
        assert not u.e.aktiv

    def test_start_erkennt_vorhandene_dateien(self, u):
        u.datei("a.jpg")

        ids = u.starte()

        assert u.bereit_aufgerufen == 1 and list(ids) == ["a.jpg"]
        assert u.kurz("a.jpg")["status"] == "pruefen" and u.kurz("a.jpg")["absender"] == "Amt a"

    def test_ollama_nicht_bereit(self, u):
        def kaputt(*_a, **_k):
            raise ollama_bootstrap.OllamaBootstrapError("Ollama fehlt", hilfe_url="https://ollama.com")

        u.e._bereitstellen = kaputt
        u.e.starten()
        ende = time.time() + 5
        while not u.e.start_fehlgeschlagen:
            assert time.time() < ende
            time.sleep(0.02)

        assert u.e.meldung == "Ollama fehlt" and not u.e.bereit

    def test_doppelt_gemeldete_datei_nur_einmal_geaenderte_neu(self, u):
        pfad = u.datei("a.jpg")
        u.starte()
        erste = u.e.eintraege()[0]["id"]

        u.e._neue_datei(pfad)
        assert [x["id"] for x in u.e.eintraege()] == [erste]

        pfad.write_bytes(b"ein ganz anderer Inhalt")
        u.e._neue_datei(pfad)
        u.warte()
        assert len(u.e.eintraege()) == 1 and u.e.eintraege()[0]["id"] != erste

    def test_geloeschte_datei_verschwindet(self, u):
        pfad = u.datei("a.jpg")
        u.starte()

        pfad.unlink()

        assert u.e.eintraege() == []


class TestAnzeige:
    def test_fehler_und_erneut_versuchen(self, u):
        u.datei("a.jpg")
        u.antworten["a.jpg"] = {"fehler": "unlesbar", "hilfe": "https://example.org/hilfe"}
        kennung = u.starte()["a.jpg"]
        assert u.kurz("a.jpg") == {**u.kurz("a.jpg"), "status": "fehler", "fehler": "unlesbar", "hilfe": True}
        assert u.e.hilfe_adresse(kennung) == "https://example.org/hilfe"

        u.antworten.clear()
        u.e.erneut(kennung)
        u.warte()

        assert u.kurz("a.jpg")["status"] == "pruefen"

    def test_unerwarteter_fehler_beendet_die_arbeit_nicht(self, u):
        u.datei("a.jpg")
        u.datei("b.jpg")
        echt = u._extrahieren
        u.e._extrahieren = lambda p: (_ for _ in ()).throw(RuntimeError("bumm")) if p.name == "a.jpg" else echt(p)

        u.starte()

        assert u.kurz("a.jpg")["status"] == "fehler" and u.kurz("b.jpg")["status"] == "pruefen"

    def test_unsicher_und_duplikate(self, u):
        u.datei("a.jpg", b"gleich")
        u.datei("b.jpg", b"gleich")
        u.antworten["b.jpg"] = {"konfidenz": 0.2}

        u.starte()
        hinweise = {x["datei"]: x["duplikat"] for x in u.e.eintraege()}

        assert u.kurz("b.jpg")["unsicher"] and not u.kurz("a.jpg")["unsicher"]
        assert sorted(bool(h) for h in hinweise.values()) == [False, True]
        assert "identisch" in "".join(hinweise.values())

    def test_detail_nennt_gruppe_ordner_und_keine_pfade(self, u):
        (u.ziel / "Amt Muster Nord" / "2024").mkdir(parents=True)
        for name in ("a.jpg", "b.jpg"):
            u.datei(name)
            u.antworten[name] = {"absender": "Amt Muster Nor", "datum": "2026-03-04"}
        ids = u.starte()
        # gleichzeitig angekommen, also gegenseitig als zusammengehörig vorgeschlagen
        for kennung in ids.values():
            eintrag = u.e._eintraege[kennung]
            eintrag.gruppe = [x.pfad for x in u.e._eintraege.values()]

        detail = u.e.detail(ids["a.jpg"])

        assert [(g["datei"], g["gleich"]) for g in detail["gruppe"]] == [("b.jpg", True)]
        assert detail["aehnlicherOrdner"] == "Amt Muster Nord"
        assert detail["felder"]["ablage_jahr"] == "2026" and "2024" in detail["jahre"]
        assert str(u.ordner) not in json.dumps(detail) and str(u.ordner) not in json.dumps(u.e.eintraege())

    def test_vorschaubild(self, u):
        Image.new("RGB", (800, 1000), "red").save(u.eingang / "foto.png")
        _pdf(u.eingang / "brief.pdf", ["erfunden"])
        ids = u.starte()

        for name in ids:
            assert u.e.bild(ids[name], 1, 200).startswith("data:image/jpeg;base64,")
        with pytest.raises(EingangFehler, match="Seite"):
            u.e.bild(ids["brief.pdf"], 2, 200)
        with pytest.raises(EingangFehler):
            u.e.bild("d999", 1, 200)


class TestAblegen:
    def test_ablegen_mit_frist(self, u):
        pfad = u.datei("a.jpg")
        kennung = u.starte()["a.jpg"]

        ergebnis = u.e.ablegen(
            kennung, _felder(u, kennung, absender="Stadtwerke", hat_frist=True, frist_datum=SPAETER, frist_art="Zahlungsfrist"), []
        )

        dok = u.db.get_dokument(ergebnis["dokumentId"])
        assert Path(dok.zielpfad).is_file() and not pfad.exists() and dok.datei_hash
        assert ergebnis["ablageort"].startswith("Stadtwerke / 2026 / ")
        assert [f.frist_datum for f in u.db.fristen_fuer_dokument(dok.id)] == [SPAETER]
        assert u.e.eintraege() == []

    def test_mehrseitig_als_gruppe(self, u):
        u.datei("a.jpg")
        u.datei("b.jpg")
        ids = u.starte()
        u.e._eintraege[ids["a.jpg"]].gruppe = [u.eingang / "a.jpg", u.eingang / "b.jpg"]

        ergebnis = u.e.ablegen(ids["a.jpg"], _felder(u, ids["a.jpg"]), [ids["b.jpg"]])

        dok = u.db.get_dokument(ergebnis["dokumentId"])
        assert len(dok.quelldateien) == 2 and dok.zielpfad.endswith("_S1.jpg") and u.e.eintraege() == []

    def test_fremde_kennung_in_der_gruppe_wird_abgelehnt(self, u):
        u.datei("a.jpg")
        u.datei("b.jpg")
        ids = u.starte()
        u.e._eintraege[ids["a.jpg"]].gruppe = [u.eingang / "a.jpg"]

        with pytest.raises(EingangFehler):
            u.e.ablegen(ids["a.jpg"], _felder(u, ids["a.jpg"]), [ids["b.jpg"]])
        assert u.db.alle_dokumente() == []

    @pytest.mark.parametrize("aenderung, meldung", [
        ({"datum": "04.03.2026"}, "Datum"),
        ({"hat_frist": True, "frist_datum": ""}, "Datum"),
        ({"hat_frist": True, "frist_datum": "2026-02-30"}, "Datum"),
        ({"absender": "x" * 201}, "zu lang"),
    ])
    def test_ungueltige_angaben(self, u, aenderung, meldung):
        pfad = u.datei("a.jpg")
        kennung = u.starte()["a.jpg"]

        with pytest.raises(EingangFehler, match=meldung):
            u.e.ablegen(kennung, _felder(u, kennung, **aenderung), [])
        assert pfad.is_file() and u.db.alle_dokumente() == []

    def test_gefaehrliche_namen_bleiben_im_zielordner(self, u):
        u.datei("a.jpg")
        kennung = u.starte()["a.jpg"]

        ergebnis = u.e.ablegen(kennung, _felder(u, kennung, absender="..\\..\\Oben", ablage_jahr="../.."), [])

        ziel = Path(u.db.get_dokument(ergebnis["dokumentId"]).zielpfad).resolve()
        assert ziel.is_relative_to(u.ziel.resolve())

    def test_duplikat_erst_nach_bestaetigung(self, u):
        u.datei("a.jpg", b"1")
        u.antworten = {n: {"absender": "Amt", "betreff": "Gleich"} for n in ("a.jpg", "b.jpg")}
        erste = u.starte()["a.jpg"]
        u.e.ablegen(erste, _felder(u, erste), [])
        u.e._neue_datei(u.datei("b.jpg", b"2"))
        zweite = u.warte()["b.jpg"]

        with pytest.raises(Nachfrage, match="bereits abgelegt"):
            u.e.ablegen(zweite, _felder(u, zweite), [])
        assert len(u.db.alle_dokumente()) == 1

        u.e.ablegen(zweite, _felder(u, zweite), [], trotz_duplikat=True)
        assert len(u.db.alle_dokumente()) == 2

    def test_stapel_nur_unbedenkliches(self, u):
        (u.ziel / "Amt Muster Nord" / "2024").mkdir(parents=True)
        u.antworten = {
            "frist.jpg": {"hat_frist": True, "frist_datum": SPAETER, "frist_art": "Sonstige"},
            "unsicher.jpg": {"konfidenz": 0.1},
            "ordner.jpg": {"absender": "Amt Muster Nor"},
        }
        for name in ("gut.jpg", *u.antworten):
            u.datei(name)
        ids = u.starte()

        ergebnis = u.e.ablegen_mehrere(list(ids.values()))

        assert len(ergebnis["abgelegt"]) == 1
        text = " ".join(ergebnis["uebersprungen"])
        assert all(g in text for g in ("Frist erkannt", "Erkennung unsicher", "ähnlicher Ordner"))
        assert sorted(x["datei"] for x in u.e.eintraege()) == ["frist.jpg", "ordner.jpg", "unsicher.jpg"]

    def test_rueckgaengig(self, u):
        pfad = u.datei("a.jpg")
        kennung = u.starte()["a.jpg"]
        nummer = u.e.ablegen(kennung, _felder(u, kennung, hat_frist=True, frist_datum=SPAETER), [])["dokumentId"]

        u.e.zuruecknehmen(nummer)

        assert pfad.is_file() and u.db.alle_dokumente() == [] and u.db.alle_fristen() == []
        assert list(u.ziel.iterdir()) == []
        with pytest.raises(EingangFehler):
            u.e.zuruecknehmen(nummer)

    def test_verwerfen_in_den_papierkorb(self, u):
        pfad = u.datei("a.jpg")
        kennung = u.starte()["a.jpg"]

        assert u.e.verwerfen(kennung, []) == 1

        assert u.papierkorb == [pfad] and u.e.eintraege() == []

    def test_standard_empfaenger(self, u, monkeypatch):
        monkeypatch.setattr(eingang_modul, "get_standard_empfaenger", lambda: "Erika Muster")
        u.datei("a.jpg")
        kennung = u.starte()["a.jpg"]

        assert u.e.detail(kennung)["felder"]["empfaenger"] == "Erika Muster"


class TestSammelPdf:
    def test_aufteilen(self, u):
        _pdf(u.eingang / "Stapel.pdf", STAPEL)
        kennung = u.starte()["Stapel.pdf"]
        assert u.kurz("Stapel.pdf")["status"] == "sammel" and u.kurz("Stapel.pdf")["briefe"] == 2
        vorschlag = u.e.aufteil_vorschlag(kennung)
        assert [s["neu"] for s in vorschlag["seiten"]] == [True, True]

        ergebnis = u.e.aufteilen(kennung, [[1], [2]])

        assert ergebnis == {"anzahl": 2, "originalGeblieben": False}
        assert (u.eingang / pdf_aufteilen.ORIGINAL_UNTERORDNER / "Stapel.pdf").is_file()
        for teil in u.eingang.glob("*.pdf"):
            u.e._neue_datei(teil)
        u.warte()
        assert [x["status"] for x in u.e.eintraege()] == ["pruefen", "pruefen"]
        assert not any(x["aufteilbar"] for x in u.e.eintraege())

    def test_als_einen_brief(self, u):
        _pdf(u.eingang / "Stapel.pdf", STAPEL)
        kennung = u.starte()["Stapel.pdf"]

        u.e.als_einen_brief(kennung)
        u.warte()

        kurz = u.kurz("Stapel.pdf")
        assert kurz["status"] == "pruefen" and kurz["aufteilbar"] and kurz["seiten"] == 2
        assert len(u.e.aufteil_vorschlag(kennung)["seiten"]) == 2  # später doch noch teilbar

    @pytest.mark.parametrize("briefe", [[[1], [1, 2]], [[3]], []])
    def test_ungueltige_aufteilung(self, u, briefe):
        original = _pdf(u.eingang / "Stapel.pdf", STAPEL)
        kennung = u.starte()["Stapel.pdf"]

        with pytest.raises(EingangFehler):
            u.e.aufteilen(kennung, briefe)
        assert [p.name for p in u.eingang.iterdir()] == [original.name]


class Sperre:
    def __init__(self, belegt: list[bool], anfragen: list[bool]) -> None:
        self.already_running = belegt[0]
        self._anfragen = anfragen
        self.offen = True

    def anfrage_pruefen(self) -> bool:
        return bool(self._anfragen) and self._anfragen.pop()

    def close(self) -> None:
        self.offen = False


class TestBetrieb:
    def _betrieb(self, u):
        belegt, anfragen, sperren, gerufen = [False], [], [], []

        def fabrik():
            sperren.append(Sperre(belegt, anfragen))
            return sperren[-1]

        return Betrieb(u.e, fabrik, rufe_nach_vorn=lambda: gerufen.append(1)), belegt, anfragen, sperren, gerufen

    def test_wartet_solange_die_bisherige_app_laeuft(self, u):
        betrieb, belegt, _, sperren, _ = self._betrieb(u)
        belegt[0] = True

        betrieb.pruefe()
        assert betrieb.stand()["art"] == "fremd" and not u.e.aktiv and not sperren[-1].offen

        belegt[0] = False
        betrieb.pruefe()
        u.warte()
        assert betrieb.stand()["art"] == "aktiv" and sperren[-1].offen

    def test_pausieren_gibt_die_sperre_frei(self, u):
        betrieb, _, _, sperren, _ = self._betrieb(u)
        betrieb.pruefe()
        u.warte()

        betrieb.pausieren()
        betrieb.pruefe()

        assert betrieb.stand()["art"] == "pausiert" and not u.e.aktiv and not sperren[-1].offen and len(sperren) == 1
        betrieb.fortsetzen()
        u.warte()
        assert betrieb.stand()["art"] == "aktiv"

    def test_startversuch_der_anderen_app_wird_gemeldet(self, u):
        betrieb, _, anfragen, _, gerufen = self._betrieb(u)
        betrieb.pruefe()
        anfragen.append(True)

        betrieb.pruefe()
        betrieb.pruefe()

        assert gerufen == [1] and betrieb.stand()["anfragen"] == 1

    def test_startfehler_gibt_die_sperre_frei_und_laesst_sich_wiederholen(self, u):
        betrieb, _, _, sperren, _ = self._betrieb(u)
        u.einstellen(None, None)

        betrieb.pruefe()
        betrieb.pruefe()
        assert betrieb.stand()["art"] == "fehler" and "eingerichtet" in betrieb.stand()["text"]
        assert len(sperren) == 1 and not sperren[0].offen

        u.einstellen(str(u.eingang), str(u.ziel))
        betrieb.fortsetzen()
        u.warte()
        assert betrieb.stand()["art"] == "aktiv"

    def test_beenden_sperrt_die_selbstheilung(self, u, monkeypatch):
        gesperrt = []
        monkeypatch.setattr(eingang_modul, "selbstheilung_sperren", lambda: gesperrt.append(1))
        betrieb, _, _, sperren, _ = self._betrieb(u)
        betrieb.pruefe()
        u.warte()

        betrieb.pausieren()
        assert gesperrt == []  # Pausieren lässt Ollama in Ruhe
        betrieb.beenden()

        assert gesperrt == [1] and not sperren[-1].offen

    def test_selbstheilung_gesperrt(self, monkeypatch):
        monkeypatch.setattr(ollama_bootstrap, "_erholung_gesperrt", __import__("threading").Event())
        monkeypatch.setattr(ollama_bootstrap, "is_ollama_running", lambda _h: pytest.fail("darf nicht geprüft werden"))

        ollama_bootstrap.selbstheilung_sperren()

        assert ollama_bootstrap.erholen("http://localhost:1") is False

    def test_echte_sperre_schliesst_die_andere_app_aus(self, u):
        name = f"Briefly-test-{u.ordner.name}-{time.time_ns()}"
        andere = SingleInstance(name)
        betrieb = Betrieb(u.e, lambda: SingleInstance(name))
        betrieb.pruefe()
        assert betrieb.stand()["art"] == "fremd"
        andere.close()

        betrieb.pruefe()
        u.warte()
        zweite = SingleInstance(name)
        assert betrieb.stand()["art"] == "aktiv" and zweite.already_running
        zweite.close()
        betrieb.beenden()


class TestBruecke:
    def test_nachfrage_fehler_und_uebersicht(self, u):
        u.datei("a.jpg", b"1")
        u.antworten = {n: {"absender": "Amt", "betreff": "Gleich"} for n in ("a.jpg", "b.jpg")}
        betrieb = Betrieb(u.e, lambda: Sperre([False], []))
        betrieb.pruefe()
        kennung = u.warte()["a.jpg"]
        status = ui_fenster.ErkennungsStatus(pruefen=lambda: {"ok": True})
        bruecke = ui_fenster.Bruecke(Uebersicht(u.db), betrieb=betrieb, erkennung=status)

        daten = bruecke.uebersicht()["daten"]
        assert daten["betrieb"]["art"] == "aktiv" and daten["wartend"][0]["eintrag"]["id"] == kennung

        felder = bruecke.eintrag_detail(kennung)["daten"]["felder"]
        assert bruecke.eintrag_ablegen(kennung, felder, [])["ok"] is True
        u.e._neue_datei(u.datei("b.jpg", b"2"))
        zweite = u.warte()["b.jpg"]
        antwort = bruecke.eintrag_ablegen(zweite, felder, [])
        assert antwort["ok"] is False and "bereits abgelegt" in antwort["nachfrage"]
        assert bruecke.eintrag_detail("d999") == {"ok": False, "meldung": "Dieses Dokument wartet nicht mehr."}
        assert bruecke.eingang_stand()["eintraege"][0]["id"] == zweite


class TestHinweise:
    def test_neue_frist_wird_gemeldet(self, u):
        gemeldet: list[str] = []
        u.e._bei_frist = lambda titel, text: gemeldet.append(f"{titel}: {text}")
        u.datei("a.pdf")
        u.antworten["a.pdf"] = {"hat_frist": True, "frist_datum": SPAETER, "frist_art": "Zahlungsfrist"}
        ids = u.starte()

        assert u.e.frist_hinweis["nummer"] == 1 and u.e.frist_hinweis["id"] == ids["a.pdf"]
        assert len(gemeldet) == 1 and "Zahlungsfrist" in gemeldet[0]

    def test_abgelaufene_frist_und_ohne_frist_bleiben_still(self, u):
        u.datei("a.pdf")
        u.datei("b.pdf")
        u.antworten["a.pdf"] = {"hat_frist": True, "frist_datum": "2020-01-01"}
        u.starte()

        assert u.e.frist_hinweis["nummer"] == 0

    def test_foto_bearbeiten_ohne_neue_analyse(self, u):
        pfad = u.eingang / "foto.png"
        Image.new("RGB", (80, 40), "white").save(pfad)
        kennung = u.starte()["foto.png"]
        assert u.e.detail(kennung)["bearbeitbar"] is True and u.e.datei_pfad(kennung) == pfad

        u.e.tausche_datei(kennung, lambda p: Image.new("RGB", (40, 80), "black").save(p))
        u.e._neue_datei(pfad)  # der Watch-Folder meldet die geänderte Datei

        assert u.warte() == {"foto.png": kennung} and u.kurz("foto.png")["status"] == "pruefen"
        u.e.ablegen(kennung, _felder(u, kennung), [])
        assert u.db.alle_dokumente()[0].absender == "Amt foto"

    @pytest.mark.parametrize("nutzen", [True, False])
    def test_frage_zum_vorhandenen_modell(self, u, nutzen):
        ergebnis: list[bool] = []
        t = threading.Thread(target=lambda: ergebnis.append(u.e._frage_vorhandenes_modell("m:1", threading.Event())))
        t.start()
        ende = time.time() + 5
        while u.e.frage is None:
            assert time.time() < ende
            time.sleep(0.01)
        assert u.e.frage == {"modell": "m:1"}

        u.e.frage_beantworten(nutzen)
        t.join(5)

        assert ergebnis == [nutzen] and u.e.frage is None
        with pytest.raises(EingangFehler):
            u.e.frage_beantworten(True)

    def test_frage_endet_beim_anhalten(self, u):
        ende = threading.Event()
        ende.set()

        assert u.e._frage_vorhandenes_modell("m:1", ende) is True and u.e.frage is None
