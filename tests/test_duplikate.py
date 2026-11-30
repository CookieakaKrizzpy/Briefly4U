"""Synthetische Briefe mit echten Dateien und echtem Vergleich, nur der Papierkorb
ist ersetzt.
"""
from __future__ import annotations

import random
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

import duplikate
import storage
from database import Database


def _schrift() -> ImageFont.ImageFont:
    try:
        return ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 20)
    except OSError:
        return ImageFont.load_default(size=20)


def _brief(seed: int, groesse=(800, 1100)) -> Image.Image:
    rnd = random.Random(seed)
    img = Image.new("RGB", groesse, "white")
    d = ImageDraw.Draw(img)
    schrift = _schrift()
    for zeile in range(30):
        text = " ".join(
            "".join(rnd.choice("abcdefghijklmnoprstuvwz") for _ in range(rnd.randint(3, 9))) for _ in range(6)
        )
        d.text((40, 40 + zeile * 32), text, fill="black", font=schrift)
    for _ in range(14):
        x, y = rnd.randint(20, 600), rnd.randint(20, 900)
        d.rectangle([x, y, x + rnd.randint(40, 200), y + rnd.randint(20, 120)], outline="black", width=2)
    return img


def _neu_fotografiert(img: Image.Image) -> Image.Image:
    """Dasselbe Blatt, kleiner und etwas dunkler (andere Belichtung)."""
    klein = img.resize((int(img.width * 0.9), int(img.height * 0.9)))
    return ImageEnhance.Brightness(klein).enhance(0.9)


@pytest.fixture
def archiv(tmp_path):
    ziel = tmp_path / "Ziel"
    ziel.mkdir()
    return ziel


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "dup.db")


def _ablegen(db, archiv, img, absender="Stadtwerke", datum="2026-03-01", betreff="Rechnung", name=None,
             in_db=True, qualitaet=90) -> Path:
    ordner = archiv / absender / (datum[:4] if datum else "Unbekanntes_Jahr")
    ordner.mkdir(parents=True, exist_ok=True)
    name = name or f"{datum or 'Unbekanntes_Datum'}_{absender}_{betreff}_{random.randint(0, 10**6)}.jpg"
    pfad = ordner / name
    img.save(pfad, quality=qualitaet)
    if in_db:
        db.add_dokument([pfad.name], str(pfad), {"absender": absender, "datum": datum, "betreff": betreff}, "ollama")
    return pfad


def _analysiere(db, archiv):
    return duplikate.analysiere(db, archiv)


class TestIdentisch:
    def test_byte_gleiche_dateien_bilden_eine_gruppe(self, db, archiv):
        a = _ablegen(db, archiv, _brief(1), name="a.jpg")
        b = a.with_name("b.jpg")
        shutil.copy2(a, b)
        db.add_dokument([b.name], str(b), {"absender": "Stadtwerke", "datum": "2026-03-01", "betreff": "Rechnung"}, "ollama")

        gruppen = _analysiere(db, archiv)

        assert [g.art for g in gruppen] == ["identisch"] and gruppen[0].sicherheit == 100
        assert len(gruppen[0].eintraege) == 2

    def test_nicht_erfasste_kopie_im_anderen_jahresordner_wird_gefunden(self, db, archiv):
        a = _ablegen(db, archiv, _brief(1), name="a.jpg")
        kopie = archiv / "Stadtwerke" / "2025" / "2026-03-01_Stadtwerke_Rechnung.jpg"
        kopie.parent.mkdir(parents=True)
        shutil.copy2(a, kopie)

        gruppen = _analysiere(db, archiv)

        assert len(gruppen) == 1
        erfasst = [e.erfasst for e in gruppen[0].eintraege]
        assert sorted(erfasst) == [False, True]
        assert gruppen[0].behalten == next(e.schluessel for e in gruppen[0].eintraege if e.erfasst)

    def test_verschiedene_briefe_sind_keine_duplikate(self, db, archiv):
        _ablegen(db, archiv, _brief(1), betreff="Eins")
        _ablegen(db, archiv, _brief(2), betreff="Zwei")
        assert _analysiere(db, archiv) == []

    def test_dokument_ohne_datei_wird_uebersprungen(self, db, archiv):
        pfad = _ablegen(db, archiv, _brief(1))
        pfad.unlink()
        assert _analysiere(db, archiv) == []


class TestAehnlich:
    def test_erneut_fotografierter_brief_wird_erkannt(self, db, archiv):
        original = _brief(7)
        _ablegen(db, archiv, original, name="foto1.jpg")
        _ablegen(db, archiv, _neu_fotografiert(original), name="foto2.jpg", qualitaet=80)

        gruppen = _analysiere(db, archiv)

        assert len(gruppen) == 1 and gruppen[0].art == "aehnlich"
        assert "Bildmerkmale deckungsgleich" in gruppen[0].begruendung
        assert gruppen[0].sicherheit >= 78

    def test_gleiche_vorlage_anderer_inhalt_wird_nicht_zusammengeworfen(self, db, archiv):
        """Kontoauszüge derselben Bank am selben Tag: gleiches Layout, anderer Inhalt."""
        basis = _brief(7)
        zweite = basis.copy()
        d = ImageDraw.Draw(zweite)
        rnd = random.Random(99)
        for zeile in range(30):  # kompletten Text überschreiben, Layout (Kästen) bleibt
            d.rectangle([30, 36 + zeile * 32, 780, 66 + zeile * 32], fill="white")
            d.text((40, 40 + zeile * 32), " ".join("".join(rnd.choice("abcdefgh") for _ in range(6)) for _ in range(6)), fill="black", font=_schrift())
        _ablegen(db, archiv, basis, absender="Beispielbank", betreff="Kontoauszug", name="a.jpg")
        _ablegen(db, archiv, zweite, absender="Beispielbank", betreff="Kontoauszug", name="b.jpg")

        gruppen = _analysiere(db, archiv)

        assert all(g.art != "aehnlich" for g in gruppen)

    def test_anderer_absender_verhindert_aehnlich_auch_bei_gleichem_bild(self, db, archiv):
        original = _brief(7)
        _ablegen(db, archiv, original, absender="Stadtwerke", name="a.jpg")
        _ablegen(db, archiv, _neu_fotografiert(original), absender="Finanzamt", betreff="Bescheid", name="b.jpg")

        assert _analysiere(db, archiv) == []

    def test_anderes_datum_verhindert_aehnlich(self, db, archiv):
        original = _brief(7)
        _ablegen(db, archiv, original, datum="2026-03-15", name="a.jpg")
        _ablegen(db, archiv, _neu_fotografiert(original), datum="2026-06-15", betreff="Mahnung", name="b.jpg")

        assert _analysiere(db, archiv) == []

    def test_nicht_erfasste_datei_wird_ueber_pfad_metadaten_zugeordnet(self, db, archiv):
        original = _brief(7)
        _ablegen(db, archiv, original, name="2026-03-01_Stadtwerke_Rechnung.jpg")
        _ablegen(db, archiv, _neu_fotografiert(original), name="2026-03-01_Stadtwerke_Rechnung_2.jpg", in_db=False)

        gruppen = _analysiere(db, archiv)

        assert len(gruppen) == 1 and gruppen[0].art == "aehnlich"

    def test_unbekanntes_datum_braucht_staerkeren_bildbeleg(self, db, archiv, monkeypatch):
        original = _brief(7)
        _ablegen(db, archiv, original, name="2026-03-01_Stadtwerke_Rechnung.jpg")
        _ablegen(db, archiv, _neu_fotografiert(original), name="Unbekanntes_Datum_Stadtwerke_Rechnung.jpg", in_db=False)
        monkeypatch.setattr(duplikate, "MERKMAL_SCHWELLE_DATUM_UNKLAR", 1.1)  # unerreichbar streng

        assert _analysiere(db, archiv) == []


class TestInhalt:
    def test_gleicher_inhalt_anderes_bild_ist_nur_ein_hinweis(self, db, archiv):
        _ablegen(db, archiv, _brief(1), betreff="Kontoauszug", name="s1.jpg")
        _ablegen(db, archiv, _brief(2), betreff="Kontoauszug", name="s2.jpg")

        gruppen = _analysiere(db, archiv)

        assert [g.art for g in gruppen] == ["inhalt"] and gruppen[0].sicherheit <= 50


class TestEmpfehlung:
    def _e(self, schluessel, pfad, groesse=100, fristen=0, erfasst=True, datum="2026-03-01"):
        from datetime import datetime

        from database import Dokument, Frist

        dok = Dokument(1, ["x"], str(pfad), "A", None, datum, "B", None, None, None, None, None, "2026-01-01T00:00:00") if erfasst else None
        return duplikate.Eintrag(
            schluessel=schluessel, dokument=dok, pfade=[Path(pfad)], datei_hashes=(schluessel,), bild_hash=0,
            groesse=groesse, geaendert=datetime(2026, 1, 1), aufloesung=None,
            fristen=[Frist(1, 1, str(pfad), "A", "2026-12-01", None, False, None, "x")] * fristen,
        )

    def test_eintrag_mit_frist_gewinnt(self):
        a = self._e("a", "Z/A/2026/a.jpg", fristen=0, groesse=999)
        b = self._e("b", "Z/A/2026/b.jpg", fristen=1, groesse=1)
        assert duplikate.empfehle_behalten([a, b]) == "b"

    def test_passender_jahresordner_schlaegt_unbekanntes_jahr(self):
        a = self._e("a", "Z/A/Unbekanntes_Jahr/a.jpg")
        b = self._e("b", "Z/A/2026/b.jpg")
        assert duplikate.empfehle_behalten([a, b]) == "b"

    def test_erfasste_datei_schlaegt_nicht_erfasste(self):
        a = self._e("a", "Z/A/2026/a.jpg", erfasst=False, groesse=999)
        b = self._e("b", "Z/A/2026/b.jpg", erfasst=True, groesse=1)
        assert duplikate.empfehle_behalten([a, b]) == "b"

    def test_sonst_gewinnt_die_groessere_datei(self):
        a = self._e("a", "Z/A/2026/a.jpg", groesse=10)
        b = self._e("b", "Z/A/2026/b.jpg", groesse=20)
        assert duplikate.empfehle_behalten([a, b]) == "b"


class TestAusnahmen:
    def test_als_kein_duplikat_markierte_gruppe_bleibt_ausgeblendet(self, db, archiv):
        a = _ablegen(db, archiv, _brief(1), name="a.jpg")
        shutil.copy2(a, a.with_name("b.jpg"))
        db.add_dokument(["b.jpg"], str(a.with_name("b.jpg")), {"absender": "Stadtwerke", "datum": "2026-03-01", "betreff": "Rechnung"}, "ollama")
        gruppe = _analysiere(db, archiv)[0]

        db.add_duplikat_ausnahme(gruppe.key)

        assert _analysiere(db, archiv) == []

    def test_neues_mitglied_blendet_die_gruppe_wieder_ein(self, db, archiv):
        a = _ablegen(db, archiv, _brief(1), name="a.jpg")
        b = a.with_name("b.jpg")
        shutil.copy2(a, b)
        db.add_dokument(["b.jpg"], str(b), {"absender": "Stadtwerke", "datum": "2026-03-01", "betreff": "Rechnung"}, "ollama")
        db.add_duplikat_ausnahme(_analysiere(db, archiv)[0].key)

        shutil.copy2(a, a.with_name("c.jpg"))  # eine dritte Kopie taucht auf

        assert len(_analysiere(db, archiv)) == 1

    def test_ausnahmen_lassen_sich_zuruecksetzen(self, db):
        db.add_duplikat_ausnahme("d1|d2")
        db.loesche_duplikat_ausnahmen()
        assert db.duplikat_ausnahmen() == set()


class TestEntfernen:
    @pytest.fixture(autouse=True)
    def papierkorb_ersetzen(self, monkeypatch):
        self.geloescht: list[Path] = []

        def fake(pfade):
            for p in pfade:
                self.geloescht.append(Path(p))
                Path(p).unlink()

        monkeypatch.setattr(duplikate, "in_papierkorb", fake)

    def _paar(self, db, archiv):
        a = _ablegen(db, archiv, _brief(1), name="a.jpg")
        b = a.with_name("b.jpg")
        shutil.copy2(a, b)
        db.add_dokument(["b.jpg"], str(b), {"absender": "Stadtwerke", "datum": "2026-03-01", "betreff": "Rechnung"}, "ollama")
        return duplikate.analysiere(db, archiv)[0]

    def test_entfernt_datei_und_datenbankeintrag(self, db, archiv):
        gruppe = self._paar(db, archiv)
        behalten = next(e for e in gruppe.eintraege if e.schluessel == gruppe.behalten)
        weg = [e for e in gruppe.eintraege if e is not behalten]

        ergebnis = duplikate.entferne_duplikate(db, behalten, weg)

        assert len(ergebnis.entfernt) == 1 and ergebnis.fehler == []
        assert len(db.alle_dokumente()) == 1
        assert behalten.pfade[0].is_file() and not weg[0].pfade[0].exists()

    def test_fristen_des_entfernten_gehen_auf_das_behaltene_ueber(self, db, archiv):
        gruppe = self._paar(db, archiv)
        d1, d2 = sorted((e for e in gruppe.eintraege), key=lambda e: e.dokument.id)
        db.add_frist(str(d2.pfade[0]), "2026-12-24", dokument_id=d2.dokument.id, absender="Stadtwerke", frist_art="Zahlung")
        gruppe = duplikate.analysiere(db, archiv)[0]
        d1 = next(e for e in gruppe.eintraege if e.dokument.id == d1.dokument.id)
        d2 = next(e for e in gruppe.eintraege if e.dokument.id == d2.dokument.id)

        ergebnis = duplikate.entferne_duplikate(db, d1, [d2])  # den Eintrag ohne Frist behalten

        assert ergebnis.uebernommene_fristen == 1
        assert [f.frist_datum for f in db.fristen_fuer_dokument(d1.dokument.id)] == ["2026-12-24"]
        assert db.fristen_fuer_dokument(d1.dokument.id)[0].dateipfad == str(d1.pfade[0])

    def test_nicht_erfasste_datei_behalten_verliert_keine_frist(self, db, archiv):
        gruppe = self._paar(db, archiv)
        d1, d2 = sorted(gruppe.eintraege, key=lambda e: e.dokument.id)
        for e in (d1, d2):
            db.add_frist(str(e.pfade[0]), "2026-12-24", dokument_id=e.dokument.id, frist_art="Zahlung")
        db.delete_dokument(d1.dokument.id)  # d1 liegt nur noch als Datei im Zielordner
        gruppe = duplikate.analysiere(db, archiv)[0]
        datei = next(e for e in gruppe.eintraege if not e.erfasst)
        dok = next(e for e in gruppe.eintraege if e.erfasst)

        ergebnis = duplikate.entferne_duplikate(db, datei, [dok])

        assert ergebnis.uebernommene_fristen == 1 and db.alle_dokumente() == []
        assert [(f.dokument_id, f.dateipfad, f.frist_datum) for f in db.alle_fristen()] == [
            (None, str(datei.pfade[0]), "2026-12-24")
        ]

    def test_gleiche_frist_wird_nicht_doppelt_uebernommen(self, db, archiv):
        gruppe = self._paar(db, archiv)
        d1, d2 = sorted(gruppe.eintraege, key=lambda e: e.dokument.id)
        for e in (d1, d2):
            db.add_frist(str(e.pfade[0]), "2026-12-24", dokument_id=e.dokument.id, frist_art="Zahlung")
        gruppe = duplikate.analysiere(db, archiv)[0]
        d1 = next(e for e in gruppe.eintraege if e.dokument.id == d1.dokument.id)
        d2 = next(e for e in gruppe.eintraege if e.dokument.id == d2.dokument.id)

        ergebnis = duplikate.entferne_duplikate(db, d1, [d2])

        assert ergebnis.uebernommene_fristen == 0
        assert len(db.alle_fristen()) == 1 and len(ergebnis.entfernte_fristen) == 1

    def test_papierkorb_fehler_laesst_datenbankeintrag_unangetastet(self, db, archiv, monkeypatch):
        gruppe = self._paar(db, archiv)
        behalten = next(e for e in gruppe.eintraege if e.schluessel == gruppe.behalten)
        weg = [e for e in gruppe.eintraege if e is not behalten]

        def kaputt(pfade):
            raise storage.StorageError("Datei gesperrt")

        monkeypatch.setattr(duplikate, "in_papierkorb", kaputt)

        ergebnis = duplikate.entferne_duplikate(db, behalten, weg)

        assert ergebnis.entfernt == [] and "gesperrt" in ergebnis.fehler[0][1]
        assert len(db.alle_dokumente()) == 2

    def test_nicht_erfasste_datei_wird_nur_aus_dem_archiv_entfernt(self, db, archiv):
        a = _ablegen(db, archiv, _brief(1), name="a.jpg")
        kopie = archiv / "Stadtwerke" / "2025" / "kopie.jpg"
        kopie.parent.mkdir(parents=True)
        shutil.copy2(a, kopie)
        gruppe = duplikate.analysiere(db, archiv)[0]
        behalten = next(e for e in gruppe.eintraege if e.erfasst)
        weg = [e for e in gruppe.eintraege if not e.erfasst]

        duplikate.entferne_duplikate(db, behalten, weg)

        assert not kopie.exists() and a.is_file() and len(db.alle_dokumente()) == 1

    def test_behaltener_eintrag_wird_nie_entfernt(self, db, archiv):
        gruppe = self._paar(db, archiv)
        behalten = gruppe.eintraege[0]

        ergebnis = duplikate.entferne_duplikate(db, behalten, [behalten])

        assert ergebnis.entfernt == [] and behalten.pfade[0].is_file()


class TestPapierkorbSicherheit:
    def test_fehlende_datei_wird_abgelehnt(self, tmp_path):
        with pytest.raises(storage.StorageError, match="nicht gefunden"):
            storage.in_papierkorb([tmp_path / "gibt-es-nicht.jpg"])

    def test_laufwerk_ohne_papierkorb_wird_nicht_angefasst(self, tmp_path, monkeypatch):
        import ctypes

        datei = tmp_path / "x.jpg"
        datei.write_bytes(b"x")

        class FakeKernel:
            @staticmethod
            def GetDriveTypeW(_):
                return 4  # DRIVE_REMOTE

        class FakeWindll:
            kernel32 = FakeKernel()

        monkeypatch.setattr(ctypes, "windll", FakeWindll(), raising=False)

        with pytest.raises(storage.StorageError, match="keinen Papierkorb"):
            storage.in_papierkorb([datei])
        assert datei.is_file()
