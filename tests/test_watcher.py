"""Ohne echte Dateiereignisse, damit nichts vom Timing abhängt."""
from __future__ import annotations

from pathlib import Path

from watcher import EingangsordnerWatcher, NeueDatei, _ist_relevante_datei


class TestIstRelevanteDatei:
    def test_unterstuetzte_typen(self):
        for suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif", ".pdf"):
            assert _ist_relevante_datei(Path(f"brief{suffix}"))

    def test_grossschreibung_wird_ignoriert(self):
        assert _ist_relevante_datei(Path("BRIEF.JPG"))

    def test_nicht_unterstuetzter_typ(self):
        assert not _ist_relevante_datei(Path("brief.txt"))
        assert not _ist_relevante_datei(Path("brief.docx"))

    def test_versteckte_datei_wird_ignoriert(self):
        assert not _ist_relevante_datei(Path(".DS_Store"))
        assert not _ist_relevante_datei(Path(".hidden.jpg"))


class TestGruppierungsvorschlag:
    def _watcher(self, tmp_path) -> EingangsordnerWatcher:
        return EingangsordnerWatcher(tmp_path, on_new_file=lambda p: None)

    def test_unbekannte_datei_gibt_nur_sich_selbst(self, tmp_path):
        w = self._watcher(tmp_path)
        pfad = tmp_path / "einzeln.jpg"
        assert w.gruppierungsvorschlag(pfad) == [pfad]

    def test_zeitlich_nahe_dateien_werden_gruppiert(self, tmp_path):
        w = self._watcher(tmp_path)
        p1, p2 = tmp_path / "seite1.jpg", tmp_path / "seite2.jpg"
        w._kuerzlich_erkannt = [
            NeueDatei(pfad=p1, erkannt_am=1000.0),
            NeueDatei(pfad=p2, erkannt_am=1010.0),  # 10s später, innerhalb des Fensters
        ]
        vorschlag = w.gruppierungsvorschlag(p1)
        assert set(vorschlag) == {p1, p2}

    def test_zeitlich_weit_entfernte_dateien_werden_nicht_gruppiert(self, tmp_path):
        w = self._watcher(tmp_path)
        p1, p2 = tmp_path / "alt.jpg", tmp_path / "neu.jpg"
        w._kuerzlich_erkannt = [
            NeueDatei(pfad=p1, erkannt_am=1000.0),
            NeueDatei(pfad=p2, erkannt_am=5000.0),  # weit außerhalb des 60s-Fensters
        ]
        vorschlag = w.gruppierungsvorschlag(p1)
        assert vorschlag == [p1]

    def test_vorschlag_ist_alphabetisch_sortiert(self, tmp_path):
        w = self._watcher(tmp_path)
        p_z, p_a = tmp_path / "z_seite.jpg", tmp_path / "a_seite.jpg"
        w._kuerzlich_erkannt = [
            NeueDatei(pfad=p_z, erkannt_am=1000.0),
            NeueDatei(pfad=p_a, erkannt_am=1005.0),
        ]
        vorschlag = w.gruppierungsvorschlag(p_z)
        assert vorschlag == [p_a, p_z]


class TestBestehendeDateien:
    def test_ordner_existiert_nicht(self, tmp_path):
        w = EingangsordnerWatcher(tmp_path / "existiert_nicht", on_new_file=lambda p: None)
        assert w.bestehende_dateien() == []

    def test_findet_nur_relevante_dateien_sortiert(self, tmp_path):
        (tmp_path / "b.jpg").write_bytes(b"x")
        (tmp_path / "a.png").write_bytes(b"x")
        (tmp_path / "ignoriert.txt").write_bytes(b"x")

        w = EingangsordnerWatcher(tmp_path, on_new_file=lambda p: None)
        gefunden = w.bestehende_dateien()

        assert [p.name for p in gefunden] == ["a.png", "b.jpg"]

    def test_start_wirft_bei_fehlendem_ordner(self, tmp_path):
        import pytest

        w = EingangsordnerWatcher(tmp_path / "existiert_nicht", on_new_file=lambda p: None)
        with pytest.raises(NotADirectoryError):
            w.start()
