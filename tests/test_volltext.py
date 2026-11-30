"""Tests für die Volltextsuche (database.py und volltext.py)."""
from __future__ import annotations

import threading
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

import database as database_modul
import volltext


@pytest.fixture
def db(tmp_path):
    return database_modul.Database(tmp_path / "vt.db")


def _dok(db, name="a.jpg", pfad=None):
    return db.add_dokument([name], pfad or f"Z/{name}", {"absender": "A", "betreff": name}, "ollama")


class TestSuche:
    def test_findet_wort_und_wortanfang(self, db):
        i = _dok(db)
        db.speichere_dokument_text(i, "Bitte beachten Sie die Widerspruchsfrist bis 15.03.2026", "ocr")

        assert [d for d, _ in db.suche_volltext("widerspruchsfrist")] == [i]
        assert [d for d, _ in db.suche_volltext("widerspruch")] == [i]  # Wortanfang
        assert db.suche_volltext("spruchsfrist") == []  # nicht mitten im Wort

    def test_alle_suchwoerter_muessen_vorkommen(self, db):
        a, b = _dok(db, "a.jpg"), _dok(db, "b.jpg")
        db.speichere_dokument_text(a, "Mahnung Strom Rechnung", "ocr")
        db.speichere_dokument_text(b, "Mahnung Wasser", "ocr")

        assert [d for d, _ in db.suche_volltext("mahnung strom")] == [a]
        assert sorted(d for d, _ in db.suche_volltext("mahnung")) == [a, b]

    def test_umlaute_und_alternativschreibweisen(self, db):
        i = _dok(db)
        db.speichere_dokument_text(i, "Überweisung für Müller & Söhne, Straße 5, Größe", "ocr")

        for anfrage in ("überweisung", "ueberweisung", "uberweisung", "muller", "mueller", "soehne",
                        "strasse", "straße", "groesse", "grosse"):
            assert [d for d, _ in db.suche_volltext(anfrage)] == [i], anfrage

    def test_ausschnitt_markiert_den_treffer(self, db):
        i = _dok(db)
        db.speichere_dokument_text(i, "Hier steht ganz viel Text und mittendrin die Kündigungsfrist, dann noch mehr.", "ocr")

        _, ausschnitt = db.suche_volltext("kündigungsfrist")[0]

        assert "[Kündigungsfrist]" in ausschnitt

    def test_ohne_treffer_und_leere_anfrage(self, db):
        i = _dok(db)
        db.speichere_dokument_text(i, "irgendein Text", "ocr")

        assert db.suche_volltext("nichtvorhanden") == []
        assert db.suche_volltext("   ") == []
        assert db.suche_volltext("!!! ???") == []

    @pytest.mark.parametrize("boese", ['"; DROP TABLE dokumente; --', "a* OR b", "NEAR(", "text:foo", '" OR 1=1 --', "'"])
    def test_sonderzeichen_sind_wirkungslos_und_werfen_nicht(self, db, boese):
        i = _dok(db)
        db.speichere_dokument_text(i, "normaler Text", "ocr")

        db.suche_volltext(boese)  # darf nicht werfen

        assert len(db.alle_dokumente()) == 1

    def test_geloeschtes_dokument_verschwindet_aus_dem_index(self, db):
        i = _dok(db)
        db.speichere_dokument_text(i, "Widerspruchsfrist", "ocr")

        db.delete_dokument(i)

        assert db.suche_volltext("widerspruchsfrist") == []
        assert db.dokument_text(i) is None

    def test_neuer_text_ersetzt_den_alten_auch_im_index(self, db):
        i = _dok(db)
        db.speichere_dokument_text(i, "alterbegriff", "ocr")
        db.speichere_dokument_text(i, "neuerbegriff", "ocr")

        assert db.suche_volltext("alterbegriff") == []
        assert [d for d, _ in db.suche_volltext("neuerbegriff")] == [i]

    def test_fallback_ohne_fts5(self, db):
        i = _dok(db)
        db.speichere_dokument_text(i, "Hier steht die Widerspruchsfrist drin", "ocr")
        db.fts_verfuegbar = False

        treffer = db.suche_volltext("widerspruch frist")

        assert [d for d, _ in treffer] == [i] and "Widerspruchsfrist" in treffer[0][1]

    def test_schreibvarianten(self):
        v = database_modul._schreibvarianten("Straße")
        assert "straße" in v
        assert {"strasse", "straße"} & database_modul._schreibvarianten("strasse")
        assert "uebergang" in database_modul._schreibvarianten("uebergang") and "ubergang" in database_modul._schreibvarianten("uebergang")
        assert '"' not in "".join(database_modul._schreibvarianten('a"b'))


class TestVerwaltung:
    def test_dokumente_ohne_text_und_zaehler(self, db):
        a, b, c = _dok(db, "a.jpg"), _dok(db, "b.jpg"), _dok(db, "c.jpg")
        db.speichere_dokument_text(a, "Text", "ocr")
        db.speichere_dokument_text(b, "", "leer")  # versucht, nichts erkannt

        assert [d.id for d in db.dokumente_ohne_text()] == [c]
        assert db.anzahl_dokumente_mit_text() == 1

    def test_alle_texte_loeschen_entfernt_auch_die_suche(self, db):
        i = _dok(db)
        db.speichere_dokument_text(i, "Widerspruchsfrist", "ocr")

        db.loesche_alle_dokument_texte()

        assert db.suche_volltext("widerspruchsfrist") == []
        assert [d.id for d in db.dokumente_ohne_text()] == [i]

    def test_alte_datenbank_ohne_volltext_tabellen_wird_migriert(self, tmp_path):
        import sqlite3

        pfad = tmp_path / "alt.db"
        conn = sqlite3.connect(pfad)
        conn.executescript(
            """CREATE TABLE dokumente (id INTEGER PRIMARY KEY AUTOINCREMENT, quelldateien TEXT NOT NULL,
                zielpfad TEXT NOT NULL, absender TEXT, empfaenger TEXT, datum TEXT, betreff TEXT, kategorie TEXT,
                kurzzusammenfassung TEXT, konfidenz REAL, provider TEXT, datei_hash TEXT, erstellt_am TEXT NOT NULL);
               CREATE TABLE fristen (id INTEGER PRIMARY KEY AUTOINCREMENT, dokument_id INTEGER, dateipfad TEXT NOT NULL,
                absender TEXT, frist_datum TEXT NOT NULL, frist_art TEXT, erledigt INTEGER NOT NULL DEFAULT 0,
                erinnerung_gesendet_am TEXT, erstellt_am TEXT NOT NULL);
               INSERT INTO dokumente (quelldateien, zielpfad, erstellt_am) VALUES ('["x"]', 'Z/x.jpg', '2026-01-01T00:00:00');"""
        )
        conn.commit()
        conn.close()

        neu = database_modul.Database(pfad)

        assert [d.id for d in neu.dokumente_ohne_text()] == [1]


# --- Texterfassung ---------------------------------------------------------

def _schrift():
    try:
        return ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 30)
    except OSError:
        return ImageFont.load_default(size=30)


def _seite_mit_text(zeilen: list[str]) -> Image.Image:
    img = Image.new("RGB", (1100, 120 + 60 * len(zeilen)), "white")
    d = ImageDraw.Draw(img)
    for i, zeile in enumerate(zeilen):
        d.text((40, 40 + i * 60), zeile, fill="black", font=_schrift())
    return img


braucht_ocr = pytest.mark.skipif(not volltext.ocr_verfuegbar(), reason="keine Windows-Texterkennung")


class TestPdf:
    def _pdf_mit_text(self, pfad: Path, text: str):
        import pymupdf

        doc = pymupdf.open()
        seite = doc.new_page()
        seite.insert_text((72, 100), text, fontsize=12)
        doc.save(pfad)
        doc.close()

    def test_textebene_wird_direkt_gelesen(self, tmp_path):
        pdf = tmp_path / "brief.pdf"
        self._pdf_mit_text(pdf, "Rechnung Nummer 12345 der Stadtwerke Musterstadt")

        text, quelle = volltext.text_aus_pdf(pdf)

        assert "Stadtwerke" in text and quelle == "pdf-text"

    @braucht_ocr
    def test_gescanntes_pdf_wird_per_ocr_gelesen(self, tmp_path):
        import pymupdf

        png = tmp_path / "s.png"
        _seite_mit_text(["Versicherungsverbund Nord", "Widerspruchsfrist beachten"]).save(png)
        doc = pymupdf.open()
        seite = doc.new_page(width=800, height=600)
        seite.insert_image(seite.rect, filename=str(png))
        pdf = tmp_path / "scan.pdf"
        doc.save(pdf)
        doc.close()

        text, quelle = volltext.text_aus_pdf(pdf)

        assert "versicherungsverbund" in text.lower() and quelle == "ocr"

    def test_gescanntes_pdf_ohne_ocr_meldet_nicht_verfuegbar(self, tmp_path, monkeypatch):
        import pymupdf

        monkeypatch.setattr(volltext, "ocr_verfuegbar", lambda: False)
        doc = pymupdf.open()
        doc.new_page()  # leere Seite = keine Textebene
        pdf = tmp_path / "leer.pdf"
        doc.save(pdf)
        doc.close()

        assert volltext.text_aus_pdf(pdf) == ("", "leer") or volltext.text_aus_pdf(pdf)[1] in ("leer", "ocr-nicht-verfuegbar")


class TestBild:
    @braucht_ocr
    def test_foto_text_wird_erkannt_mit_umlauten(self, tmp_path):
        jpg = tmp_path / "brief.jpg"
        _seite_mit_text(["Muster Versicherungsverbund Nord", "Überweisung für Müller, Straße 5"]).save(jpg, quality=90)

        text, quelle = volltext.erfasse_text([jpg])

        assert quelle == "ocr"
        assert "versicherungsverbund" in text.lower() and "überweisung" in text.lower()

    @braucht_ocr
    def test_ocr_laeuft_auch_in_einem_hintergrundthread(self, tmp_path):
        jpg = tmp_path / "brief.jpg"
        _seite_mit_text(["Kündigungsfrist beachten"]).save(jpg)
        ergebnis = []

        t = threading.Thread(target=lambda: ergebnis.append(volltext.erfasse_text([jpg])))
        t.start()
        t.join(timeout=60)

        assert ergebnis and "frist" in ergebnis[0][0].lower()

    def test_ohne_ocr_wird_das_nicht_als_leer_gespeichert(self, tmp_path, monkeypatch):
        monkeypatch.setattr(volltext, "ocr_verfuegbar", lambda: False)
        jpg = tmp_path / "x.jpg"
        _seite_mit_text(["Text"]).save(jpg)

        assert volltext.erfasse_text([jpg]) == ("", "ocr-nicht-verfuegbar")

    def test_leeres_bild_ergibt_leer(self, tmp_path, monkeypatch):
        monkeypatch.setattr(volltext, "ocr_verfuegbar", lambda: True)
        monkeypatch.setattr(volltext, "ocr_bild", lambda img: "   ")
        jpg = tmp_path / "x.jpg"
        Image.new("RGB", (50, 50), "white").save(jpg)

        assert volltext.erfasse_text([jpg]) == ("", "leer")

    def test_mehrseitiges_dokument_fuegt_alle_seiten_zusammen(self, tmp_path, monkeypatch):
        monkeypatch.setattr(volltext, "ocr_verfuegbar", lambda: True)
        texte = iter(["Seite eins", "Seite zwei"])
        monkeypatch.setattr(volltext, "ocr_bild", lambda img: next(texte))
        p1, p2 = tmp_path / "a.jpg", tmp_path / "b.jpg"
        for p in (p1, p2):
            Image.new("RGB", (50, 50), "white").save(p)

        text, quelle = volltext.erfasse_text([p1, p2])

        assert "Seite eins" in text and "Seite zwei" in text and quelle == "ocr"

    def test_nicht_unterstuetzte_dateien_werden_uebersprungen(self, tmp_path):
        txt = tmp_path / "notiz.txt"
        txt.write_text("hallo")
        assert volltext.erfasse_text([txt]) == ("", "leer")

    def test_bereinigen_normalisiert_leerraum_und_kuerzt(self):
        assert volltext._bereinigen("  a   b \n\n\n c\t\td ") == "a b\nc d"
        assert len(volltext._bereinigen("x" * (volltext.MAX_TEXT_ZEICHEN + 50))) == volltext.MAX_TEXT_ZEICHEN


class TestIndexierer:
    def _dateien(self, db, tmp_path, n):
        ids = []
        for i in range(n):
            p = tmp_path / f"d{i}.jpg"
            Image.new("RGB", (20, 20), "white").save(p)
            ids.append(_dok(db, p.name, str(p)))
        return ids

    def test_erfasst_alle_fehlenden_und_merkt_sich_leere(self, db, tmp_path, monkeypatch):
        ids = self._dateien(db, tmp_path, 3)
        antworten = {"d0.jpg": ("Mahnung Strom", "ocr"), "d1.jpg": ("", "leer"), "d2.jpg": ("Bescheid", "ocr")}
        monkeypatch.setattr(volltext, "erfasse_text", lambda pfade: antworten[pfade[0].name])

        n = volltext.indexiere_fehlende(db)

        assert n == 3 and db.dokumente_ohne_text() == []
        assert [d for d, _ in db.suche_volltext("mahnung")] == [ids[0]]
        assert db.dokument_text(ids[1]) == ""

    def test_schon_erfasste_werden_nicht_erneut_gelesen(self, db, tmp_path, monkeypatch):
        ids = self._dateien(db, tmp_path, 2)
        db.speichere_dokument_text(ids[0], "vorhanden", "ocr")
        gelesen = []
        monkeypatch.setattr(volltext, "erfasse_text", lambda p: gelesen.append(p[0].name) or ("x", "ocr"))

        volltext.indexiere_fehlende(db)

        assert gelesen == ["d1.jpg"]

    def test_dokument_ohne_datei_bleibt_offen(self, db, tmp_path, monkeypatch):
        self._dateien(db, tmp_path, 1)
        _dok(db, "weg.jpg", str(tmp_path / "gibt-es-nicht.jpg"))
        monkeypatch.setattr(volltext, "erfasse_text", lambda p: ("Text", "ocr"))

        assert volltext.indexiere_fehlende(db) == 1
        assert [d.betreff for d in db.dokumente_ohne_text()] == ["weg.jpg"]

    def test_ein_fehlerhaftes_dokument_haelt_die_uebrigen_nicht_auf(self, db, tmp_path, monkeypatch):
        self._dateien(db, tmp_path, 3)

        def erfasse(pfade):
            if pfade[0].name == "d1.jpg":
                raise RuntimeError("kaputte Datei")
            return "Text", "ocr"

        monkeypatch.setattr(volltext, "erfasse_text", erfasse)

        assert volltext.indexiere_fehlende(db) == 2
        assert [d.betreff for d in db.dokumente_ohne_text()] == ["d1.jpg"]

    def test_ohne_ocr_bricht_ab_ohne_etwas_als_leer_zu_speichern(self, db, tmp_path, monkeypatch):
        self._dateien(db, tmp_path, 2)
        monkeypatch.setattr(volltext, "erfasse_text", lambda p: ("", "ocr-nicht-verfuegbar"))

        assert volltext.indexiere_fehlende(db) == 0
        assert len(db.dokumente_ohne_text()) == 2  # beim nächsten Mal erneut versuchen

    def test_abbrechen_stoppt_zwischen_dokumenten(self, db, tmp_path, monkeypatch):
        self._dateien(db, tmp_path, 5)
        stopp = threading.Event()

        def erfasse(pfade):
            stopp.set()  # nach dem ersten Dokument abbrechen
            return "Text", "ocr"

        monkeypatch.setattr(volltext, "erfasse_text", erfasse)

        assert volltext.indexiere_fehlende(db, abbrechen=stopp) == 1

    def test_fortschritt_wird_gemeldet(self, db, tmp_path, monkeypatch):
        self._dateien(db, tmp_path, 3)
        monkeypatch.setattr(volltext, "erfasse_text", lambda p: ("Text", "ocr"))
        stand = []

        volltext.indexiere_fehlende(db, fortschritt=lambda i, n: stand.append((i, n)))

        assert stand[0] == (0, 3) and stand[-1] == (3, 3)

    def test_zwischenzeitlich_geloeschtes_dokument_ist_kein_fehler(self, db, tmp_path, monkeypatch):
        ids = self._dateien(db, tmp_path, 2)

        def erfasse(pfade):
            db.delete_dokument(ids[1])  # wird währenddessen gelöscht
            return "Text", "ocr"

        monkeypatch.setattr(volltext, "erfasse_text", erfasse)

        volltext.indexiere_fehlende(db)  # darf nicht werfen

        assert [d.id for d in db.alle_dokumente()] == [ids[0]]
