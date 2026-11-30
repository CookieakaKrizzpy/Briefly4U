"""Die Test-PDFs haben eine Textebene, alle Inhalte sind erfunden."""
from __future__ import annotations

import time

import pymupdf
import pytest

import pdf_aufteilen as pa
from watcher import EingangsordnerWatcher

FUELLTEXT = " Dies ist erfundener Brieftext fuer den Test."


def _pdf(pfad, seiten: list[str]):
    """Ein PDF mit je einer Seite pro Text; "" ergibt eine leere weiße Seite."""
    dokument = pymupdf.open()
    for text in seiten:
        seite = dokument.new_page()
        if text:
            seite.insert_textbox(pymupdf.Rect(50, 50, 545, 790), text, fontsize=11)
    dokument.save(pfad)
    dokument.close()
    return pfad


def _texte(pfad) -> list[str]:
    with pymupdf.open(pfad) as dokument:
        return [" ".join(seite.get_text().split()) for seite in dokument]


def _bewerte(*texte: str) -> list[pa.Vorschlag]:
    return pa.bewerte([pa.Seite(i, t, leer=t is None) for i, t in enumerate(texte, start=1)])


def _gruppen(*texte: str) -> list[list[int]]:
    return pa.gruppen_aus_vorschlag(_bewerte(*texte))


ERSTE = "Stadtwerke Beispiel Sehr geehrte Frau Muster," + FUELLTEXT


class TestRegeln:
    def test_seite_von_haelt_zusammen_und_trennt(self):
        assert _gruppen(
            "Rechnung Seite 1 von 2" + FUELLTEXT, "Seite 2 von 2" + FUELLTEXT, "Seite 1 von 1" + FUELLTEXT
        ) == [[1, 2], [3]]

    def test_seitenzahl_mit_strichen_am_anfang_ist_folgeseite(self):
        assert _gruppen(ERSTE, "- 2 - Rechtsfolgen" + FUELLTEXT, "- 3 - Weiteres" + FUELLTEXT) == [[1, 2, 3]]

    def test_ziffern_in_formularnummern_sind_keine_seitenzahl(self):
        v = _bewerte(ERSTE, "Form 0815-5-1-1 Guten Tag," + FUELLTEXT)
        assert v[1].beginnt_neu

    def test_neue_anrede_oder_titel_beginnt_neuen_brief(self):
        assert _gruppen(ERSTE, "Amt Beispiel Guten Tag," + FUELLTEXT, "MITTEILUNG vom 01.02." + FUELLTEXT) == [
            [1], [2], [3]
        ]

    def test_antwortbogen_gehoert_zum_vorigen_brief(self):
        assert _gruppen(ERSTE, "Antwortschreiben Blatt 1 Name, Anschrift" + FUELLTEXT) == [[1, 2]]

    def test_zahlschein_gehoert_zum_vorigen_brief(self):
        assert _gruppen(ERSTE, "SEPA-Überweisung/Zahlschein Betrag Empfänger" + FUELLTEXT) == [[1, 2]]

    def test_gleiche_vorgangsnummer_haelt_zusammen_aber_unsicher(self):
        v = _bewerte("Aktenzeichen 123456789" + FUELLTEXT, "Aufstellung zu 123456789" + FUELLTEXT)
        assert not v[1].beginnt_neu and v[1].sicherheit == pa.UNSICHER

    def test_ohne_hinweis_neu_und_als_unsicher_markiert(self):
        v = _bewerte(ERSTE, "Formular ohne Merkmale" + FUELLTEXT)
        assert v[1].beginnt_neu and v[1].sicherheit == pa.UNSICHER

    def test_seite_ohne_erkannten_text_ist_unsicher_und_nicht_leer(self):
        v = pa.bewerte([pa.Seite(1, ERSTE), pa.Seite(2, "")])
        assert not v[1].leer and v[1].sicherheit == pa.UNSICHER

    def test_leere_seite_wird_ausgelassen_und_trennt_nicht(self):
        v = _bewerte("Seite 1 von 2" + FUELLTEXT, None, "Seite 2 von 2" + FUELLTEXT)
        assert v[1].leer
        assert pa.gruppen_aus_vorschlag(v) == [[1, 3]]


class TestGruppen:
    def test_erste_genommene_seite_beginnt_immer_einen_brief(self):
        assert pa.gruppen([(1, False, False), (2, False, False)]) == [[1, 2]]

    def test_briefanfang_auf_ausgelassener_seite_gilt_fuer_die_naechste(self):
        assert pa.gruppen([(1, True, False), (2, True, True), (3, False, False)]) == [[1], [3]]

    def test_alles_ausgelassen(self):
        assert pa.gruppen([(1, True, True)]) == []


class TestLesen:
    def test_textebene_und_leere_seite(self, tmp_path):
        seiten = pa.lese_seiten(_pdf(tmp_path / "a.pdf", [ERSTE, ""]))

        assert "Sehr geehrte Frau Muster" in seiten[0].text and not seiten[0].leer
        assert seiten[1].leer

    def test_kaputte_datei(self, tmp_path):
        kaputt = tmp_path / "kaputt.pdf"
        kaputt.write_bytes(b"kein pdf")

        assert pa.seitenzahl(kaputt) == 0
        with pytest.raises(pa.AufteilFehler):
            pa.lese_seiten(kaputt)

    def test_eingescannte_seiten_per_texterkennung(self, tmp_path):
        import volltext

        if not volltext.ocr_verfuegbar():
            pytest.skip("Keine deutsche Windows-Texterkennung vorhanden")
        vorlage = pymupdf.open(_pdf(tmp_path / "text.pdf", [ERSTE, "Guten Tag Herr Beispiel," + FUELLTEXT]))
        scan = pymupdf.open()
        for seite in vorlage:
            bild = seite.get_pixmap(dpi=150)
            scan.new_page().insert_image(pymupdf.Rect(0, 0, 595, 842), pixmap=bild)
        scan.save(tmp_path / "scan.pdf")

        vorschlaege = pa.vorschlag_fuer(tmp_path / "scan.pdf")

        assert pa.gruppen_aus_vorschlag(vorschlaege) == [[1], [2]]


class TestTeilen:
    def test_teile_enthalten_die_richtigen_seiten_original_bleibt_erhalten(self, tmp_path):
        original = _pdf(tmp_path / "Stapel.pdf", ["Eins" + FUELLTEXT, "Zwei" + FUELLTEXT, "Drei" + FUELLTEXT])
        inhalt = original.read_bytes()

        teile = pa.teile(original, [[1, 3], [2]], tmp_path, original_ablegen=True)

        assert [t.name for t in teile] == ["Stapel_Brief-01.pdf", "Stapel_Brief-02.pdf"]
        assert [t.split()[0] for t in _texte(teile[0])] == ["Eins", "Drei"]
        assert [t.split()[0] for t in _texte(teile[1])] == ["Zwei"]
        assert not original.exists()
        assert (tmp_path / pa.ORIGINAL_UNTERORDNER / "Stapel.pdf").read_bytes() == inhalt
        assert sorted(p.name for p in tmp_path.iterdir()) == [
            pa.ORIGINAL_UNTERORDNER, "Stapel_Brief-01.pdf", "Stapel_Brief-02.pdf"
        ]

    def test_ueberschreibt_nichts(self, tmp_path):
        (tmp_path / "Stapel_Brief-01.pdf").write_bytes(b"alt")
        original = _pdf(tmp_path / "Stapel.pdf", ["Eins" + FUELLTEXT, "Zwei" + FUELLTEXT])

        teile = pa.teile(original, [[1], [2]], tmp_path)

        assert (tmp_path / "Stapel_Brief-01.pdf").read_bytes() == b"alt"
        assert teile[0].name != "Stapel_Brief-01.pdf" and pa.ist_aufgeteilter_brief(teile[0])
        assert original.exists()

    @pytest.mark.parametrize("auswahl", [[], [[1], [9]], [[1], []]])
    def test_fehler_hinterlaesst_nichts_halbes(self, tmp_path, auswahl):
        original = _pdf(tmp_path / "Stapel.pdf", ["Eins" + FUELLTEXT, "Zwei" + FUELLTEXT])

        with pytest.raises(pa.AufteilFehler):
            pa.teile(original, auswahl, tmp_path, original_ablegen=True)

        assert [p.name for p in tmp_path.iterdir()] == ["Stapel.pdf"]

    def test_namen_erkennen(self):
        assert pa.ist_aufgeteilter_brief("x/Stapel_Brief-07.pdf")
        assert pa.ist_aufgeteilter_brief("Stapel_Brief-07_2.pdf")
        assert not pa.ist_aufgeteilter_brief("Brief-07 vom Amt.pdf")
        assert not pa.ist_aufgeteilter_brief("Stapel_Brief-07.jpg")


class TestWatchFolder:
    def test_meldet_die_einzelbriefe_aber_nicht_das_abgelegte_original(self, tmp_path):
        eingang = tmp_path / "eingang"
        eingang.mkdir()
        original = _pdf(tmp_path / "Stapel.pdf", ["Eins" + FUELLTEXT, "Zwei" + FUELLTEXT])
        gemeldet: list = []
        watcher = EingangsordnerWatcher(eingang, on_new_file=gemeldet.append)
        watcher.start()
        try:
            original.replace(eingang / "Stapel.pdf")
            _warte(lambda: len(gemeldet) == 1)
            teile = pa.teile(eingang / "Stapel.pdf", [[1], [2]], eingang, original_ablegen=True)
            _warte(lambda: len(gemeldet) >= 3)
            time.sleep(3)  # Nachzügler (Original, Zwischenordner) würden sich jetzt melden
        finally:
            watcher.stop()

        assert sorted(p.name for p in gemeldet[1:]) == [t.name for t in teile]

    def test_einzelbriefe_werden_nie_zusammengefasst(self, tmp_path):
        watcher = EingangsordnerWatcher(tmp_path, on_new_file=lambda _p: None)
        a, b, foto = tmp_path / "S_Brief-01.pdf", tmp_path / "S_Brief-02.pdf", tmp_path / "foto.jpg"
        for pfad in (a, b, foto):
            watcher._on_stable_file(pfad)

        assert watcher.gruppierungsvorschlag(a) == [a]
        assert watcher.gruppierungsvorschlag(foto) == [foto]


def _warte(bedingung, sekunden: float = 20.0) -> None:
    ende = time.time() + sekunden
    while not bedingung():
        assert time.time() < ende, "Zeitüberschreitung"
        time.sleep(0.2)
