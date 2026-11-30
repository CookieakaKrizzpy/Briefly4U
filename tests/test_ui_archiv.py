"""Archiv (ui_archiv.py) mit echten Dateien und Datenbank,
Papierkorb und Kalender ersetzt."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

import ui_archiv
import ui_fenster
from database import Database
from storage import StorageError, dateigruppe_ablegen
from ui_archiv import Archiv, UmbenennenFragen
from ui_daten import UiFehler

SPAETER = (date.today() + timedelta(days=30)).isoformat()


class Umgebung:
    def __init__(self, ordner: Path) -> None:
        self.ordner = ordner
        self.eingang, self.ziel = ordner / "Eingang", ordner / "Archiv"
        self.eingang.mkdir()
        self.ziel.mkdir()
        (ordner / "settings.json").write_text(
            json.dumps({"eingangsordner": str(self.eingang), "zielordner": str(self.ziel)}), encoding="utf-8"
        )
        self.db = Database()
        self.gesichert = 0
        self.zurueck: list[int] = []
        self.papierkorb: list[Path] = []
        self.a = Archiv(self.db, sichern=self._sichern, zuruecklegen=self.zurueck.append, papierkorb=self._wegwerfen)

    def _sichern(self) -> None:
        self.gesichert += 1

    def _wegwerfen(self, pfade) -> None:
        self.papierkorb += pfade
        for p in pfade:
            p.unlink()

    def ablegen(self, seiten: int = 1, frist: bool = False, endung: str = ".jpg", **daten) -> int:
        extraktion = {"absender": "Amt Beispiel", "betreff": "Bescheid", "datum": "2026-03-04", "kategorie": "Behoerde", **daten}
        if frist:
            extraktion.update(hat_frist=True, frist_datum=SPAETER, frist_art="Zahlungsfrist")
        quellen = []
        for i in range(seiten):
            quelle = self.eingang / f"scan{len(list(self.ziel.rglob('*')))}_{i}{endung}"
            if endung == ".jpg":
                Image.new("RGB", (60, 80), "white").save(quelle)
            else:
                quelle.write_bytes(b"x")
            quellen.append(quelle)
        ziele = dateigruppe_ablegen(quellen, self.ziel, extraktion)
        return self.db.add_dokument([str(q) for q in quellen], str(ziele[0]), extraktion, provider="ollama")

    def pfad(self, nummer: int) -> Path:
        return Path(self.db.get_dokument(nummer).zielpfad)

    def felder(self, nummer: int, **aenderungen) -> dict:
        return {**self.a.detail(nummer)["felder"], **aenderungen}


@pytest.fixture
def u(isolierte_umgebung, monkeypatch):
    monkeypatch.setattr(ui_archiv.kalender_sync, "frist_synchronisieren", lambda *_: None)
    monkeypatch.setattr(ui_archiv.kalender_sync, "frist_entfernen", lambda *_: None)
    return Umgebung(isolierte_umgebung)


class TestAnzeigen:
    def test_liste_ohne_pfade(self, u):
        erste = u.ablegen(frist=True)
        zweite = u.ablegen(seiten=2, datum=None, betreff="Ohne Datum")
        u.pfad(erste).unlink()

        daten = u.a.liste()
        nach_id = {d["id"]: d for d in daten["dokumente"]}

        assert nach_id[erste]["fristen"] == 1 and not nach_id[erste]["datei"]
        assert nach_id[zweite]["dateien"] == 2 and nach_id[zweite]["datum"] == "" and nach_id[zweite]["jahr"] == "Unbekanntes_Jahr"
        assert nach_id[zweite]["ordner"] == "Amt Beispiel"
        assert str(u.ordner) not in json.dumps(daten) and str(u.ordner) not in json.dumps(u.a.detail(zweite))

    def test_volltextsuche(self, u, monkeypatch):
        nummer = u.ablegen()
        u.db.speichere_dokument_text(nummer, "Der Zählerstand beträgt viel", "ocr")

        assert "Zählerstand" in u.a.suche("zaehler")[str(nummer)]
        assert u.a.suche("   ") == {}
        monkeypatch.setattr(ui_archiv, "should_erfasse_volltext", lambda: False)
        assert u.a.suche("zaehler") == {}

    def test_seiten_und_vorschau(self, u):
        bilder = u.ablegen(seiten=2)
        pdf = u.ablegen(endung=".pdf", betreff="PDF")
        dokument = pymupdf.open()
        for _ in range(3):
            dokument.new_page()
        dokument.save(u.pfad(pdf))
        dokument.close()

        assert u.a.detail(bilder)["seiten"] == 2 and u.a.detail(pdf)["seiten"] == 3
        for nummer, seite in ((bilder, 2), (pdf, 3)):
            assert u.a.bild(nummer, seite, 200).startswith("data:image/jpeg;base64,")
        with pytest.raises(UiFehler):
            u.a.bild(pdf, 4, 200)
        with pytest.raises(UiFehler, match="gibt es nicht"):
            u.a.detail(999)

    def test_ordner_oeffnen(self, u):
        nummer = u.ablegen()

        assert u.a.ordner_pfad(nummer) == u.pfad(nummer).parent


class TestSpeichern:
    def test_ohne_namensaenderung_keine_rueckfrage(self, u):
        nummer = u.ablegen()
        alt = u.pfad(nummer)

        ergebnis = u.a.speichern(nummer, u.felder(nummer, kategorie="Bank", kurzzusammenfassung="neu"))

        assert ergebnis == {"umbenannt": False} and u.pfad(nummer) == alt and u.gesichert == 1
        assert u.db.get_dokument(nummer).kategorie == "Bank"

    def test_namensaenderung_fragt_erst_und_aendert_nichts(self, u):
        nummer = u.ablegen()
        alt = u.pfad(nummer)

        with pytest.raises(UmbenennenFragen) as frage:
            u.a.speichern(nummer, u.felder(nummer, absender="Neues Amt"))

        assert "Neues Amt" in frage.value.name and frage.value.ordner == "Neues Amt / 2026"
        assert u.pfad(nummer) == alt and u.gesichert == 0 and u.db.get_dokument(nummer).absender == "Amt Beispiel"

    def test_umbenennen_zieht_fristen_nach(self, u):
        nummer = u.ablegen(frist=True, seiten=2)
        alt = u.pfad(nummer)

        assert u.a.speichern(nummer, u.felder(nummer, absender="Neues Amt"), umbenennen=True) == {"umbenannt": True}

        neu = u.pfad(nummer)
        [frist] = u.db.fristen_fuer_dokument(nummer)
        assert neu.is_file() and not alt.exists() and neu.parent.parent.name == "Neues Amt"
        assert neu.with_name(neu.name.replace("_S1", "_S2")).is_file()
        assert (frist.absender, frist.dateipfad) == ("Neues Amt", str(neu))
        assert not alt.parent.parent.exists()  # kein leerer alter Ordner

    def test_nur_angaben_speichern(self, u):
        nummer = u.ablegen(frist=True)
        alt = u.pfad(nummer)

        u.a.speichern(nummer, u.felder(nummer, absender="Neues Amt"), umbenennen=False)

        assert u.pfad(nummer) == alt and alt.is_file()
        assert u.db.fristen_fuer_dokument(nummer)[0].absender == "Neues Amt"

    def test_von_hand_gewaehltes_jahr_bleibt(self, u):
        nummer = u.ablegen(datum=None, ablage_jahr="2024")

        with pytest.raises(UmbenennenFragen) as frage:
            u.a.speichern(nummer, u.felder(nummer, betreff="Anders"))
        assert frage.value.ordner == "Amt Beispiel / 2024"

    def test_neues_datum_bestimmt_den_ordner(self, u):
        nummer = u.ablegen()

        u.a.speichern(nummer, u.felder(nummer, datum="2025-01-02"), umbenennen=True)

        assert u.pfad(nummer).parent.name == "2025"

    @pytest.mark.parametrize("aenderung, meldung", [({"datum": "2.1.2025"}, "Datum"), ({"absender": "x" * 201}, "zu lang")])
    def test_ungueltige_angaben(self, u, aenderung, meldung):
        nummer = u.ablegen()

        with pytest.raises(UiFehler, match=meldung):
            u.a.speichern(nummer, u.felder(nummer, **aenderung))
        assert u.gesichert == 0

    def test_altes_unlesbares_datum_darf_bleiben(self, u):
        nummer = u.ablegen(datum="Frühjahr")

        u.a.speichern(nummer, u.felder(nummer, kategorie="Bank"))

        assert u.db.get_dokument(nummer).datum == "Frühjahr"


class TestEntfernen:
    def test_datei_behalten(self, u):
        nummer = u.ablegen(frist=True)
        pfad = u.pfad(nummer)

        assert u.a.entfernen(nummer, False) == {"dateien": 0, "dateienFehlen": False}

        assert pfad.is_file() and u.db.alle_dokumente() == [] and u.db.alle_fristen() == [] and u.gesichert == 1

    def test_in_den_papierkorb(self, u):
        nummer = u.ablegen(seiten=2)

        assert u.a.entfernen(nummer, True)["dateien"] == 2

        assert len(u.papierkorb) == 2 and u.db.alle_dokumente() == []

    def test_papierkorb_geht_nicht_dann_bleibt_alles(self, u):
        nummer = u.ablegen()

        def kaputt(_pfade):
            raise StorageError("Kein Papierkorb.")

        u.a._papierkorb = kaputt

        with pytest.raises(UiFehler, match="nicht entfernt"):
            u.a.entfernen(nummer, True)
        assert u.db.get_dokument(nummer) is not None and u.pfad(nummer).is_file()

    def test_fehlende_datei(self, u):
        nummer = u.ablegen()
        u.pfad(nummer).unlink()

        assert u.a.entfernen(nummer, True) == {"dateien": 0, "dateienFehlen": True}
        assert u.papierkorb == []

    def test_zurueck_sichert_vorher(self, u):
        nummer = u.ablegen()

        u.a.zurueck_in_den_eingang(nummer)

        assert u.zurueck == [nummer] and u.gesichert == 1
        with pytest.raises(UiFehler):
            u.a.zurueck_in_den_eingang(999)


class TestOrdner:
    def test_zusammenfuehren(self, u):
        erste = u.ablegen(absender="Amt Nord", frist=True)
        zweite = u.ablegen(absender="Amt Sued", betreff="Anderes")
        assert [o["name"] for o in u.a.ordner()] == ["Amt Nord", "Amt Sued"]

        assert u.a.zusammenfuehren(["Amt Nord", "Amt Sued"], "Amt") == 2

        assert [o["name"] for o in u.a.ordner()] == ["Amt"]
        for nummer in (erste, zweite):
            assert u.pfad(nummer).is_file() and u.db.get_dokument(nummer).absender == "Amt"
        assert u.db.fristen_fuer_dokument(erste)[0].dateipfad == str(u.pfad(erste))

    @pytest.mark.parametrize("namen, neu", [
        ([], "x"), (["gibt es nicht"], "x"), (["..\\.."], "x"), (["Amt Beispiel"], ""), (["Amt Beispiel"], "  ..  "),
        (["Amt Beispiel"], "Amt Beispiel"),
    ])
    def test_ungueltig(self, u, namen, neu):
        nummer = u.ablegen()
        alt = u.pfad(nummer)

        with pytest.raises(UiFehler):
            u.a.zusammenfuehren(namen, neu)
        assert alt.is_file() and u.gesichert == 0

    def test_name_mit_pfadzeichen_bleibt_im_zielordner(self, u):
        nummer = u.ablegen()

        u.a.zusammenfuehren(["Amt Beispiel"], "..\\..\\Oben")

        assert u.pfad(nummer).resolve().is_relative_to(u.ziel.resolve())

    def test_aenderungen_pruefen(self, u):
        gefunden = u.ablegen()
        weg = u.ablegen(absender="Anderes Amt", betreff="Weg")
        (u.ziel / "Amt Beispiel").rename(u.ziel / "Umbenannt")
        u.pfad(weg).unlink()

        ergebnis = u.a.aenderungen_pruefen()

        assert ergebnis["aktualisiert"] == 1 and len(ergebnis["nichtGefunden"]) == 1 and ergebnis["mehrdeutig"] == []
        assert u.pfad(gefunden).is_file() and u.db.get_dokument(gefunden).absender == "Umbenannt"
        assert str(u.ordner) not in json.dumps(ergebnis)


class TestBruecke:
    def test_rueckfrage_und_aktionen(self, u):
        nummer = u.ablegen()
        geoeffnet: list[Path] = []
        bruecke = ui_fenster.Bruecke(None, oeffnen=geoeffnet.append, archiv=u.a)

        felder = bruecke.archiv_detail(str(nummer))["daten"]["felder"]
        antwort = bruecke.archiv_speichern(nummer, {**felder, "betreff": "Neu"})
        assert antwort["ok"] is False and antwort["umbenennen"]["ordner"] == "Amt Beispiel / 2026"
        assert bruecke.archiv_speichern(nummer, {**felder, "betreff": "Neu"}, True) == {"ok": True, "umbenannt": True}
        assert bruecke.archiv_ordner_oeffnen(nummer) == {"ok": True} and geoeffnet == [u.pfad(nummer).parent]
        assert len(bruecke.archiv()["daten"]["dokumente"]) == 1
        assert bruecke.archiv_entfernen(999) == {"ok": False, "meldung": "Dieses Dokument gibt es nicht mehr."}
