"""Tests für storage.py."""
from __future__ import annotations

import pytest

import storage

from storage import (
    StorageError,
    _absender_in_dateinamen_ersetzen,
    build_target_path,
    dateigruppe_ablegen,
    dokument_seitenpfade,
    file_ablegen,
    finde_aehnlichen_ordner,
    ordner_umbenennen_oder_zusammenfuehren,
    resolve_collision,
    sanitize_filename_component,
)


class TestSanitizeFilenameComponent:
    @pytest.mark.parametrize("roh,erwartet_enthaelt", [
        ("Muster Versicherungsverbund", "Muster Versicherungsverbund"),
        ("Müller & Söhne GmbH", "Müller"),  # Umlaute bleiben erhalten
    ])
    def test_normale_eingabe_bleibt_lesbar(self, roh, erwartet_enthaelt):
        assert erwartet_enthaelt in sanitize_filename_component(roh)

    def test_entfernt_verbotene_zeichen(self):
        ergebnis = sanitize_filename_component('Firma: "Test" <A/B>?*')
        for zeichen in '\\/:*?"<>|':
            assert zeichen not in ergebnis

    def test_leerer_text_gibt_fallback(self):
        assert sanitize_filename_component("") == "Unbekannt"
        assert sanitize_filename_component("   ") == "Unbekannt"
        assert sanitize_filename_component(None) == "Unbekannt"

    def test_eigener_fallback(self):
        assert sanitize_filename_component("", fallback="Sonderfall") == "Sonderfall"

    def test_reservierter_windows_name_wird_escaped(self):
        assert sanitize_filename_component("CON") == "_CON"
        assert sanitize_filename_component("con") == "_con"  # case-insensitive Pruefung
        assert sanitize_filename_component("COM1") == "_COM1"

    def test_laenge_wird_begrenzt(self):
        lang = "A" * 300
        ergebnis = sanitize_filename_component(lang)
        assert len(ergebnis) <= 100

    def test_mehrfacher_whitespace_wird_normalisiert(self):
        assert sanitize_filename_component("Firma   mit    Leerzeichen") == "Firma mit Leerzeichen"

    def test_trailing_dots_and_spaces_entfernt(self):
        assert sanitize_filename_component("Test...") == "Test"
        assert sanitize_filename_component("Test   ") == "Test"


class TestBuildTargetPath:
    def test_baut_erwarteten_pfad(self, tmp_path):
        pfad = build_target_path(
            tmp_path,
            {"datum": "2026-03-15", "absender": "Finanzamt", "betreff": "Steuerbescheid 2025"},
            ".jpg",
        )
        assert pfad.parent.parent.name == "Finanzamt"
        assert pfad.parent.name == "2026"
        assert pfad.name.startswith("2026-03-15_Finanzamt_")
        assert pfad.suffix == ".jpg"

    def test_unbekanntes_datum_faellt_auf_platzhalter_jahr_zurueck(self, tmp_path):
        pfad = build_target_path(tmp_path, {"datum": None, "absender": "X", "betreff": "Y"}, ".pdf")
        assert pfad.parent.name == "Unbekanntes_Jahr"

    def test_ablage_jahr_ueberschreibt_fehlendes_datum(self, tmp_path):
        """Mit ablage_jahr statt "Unbekanntes_Jahr"."""
        pfad = build_target_path(
            tmp_path, {"datum": None, "absender": "X", "betreff": "Y", "ablage_jahr": "2023"}, ".pdf"
        )
        assert pfad.parent.name == "2023"

    def test_ablage_jahr_ueberschreibt_auch_vorhandenes_datum(self, tmp_path):
        pfad = build_target_path(
            tmp_path,
            {"datum": "2026-03-15", "absender": "X", "betreff": "Y", "ablage_jahr": "2020"},
            ".pdf",
        )
        assert pfad.parent.name == "2020"

    def test_leeres_ablage_jahr_nutzt_weiterhin_datum(self, tmp_path):
        pfad = build_target_path(
            tmp_path, {"datum": "2026-03-15", "absender": "X", "betreff": "Y", "ablage_jahr": ""}, ".pdf"
        )
        assert pfad.parent.name == "2026"

    def test_extension_ohne_punkt_wird_ergaenzt(self, tmp_path):
        pfad = build_target_path(tmp_path, {"datum": "2026-01-01", "absender": "X", "betreff": "Y"}, "jpg")
        assert pfad.suffix == ".jpg"

    def test_extension_wird_kleingeschrieben(self, tmp_path):
        pfad = build_target_path(tmp_path, {"datum": "2026-01-01", "absender": "X", "betreff": "Y"}, ".JPG")
        assert pfad.suffix == ".jpg"

    def test_sehr_langer_betreff_kuerzt_dateinamen(self, tmp_path):
        langer_betreff = " ".join(["Wort"] * 50)
        pfad = build_target_path(
            tmp_path, {"datum": "2026-01-01", "absender": "Absender", "betreff": langer_betreff}, ".jpg"
        )
        assert len(pfad.name) <= 180 + len(".jpg") + 5  # etwas Toleranz für Praefix/Suffix

    def test_fehlender_betreff_faellt_auf_dokument_zurueck(self, tmp_path):
        pfad = build_target_path(tmp_path, {"datum": "2026-01-01", "absender": "X", "betreff": None}, ".jpg")
        assert "Dokument" in pfad.name


class TestResolveCollision:
    def test_gibt_originalpfad_wenn_frei(self, tmp_path):
        ziel = tmp_path / "datei.jpg"
        assert resolve_collision(ziel) == ziel

    def test_haengt_suffix_bei_kollision_an(self, tmp_path):
        ziel = tmp_path / "datei.jpg"
        ziel.write_bytes(b"x")
        ergebnis = resolve_collision(ziel)
        assert ergebnis.name == "datei_2.jpg"

    def test_findet_naechste_freie_nummer(self, tmp_path):
        (tmp_path / "datei.jpg").write_bytes(b"x")
        (tmp_path / "datei_2.jpg").write_bytes(b"x")
        (tmp_path / "datei_3.jpg").write_bytes(b"x")
        ergebnis = resolve_collision(tmp_path / "datei.jpg")
        assert ergebnis.name == "datei_4.jpg"


class TestFileAblegen:
    def test_verschiebt_datei_an_zielort(self, tmp_path):
        quelle = tmp_path / "quelle.jpg"
        quelle.write_bytes(b"inhalt")
        ziel_basis = tmp_path / "ziel"

        ergebnis = file_ablegen(quelle, ziel_basis, {"datum": "2026-01-01", "absender": "X", "betreff": "Y"})

        assert ergebnis.is_file()
        assert ergebnis.read_bytes() == b"inhalt"
        assert not quelle.exists()  # verschoben, nicht kopiert

    def test_ueberschreibt_nie_bestehende_datei(self, tmp_path):
        ziel_basis = tmp_path / "ziel"
        extraktion = {"datum": "2026-01-01", "absender": "X", "betreff": "Y"}

        q1 = tmp_path / "q1.jpg"
        q1.write_bytes(b"erstes")
        e1 = file_ablegen(q1, ziel_basis, extraktion)

        q2 = tmp_path / "q2.jpg"
        q2.write_bytes(b"zweites")
        e2 = file_ablegen(q2, ziel_basis, extraktion)

        assert e1 != e2
        assert e1.read_bytes() == b"erstes"
        assert e2.read_bytes() == b"zweites"

    def test_fehlt_quelldatei_wirft_storage_error(self, tmp_path):
        with pytest.raises(StorageError):
            file_ablegen(tmp_path / "existiert_nicht.jpg", tmp_path / "ziel", {})


class TestDateigruppeAblegen:
    def test_einzelne_datei_wie_file_ablegen(self, tmp_path):
        quelle = tmp_path / "q.jpg"
        quelle.write_bytes(b"x")
        ergebnis = dateigruppe_ablegen([quelle], tmp_path / "ziel", {"datum": "2026-01-01", "absender": "X", "betreff": "Y"})
        assert len(ergebnis) == 1

    def test_mehrere_dateien_bekommen_seiten_suffix(self, tmp_path):
        q1, q2 = tmp_path / "s1.jpg", tmp_path / "s2.jpg"
        q1.write_bytes(b"seite1")
        q2.write_bytes(b"seite2")
        extraktion = {"datum": "2026-01-01", "absender": "X", "betreff": "Y"}

        ergebnisse = dateigruppe_ablegen([q1, q2], tmp_path / "ziel", extraktion)

        assert len(ergebnisse) == 2
        assert ergebnisse[0].stem.endswith("_S1")
        assert ergebnisse[1].stem.endswith("_S2")
        assert ergebnisse[0].read_bytes() == b"seite1"
        assert ergebnisse[1].read_bytes() == b"seite2"


class TestFindeAehnlichenOrdner:
    def test_kein_zielordner_gibt_none(self, tmp_path):
        assert finde_aehnlichen_ordner(tmp_path / "fehlt", "Irgendwer") is None

    def test_exakter_treffer_gibt_none(self, tmp_path):
        (tmp_path / "Finanzamt").mkdir(parents=True)
        assert finde_aehnlichen_ordner(tmp_path, "Finanzamt") is None

    def test_aehnlicher_name_wird_gefunden(self, tmp_path):
        (tmp_path / "Muster Versicherungsverbund Nord").mkdir(parents=True)
        treffer = finde_aehnlichen_ordner(tmp_path, "Muster Versicherungsverbund")
        assert treffer == "Muster Versicherungsverbund Nord"

    def test_voellig_unaehnlicher_name_wird_nicht_gefunden(self, tmp_path):
        (tmp_path / "Stadtwerke Musterstadt").mkdir(parents=True)
        assert finde_aehnlichen_ordner(tmp_path, "Finanzamt Bayern") is None


class TestDokumentSeitenpfade:
    def test_einzelseite(self, tmp_path):
        pfad = tmp_path / "brief.jpg"
        pfad.write_bytes(b"x")
        assert dokument_seitenpfade(pfad, 1) == [pfad]

    def test_einzelseite_fehlt_gibt_none(self, tmp_path):
        assert dokument_seitenpfade(tmp_path / "fehlt.jpg", 1) is None

    def test_mehrseitig_rekonstruiert_alle_pfade(self, tmp_path):
        for i in (1, 2, 3):
            (tmp_path / f"brief_S{i}.jpg").write_bytes(b"x")
        pfade = dokument_seitenpfade(tmp_path / "brief_S1.jpg", 3)
        assert pfade == [tmp_path / "brief_S1.jpg", tmp_path / "brief_S2.jpg", tmp_path / "brief_S3.jpg"]

    def test_fehlende_folgeseite_gibt_none(self, tmp_path):
        (tmp_path / "brief_S1.jpg").write_bytes(b"x")
        # brief_S2.jpg fehlt
        assert dokument_seitenpfade(tmp_path / "brief_S1.jpg", 2) is None

    def test_kein_seitenmuster_gibt_none(self, tmp_path):
        (tmp_path / "brief.jpg").write_bytes(b"x")
        assert dokument_seitenpfade(tmp_path / "brief.jpg", 2) is None

    def test_ungueltige_seitenzahl_gibt_none(self, tmp_path):
        assert dokument_seitenpfade(tmp_path / "brief.jpg", 0) is None


class TestAbsenderInDateinamenErsetzen:
    def test_ersetzt_absender_im_stem(self, tmp_path):
        (tmp_path / "2024-01-01_Alt_Betreff.jpg").write_text("x")

        _absender_in_dateinamen_ersetzen(tmp_path, "Alt", "Neu")

        assert (tmp_path / "2024-01-01_Neu_Betreff.jpg").is_file()

    def test_gleicher_absender_aendert_nichts(self, tmp_path):
        pfad = tmp_path / "2024-01-01_Gleich_Betreff.jpg"
        pfad.write_text("x")

        _absender_in_dateinamen_ersetzen(tmp_path, "Gleich", "Gleich")

        assert pfad.is_file()

    def test_datei_ohne_treffer_bleibt_unveraendert(self, tmp_path):
        pfad = tmp_path / "scan001.jpg"
        pfad.write_text("x")

        _absender_in_dateinamen_ersetzen(tmp_path, "Alt", "Neu")

        assert pfad.is_file()

    def test_kollision_im_quellordner_wird_uebersprungen(self, tmp_path):
        """Lieber nicht umbenennen als überschreiben."""
        ziel_existiert_schon = tmp_path / "2024-01-01_Neu_Betreff.jpg"
        ziel_existiert_schon.write_text("schon da")
        quelle = tmp_path / "2024-01-01_Alt_Betreff.jpg"
        quelle.write_text("original")

        _absender_in_dateinamen_ersetzen(tmp_path, "Alt", "Neu")

        assert quelle.is_file()
        assert quelle.read_text() == "original"
        assert ziel_existiert_schon.read_text() == "schon da"

    def test_nur_erster_treffer_wird_ersetzt(self, tmp_path):
        """Nur das erste Vorkommen nach dem Datum wird ersetzt."""
        (tmp_path / "2024-01-01_Alt_Betreff ueber Alt.jpg").write_text("x")

        _absender_in_dateinamen_ersetzen(tmp_path, "Alt", "Neu")

        assert (tmp_path / "2024-01-01_Neu_Betreff ueber Alt.jpg").is_file()


class TestOrdnerUmbenennenOderZusammenfuehren:

    def test_einzelner_ordner_wird_umbenannt(self, tmp_path):
        quelle = tmp_path / "Alte Schreibweise" / "2024"
        quelle.mkdir(parents=True)
        (quelle / "2024-01-01_Test_Betreff.jpg").write_text("x")

        verschoben = ordner_umbenennen_oder_zusammenfuehren(tmp_path, ["Alte Schreibweise"], "Neue Schreibweise")

        assert len(verschoben) == 1
        assert (tmp_path / "Neue Schreibweise" / "2024" / "2024-01-01_Test_Betreff.jpg").is_file()
        assert not (tmp_path / "Alte Schreibweise").exists()

    def test_absender_im_dateinamen_wird_beim_umbenennen_angepasst(self, tmp_path):
        """Der Absender im Dateinamen zieht mit."""
        quelle = tmp_path / "Muster Versicherungsverbund Nord" / "2024"
        quelle.mkdir(parents=True)
        (quelle / "2024-08-09_Muster Versicherungsverbund Nord_Bescheid.jpg").write_text("x")

        ordner_umbenennen_oder_zusammenfuehren(
            tmp_path, ["Muster Versicherungsverbund Nord"], "Muster Versicherungsverbund"
        )

        ziel = tmp_path / "Muster Versicherungsverbund" / "2024"
        assert (ziel / "2024-08-09_Muster Versicherungsverbund_Bescheid.jpg").is_file()
        assert not (ziel / "2024-08-09_Muster Versicherungsverbund Nord_Bescheid.jpg").exists()

    def test_absender_im_dateinamen_bei_mehrseitigem_dokument_angepasst(self, tmp_path):
        quelle = tmp_path / "Alte Schreibweise" / "2024"
        quelle.mkdir(parents=True)
        (quelle / "2024-01-01_Alte Schreibweise_Vertrag_S1.jpg").write_text("1")
        (quelle / "2024-01-01_Alte Schreibweise_Vertrag_S2.jpg").write_text("2")

        ordner_umbenennen_oder_zusammenfuehren(tmp_path, ["Alte Schreibweise"], "Neue Schreibweise")

        ziel = tmp_path / "Neue Schreibweise" / "2024"
        assert (ziel / "2024-01-01_Neue Schreibweise_Vertrag_S1.jpg").is_file()
        assert (ziel / "2024-01-01_Neue Schreibweise_Vertrag_S2.jpg").is_file()

    def test_meldet_die_bisherigen_pfade_auch_bei_umbenannten_dateien(self, tmp_path):
        """Die Datenbank kennt nur die alten Pfade. Mit dem Zwischennamen
        liefen die Einträge nach dem Zusammenführen ins Leere."""
        quelle = tmp_path / "Alte Schreibweise" / "2024"
        quelle.mkdir(parents=True)
        bisher = quelle / "2024-01-01_Alte Schreibweise_Vertrag.jpg"
        bisher.write_text("x")

        verschoben = ordner_umbenennen_oder_zusammenfuehren(tmp_path, ["Alte Schreibweise"], "Neue Schreibweise")

        assert verschoben == [(bisher, tmp_path / "Neue Schreibweise" / "2024" / "2024-01-01_Neue Schreibweise_Vertrag.jpg")]

    def test_dateiname_ohne_absender_darin_bleibt_unveraendert(self, tmp_path):
        """Dateien ohne Absender im Namen bleiben unverändert."""
        quelle = tmp_path / "Alte Schreibweise" / "2024"
        quelle.mkdir(parents=True)
        (quelle / "scan001.jpg").write_text("x")

        ordner_umbenennen_oder_zusammenfuehren(tmp_path, ["Alte Schreibweise"], "Neue Schreibweise")

        assert (tmp_path / "Neue Schreibweise" / "2024" / "scan001.jpg").is_file()

    def test_mehrere_ordner_werden_zusammengefuehrt(self, tmp_path):
        for name, dateiname in [("Quelle A", "a.jpg"), ("Quelle B", "b.jpg")]:
            ordner = tmp_path / name / "2024"
            ordner.mkdir(parents=True)
            (ordner / dateiname).write_text("x")

        verschoben = ordner_umbenennen_oder_zusammenfuehren(tmp_path, ["Quelle A", "Quelle B"], "Gemeinsam")

        ziel = tmp_path / "Gemeinsam" / "2024"
        assert len(verschoben) == 2
        assert (ziel / "a.jpg").is_file()
        assert (ziel / "b.jpg").is_file()
        assert not (tmp_path / "Quelle A").exists()
        assert not (tmp_path / "Quelle B").exists()

    def test_verschiedene_jahre_bleiben_getrennt(self, tmp_path):
        (tmp_path / "Quelle" / "2023").mkdir(parents=True)
        (tmp_path / "Quelle" / "2023" / "a.jpg").write_text("x")
        (tmp_path / "Ziel" / "2024").mkdir(parents=True)
        (tmp_path / "Ziel" / "2024" / "b.jpg").write_text("y")

        ordner_umbenennen_oder_zusammenfuehren(tmp_path, ["Quelle"], "Ziel")

        assert (tmp_path / "Ziel" / "2023" / "a.jpg").is_file()
        assert (tmp_path / "Ziel" / "2024" / "b.jpg").is_file()
        assert not (tmp_path / "Quelle").exists()

    def test_namenskollision_bekommt_suffix_statt_zu_ueberschreiben(self, tmp_path):
        quelle = tmp_path / "Quelle" / "2024"
        quelle.mkdir(parents=True)
        (quelle / "brief.jpg").write_text("neu")
        ziel = tmp_path / "Ziel" / "2024"
        ziel.mkdir(parents=True)
        (ziel / "brief.jpg").write_text("alt")

        ordner_umbenennen_oder_zusammenfuehren(tmp_path, ["Quelle"], "Ziel")

        assert (ziel / "brief.jpg").read_text() == "alt"  # unangetastet
        assert (ziel / "brief_2.jpg").read_text() == "neu"

    def test_mehrseitiges_dokument_bleibt_bei_kollision_konsistent(self, tmp_path):
        """Alle Seiten bekommen dieselbe Nummer."""
        quelle = tmp_path / "Quelle" / "2024"
        quelle.mkdir(parents=True)
        (quelle / "brief_S1.jpg").write_text("neu1")
        (quelle / "brief_S2.jpg").write_text("neu2")
        ziel = tmp_path / "Ziel" / "2024"
        ziel.mkdir(parents=True)
        (ziel / "brief_S1.jpg").write_text("alt")

        ordner_umbenennen_oder_zusammenfuehren(tmp_path, ["Quelle"], "Ziel")

        assert (ziel / "brief_S1.jpg").read_text() == "alt"
        assert (ziel / "brief_2_S1.jpg").read_text() == "neu1"
        assert (ziel / "brief_2_S2.jpg").read_text() == "neu2"

    def test_mehrseitiges_dokument_ohne_kollision_behaelt_namen(self, tmp_path):
        quelle = tmp_path / "Quelle" / "2024"
        quelle.mkdir(parents=True)
        (quelle / "brief_S1.jpg").write_text("1")
        (quelle / "brief_S2.jpg").write_text("2")

        ordner_umbenennen_oder_zusammenfuehren(tmp_path, ["Quelle"], "Ziel")

        ziel = tmp_path / "Ziel" / "2024"
        assert (ziel / "brief_S1.jpg").is_file()
        assert (ziel / "brief_S2.jpg").is_file()

    def test_bereits_zielordner_selbst_wird_uebersprungen(self, tmp_path):
        ziel = tmp_path / "Ziel" / "2024"
        ziel.mkdir(parents=True)
        (ziel / "brief.jpg").write_text("x")

        verschoben = ordner_umbenennen_oder_zusammenfuehren(tmp_path, ["Ziel"], "Ziel")

        assert verschoben == []
        assert (ziel / "brief.jpg").is_file()

    def test_nicht_existierender_quellordner_wird_ignoriert(self, tmp_path):
        verschoben = ordner_umbenennen_oder_zusammenfuehren(tmp_path, ["Existiert Nicht"], "Ziel")
        assert verschoben == []


class TestAblageZurueckInEingang:
    def _abgelegt(self, tmp_path, namen=("scan.jpg",), extraktion=None):
        eingang = tmp_path / "Eingang"
        ziel = tmp_path / "Ziel"
        eingang.mkdir()
        quellen = []
        for n in namen:
            q = eingang / n
            q.write_bytes(n.encode())
            quellen.append(q)
        extraktion = extraktion or {"absender": "Stadtwerke", "datum": "2026-03-01", "betreff": "Rechnung"}
        pfade = storage.dateigruppe_ablegen(quellen, ziel, extraktion)
        return eingang, ziel, pfade

    def test_datei_kommt_unter_originalnamen_zurueck(self, tmp_path):
        eingang, ziel, pfade = self._abgelegt(tmp_path)

        zurueck = storage.ablage_zurueck_in_eingang(pfade, ["scan.jpg"], eingang, ziel)

        assert zurueck == [eingang / "scan.jpg"]
        assert (eingang / "scan.jpg").read_bytes() == b"scan.jpg"
        assert not pfade[0].exists()

    def test_leere_ablageordner_werden_aufgeraeumt_zielordner_bleibt(self, tmp_path):
        eingang, ziel, pfade = self._abgelegt(tmp_path)

        storage.ablage_zurueck_in_eingang(pfade, ["scan.jpg"], eingang, ziel)

        assert ziel.is_dir()
        assert list(ziel.iterdir()) == []  # Absender-/Jahr-Ordner weg

    def test_ordner_mit_weiteren_dateien_bleibt_bestehen(self, tmp_path):
        eingang, ziel, pfade = self._abgelegt(tmp_path)
        nachbar = pfade[0].parent / "andere.pdf"
        nachbar.write_bytes(b"x")

        storage.ablage_zurueck_in_eingang(pfade, ["scan.jpg"], eingang, ziel)

        assert nachbar.is_file()

    def test_namenskollision_im_eingang_ueberschreibt_nichts(self, tmp_path):
        eingang, ziel, pfade = self._abgelegt(tmp_path)
        (eingang / "scan.jpg").write_bytes(b"NEUE DATEI MIT GLEICHEM NAMEN")

        zurueck = storage.ablage_zurueck_in_eingang(pfade, ["scan.jpg"], eingang, ziel)

        assert zurueck == [eingang / "scan_2.jpg"]
        assert (eingang / "scan.jpg").read_bytes() == b"NEUE DATEI MIT GLEICHEM NAMEN"

    def test_mehrseitiges_dokument_kommt_komplett_zurueck(self, tmp_path):
        eingang, ziel, pfade = self._abgelegt(tmp_path, namen=("a.jpg", "b.jpg"))

        zurueck = storage.ablage_zurueck_in_eingang(pfade, ["a.jpg", "b.jpg"], eingang, ziel)

        assert sorted(p.name for p in zurueck) == ["a.jpg", "b.jpg"]

    def test_fehlende_datei_bricht_ab_und_laesst_alles_unangetastet(self, tmp_path):
        eingang, ziel, pfade = self._abgelegt(tmp_path, namen=("a.jpg", "b.jpg"))
        pfade[1].unlink()  # vom Nutzer gelöscht

        with pytest.raises(storage.StorageError, match="Nicht mehr am Ablageort"):
            storage.ablage_zurueck_in_eingang(pfade, ["a.jpg", "b.jpg"], eingang, ziel)

        assert pfade[0].is_file()  # nichts halb verschoben
        assert not (eingang / "a.jpg").exists()

    def test_fehler_mitten_drin_rollt_bereits_verschobenes_zurueck(self, tmp_path, monkeypatch):
        eingang, ziel, pfade = self._abgelegt(tmp_path, namen=("a.jpg", "b.jpg"))
        echtes_move = storage.shutil.move
        aufrufe = []

        def move_mit_fehler(quelle, ziel_pfad):
            aufrufe.append(quelle)
            if len(aufrufe) == 2:
                raise OSError("gesperrt")
            return echtes_move(quelle, ziel_pfad)

        monkeypatch.setattr(storage.shutil, "move", move_mit_fehler)

        with pytest.raises(storage.StorageError, match="gesperrt"):
            storage.ablage_zurueck_in_eingang(pfade, ["a.jpg", "b.jpg"], eingang, ziel)

        monkeypatch.setattr(storage.shutil, "move", echtes_move)
        assert all(p.is_file() for p in pfade)  # beide wieder am Ablageort

    def test_aufraeumen_geht_nie_ueber_den_zielordner_hinaus(self, tmp_path):
        eingang, ziel, pfade = self._abgelegt(tmp_path)

        storage.ablage_zurueck_in_eingang(pfade, ["scan.jpg"], eingang, ziel)

        assert tmp_path.is_dir() and eingang.is_dir()
