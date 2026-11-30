"""Oberfläche: Daten, Aktionen und die Brücke zur Seite (ohne echtes Fenster)."""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pymupdf
import pytest

import ui_fenster
from database import Database
from ui_daten import Uebersicht, UiFehler

PROJEKT = Path(__file__).resolve().parent.parent
OK = {"ok": True, "titel": "Erkennung bereit", "detail": "lokal"}


class RuhenderBetrieb:
    class eingang:  # noqa: N801 (steht für eingang.Eingang ohne wartende Dokumente)
        @staticmethod
        def eintraege():
            return []

    @staticmethod
    def stand():
        return {"art": "pausiert", "text": "", "hilfe": False, "anfragen": 0}


def _in_tagen(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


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
        self.ui = Uebersicht(self.db)

    def ablegen(self, name: str, frist_tage: int | None = None, **daten):
        datei = self.ziel / name
        datei.write_bytes(b"x")
        extraktion = {"absender": "Amt Beispiel", "betreff": name, "kategorie": "Behoerde", **daten}
        if frist_tage is not None:
            extraktion.update(hat_frist=True, frist_datum=_in_tagen(frist_tage), frist_art="Zahlungsfrist")
        dok = self.db.add_dokument([str(datei)], str(datei), extraktion, provider="ollama")
        return dok, datei


@pytest.fixture
def umgebung(isolierte_umgebung):
    return Umgebung(isolierte_umgebung)


class TestDaten:
    def test_leer(self, umgebung):
        daten = umgebung.ui.daten(OK)

        assert daten["gesamt"] == 0 and daten["fristen"] == [] and daten["wartend"] == []
        assert daten["sicherung"] is None and daten["erkennung"] == OK
        assert len(daten["monate"]) == 6 and daten["monate"][-1]["monat"] == date.today().strftime("%Y-%m")

    def test_dokumente_und_offene_fristen(self, umgebung):
        for i in range(5):
            umgebung.ablegen(f"brief{i}.pdf", frist_tage=i if i < 2 else None)
        umgebung.db.markiere_erledigt(umgebung.db.alle_fristen()[0].id)

        daten = umgebung.ui.daten(OK)

        assert daten["gesamt"] == 5 and daten["monate"][-1]["anzahl"] == 5
        assert len(daten["zuletzt"]) == 4 and daten["zuletzt"][0]["abgelegt"] == date.today().isoformat()
        [frist] = daten["fristen"]
        assert frist["absender"] == "Amt Beispiel" and frist["betreff"].startswith("brief")
        assert "pfad" not in json.dumps(daten) and str(umgebung.ziel) not in json.dumps(daten)

    def test_unlesbares_fristdatum(self, umgebung):
        umgebung.ablegen("a.pdf", frist_tage=1)
        umgebung.db.update_frist(umgebung.db.alle_fristen()[0].id, {"frist_datum": "irgendwann"})

        assert umgebung.ui.daten(OK)["fristen"][0]["datum"] is None

    def test_monate_ueber_den_jahreswechsel(self, umgebung):
        monate = [m["monat"] for m in umgebung.ui.daten(OK, heute=date(2026, 2, 10))["monate"]]

        assert monate == ["2025-09", "2025-10", "2025-11", "2025-12", "2026-01", "2026-02"]

    def test_wartende_dateien_neueste_zuerst_mit_seitenzahl(self, umgebung):
        pdf = pymupdf.open()
        for _ in range(3):
            pdf.new_page()
        pdf.save(umgebung.eingang / "stapel.pdf")
        (umgebung.eingang / "foto.jpg").write_bytes(b"x")
        (umgebung.eingang / "notiz.txt").write_bytes(b"x")
        os.utime(umgebung.eingang / "foto.jpg", (1_000_000, 1_000_000))

        daten = umgebung.ui.daten(OK)

        assert daten["wartendGesamt"] == 2
        assert [w["datei"] for w in daten["wartend"]] == ["stapel.pdf", "foto.jpg"]
        assert daten["wartend"][0]["seiten"] == 3 and daten["wartend"][0]["pdf"]

    def test_hoechstens_sechs_wartende_gezaehlt_werden_alle(self, umgebung):
        for i in range(8):
            (umgebung.eingang / f"foto{i}.jpg").write_bytes(b"x")

        daten = umgebung.ui.daten(OK)

        assert len(daten["wartend"]) == 6 and daten["wartendGesamt"] == 8

    def test_letzte_sicherung(self, umgebung):
        ordner = umgebung.ordner / "backups"
        ordner.mkdir()
        (ordner / "auto.db").write_bytes(b"x")

        assert umgebung.ui.daten(OK)["sicherung"].startswith("heute, ")


class TestAktionen:
    def test_erledigen_sichert_vorher_und_laesst_sich_zuruecknehmen(self, umgebung):
        umgebung.ablegen("a.pdf", frist_tage=3)
        umgebung.ablegen("b.pdf", frist_tage=4)
        erste, zweite = (f.id for f in umgebung.db.alle_fristen())

        umgebung.ui.setze_erledigt([erste], True)
        umgebung.ui.setze_erledigt([zweite], True)

        sicherungen = list((umgebung.ordner / "backups").glob("vor-neue-oberflaeche-*.db"))
        assert len(sicherungen) == 1
        assert [f.erledigt for f in Database(sicherungen[0]).alle_fristen()] == [False, False]
        assert umgebung.db.alle_fristen(nur_offene=True) == []
        umgebung.ui.setze_erledigt([erste], False)
        assert [f.id for f in umgebung.db.alle_fristen(nur_offene=True)] == [erste]

    def test_ohne_sicherung_wird_nichts_geaendert(self, umgebung, monkeypatch):
        import backup

        umgebung.ablegen("a.pdf", frist_tage=3)
        monkeypatch.setattr(backup, "sichern_nach", lambda *_: (_ for _ in ()).throw(backup.SicherungsFehler("voll")))

        with pytest.raises(UiFehler, match="nichts geändert"):
            umgebung.ui.setze_erledigt([umgebung.db.alle_fristen()[0].id], True)

        assert len(umgebung.db.alle_fristen(nur_offene=True)) == 1

    def test_pfade_kommen_aus_der_datenbank(self, umgebung):
        dok, datei = umgebung.ablegen("a.pdf", frist_tage=3)

        assert umgebung.ui.pfad_zum_dokument(dok) == datei
        assert umgebung.ui.pfad_zur_frist(umgebung.db.alle_fristen()[0].id) == datei

    def test_fehlende_oder_fremde_dateien_werden_nicht_geoeffnet(self, umgebung):
        dok, datei = umgebung.ablegen("a.pdf")
        programm, _ = umgebung.ablegen("boese.exe")
        datei.unlink()

        for kennung, meldung in ((dok, "nicht mehr"), (programm, "Dateiart"), (999, "gibt es nicht")):
            with pytest.raises(UiFehler, match=meldung):
                umgebung.ui.pfad_zum_dokument(kennung)

    def test_eingang_nur_eigene_dateien(self, umgebung):
        (umgebung.eingang / "foto.jpg").write_bytes(b"x")
        umgebung.ablegen("a.pdf")

        assert umgebung.ui.pfad_im_eingang("foto.jpg") == umgebung.eingang / "foto.jpg"
        for name in ("../Archiv/a.pdf", str(umgebung.ziel / "a.pdf"), "a.pdf"):
            with pytest.raises(UiFehler):
                umgebung.ui.pfad_im_eingang(name)

    def test_dateien_hinzufuegen_ueberschreibt_nichts(self, umgebung):
        (umgebung.eingang / "brief.pdf").write_bytes(b"alt")
        quelle = umgebung.ordner / "brief.pdf"
        quelle.write_bytes(b"neu")
        text = umgebung.ordner / "x.txt"
        text.write_bytes(b"x")

        kopiert, uebersprungen = umgebung.ui.dateien_in_den_eingang([quelle, text])

        assert (kopiert, uebersprungen) == (1, ["x.txt"])
        assert (umgebung.eingang / "brief.pdf").read_bytes() == b"alt"
        assert sorted(p.read_bytes() for p in umgebung.eingang.iterdir()) == [b"alt", b"neu"]
        assert quelle.exists()


class TestFristenSeite:
    def _drei(self, umgebung) -> list[int]:
        for name, tage in (("a.pdf", -400), ("b.pdf", -2), ("c.pdf", 9)):
            umgebung.ablegen(name, frist_tage=tage)
        return [f.id for f in sorted(umgebung.db.alle_fristen(), key=lambda f: f.frist_datum)]

    def test_liste_enthaelt_auch_erledigte_und_fehlende_dateien(self, umgebung):
        alt, _, neu = self._drei(umgebung)
        umgebung.db.markiere_erledigt(neu)
        (umgebung.ziel / "a.pdf").unlink()

        daten = umgebung.ui.fristen()
        nach_id = {f["id"]: f for f in daten["fristen"]}

        assert len(nach_id) == 3 and "Zahlungsfrist" in daten["arten"]
        assert nach_id[neu]["erledigt"] and not nach_id[alt]["erledigt"]
        assert not nach_id[alt]["datei"] and nach_id[neu]["datei"]
        assert nach_id[alt]["dateiname"] == "a.pdf"
        assert str(umgebung.ziel) not in json.dumps(daten)

    def test_mehrere_auf_einmal_mit_einer_sicherung(self, umgebung):
        ids = self._drei(umgebung)

        umgebung.ui.setze_erledigt(ids[:2], True)

        assert [f.id for f in umgebung.db.alle_fristen(nur_offene=True)] == ids[2:]
        assert len(list((umgebung.ordner / "backups").glob("vor-neue-oberflaeche-*.db"))) == 1
        umgebung.ui.setze_erledigt(ids[:2], False)
        assert len(umgebung.db.alle_fristen(nur_offene=True)) == 3

    @pytest.mark.parametrize("auswahl", [[], [1, 999]])
    def test_leere_oder_ungueltige_auswahl_aendert_nichts(self, umgebung, auswahl):
        self._drei(umgebung)

        with pytest.raises(UiFehler):
            umgebung.ui.setze_erledigt(auswahl, True)

        assert len(umgebung.db.alle_fristen(nur_offene=True)) == 3

    def test_bearbeiten(self, umgebung):
        erste = self._drei(umgebung)[0]

        umgebung.ui.speichere_frist(erste, "  Neues Amt ", "2027-01-31", "Widerspruchsfrist")

        frist = umgebung.db.frist(erste)
        assert (frist.absender, frist.frist_datum, frist.frist_art) == ("Neues Amt", "2027-01-31", "Widerspruchsfrist")
        assert list((umgebung.ordner / "backups").glob("vor-neue-oberflaeche-*.db"))

    def test_bearbeiten_leere_angaben_und_unbekannte_alte_art(self, umgebung):
        erste = self._drei(umgebung)[0]
        umgebung.db.update_frist(erste, {"frist_art": "Alte Art"})

        umgebung.ui.speichere_frist(erste, "", "2027-01-31", "Alte Art")
        assert umgebung.db.frist(erste).frist_art == "Alte Art" and umgebung.db.frist(erste).absender is None

        umgebung.ui.speichere_frist(erste, "", "2027-01-31", "")
        assert umgebung.db.frist(erste).frist_art is None

    @pytest.mark.parametrize("absender, datum, art, meldung", [
        ("x", "31.01.2027", "", "Datum"),
        ("x", "2027-02-30", "", "Datum"),
        ("x", "", "", "Datum"),
        ("x", "2027-01-31", "Erfunden", "Fristart"),
        ("x" * 201, "2027-01-31", "", "Absender"),
    ])
    def test_bearbeiten_lehnt_ungueltiges_ab(self, umgebung, absender, datum, art, meldung):
        erste = self._drei(umgebung)[0]
        vorher = umgebung.db.frist(erste)

        with pytest.raises(UiFehler, match=meldung):
            umgebung.ui.speichere_frist(erste, absender, datum, art)

        assert umgebung.db.frist(erste) == vorher

    def test_kalender_auswahl(self, umgebung):
        ids = self._drei(umgebung)
        umgebung.db.markiere_erledigt(ids[0])
        umgebung.db.update_frist(ids[1], {"frist_datum": "unklar"})

        offene, uebersprungen = umgebung.ui.fristen_fuer_kalender()
        gewaehlt, _ = umgebung.ui.fristen_fuer_kalender([ids[0]])

        assert [f.id for f in offene] == [ids[2]] and uebersprungen == 1
        assert [f.id for f in gewaehlt] == [ids[0]]
        with pytest.raises(UiFehler, match="lesbarem Datum"):
            umgebung.ui.fristen_fuer_kalender([ids[1]])

    def test_kalender_datei_ueber_die_bruecke(self, umgebung):
        self._drei(umgebung)
        ziel = umgebung.ordner / "alle.ics"

        class Fenster:
            vorschlag = None

            def create_file_dialog(self, art, save_filename, file_types):
                Fenster.vorschlag = save_filename
                return (str(ziel),)

        bruecke = ui_fenster.Bruecke(umgebung.ui)
        bruecke._fenster = Fenster()

        antwort = bruecke.fristen_kalender(None)

        assert antwort == {"ok": True, "meldung": "3 Termine gespeichert: alle.ics"}
        assert Fenster.vorschlag == "briefly_fristen.ics"
        assert ziel.read_text(encoding="utf-8").count("BEGIN:VEVENT") == 3


class TestBruecke:
    def _bruecke(self, umgebung):
        geoeffnet: list[Path] = []
        erkennung = ui_fenster.ErkennungsStatus(pruefen=lambda: OK)
        bruecke = ui_fenster.Bruecke(
            umgebung.ui, oeffnen=geoeffnet.append, erkennung=erkennung, betrieb=RuhenderBetrieb()
        )
        return bruecke, geoeffnet

    def test_antworten(self, umgebung):
        dok, datei = umgebung.ablegen("a.pdf")
        bruecke, geoeffnet = self._bruecke(umgebung)

        assert bruecke.uebersicht()["daten"]["gesamt"] == 1
        assert bruecke.dokument_oeffnen(str(dok)) == {"ok": True}
        assert geoeffnet == [datei]
        assert bruecke.frist_oeffnen(5) == {"ok": False, "meldung": "Diese Frist gibt es nicht mehr."}

    def test_unerwarteter_fehler_wird_zur_meldung(self, umgebung):
        bruecke, _ = self._bruecke(umgebung)

        antwort = bruecke.dokument_oeffnen("keine Zahl")

        assert antwort["ok"] is False and "Protokoll" in antwort["meldung"]

    def test_status_blockiert_nicht_und_zieht_nach(self):
        status = ui_fenster.ErkennungsStatus(pruefen=lambda: OK)

        erster = status.aktuell()
        status.thread.join(5)

        assert erster["offen"] is True
        assert status.aktuell() == OK

    def test_seite_und_bruecke_passen_zusammen(self, umgebung):
        """Jede Funktion, die die Seite aufruft, gibt es in der App und im Browser-Entwurf."""
        skripte = {p.name: p.read_text(encoding="utf-8") for p in (PROJEKT / "ui").glob("*.js")}
        entwurf = skripte.pop("beispieldaten.js")
        seite = "\n".join(skripte.values())
        aufrufe = set(re.findall(r'(?:aktion|rufe)\("(\w+)"', seite)) | set(re.findall(r"\bapi\.(\w+)\(", seite))
        aufrufe |= set(re.findall(r'"(eingang_(?:pausieren|fortsetzen))"', seite))  # Knöpfe der Betriebsanzeige
        aufrufe |= set(re.findall(r'"((?:icloud|mail)_(?:testen|speichern|abmelden|alle_senden))"', seite))  # Handy-Knöpfe

        bruecke, _ = self._bruecke(umgebung)
        assert {"uebersicht", "fristen", "frist_speichern", "fristen_erledigt", "fristen_kalender"} <= aufrufe
        assert {"eingang_stand", "eintrag_ablegen", "eintrag_aufteilen", "ablage_zurueck", "eingang_fortsetzen"} <= aufrufe
        assert {"archiv", "archiv_suche", "archiv_speichern", "archiv_entfernen", "ordner_zusammenfuehren"} <= aufrufe
        assert {"einstellungen", "einstellungen_speichern", "mail_speichern", "icloud_speichern", "sicherung_waehlen"} <= aufrufe
        for name in aufrufe:
            assert callable(getattr(bruecke, name, None)), name
            assert f"{name}:" in entwurf, name
        assert ui_fenster.KENNUNG in seite
        assert "innerHTML" not in seite

    def test_jedes_skript_und_symbol_der_seite_gibt_es(self):
        html = (PROJEKT / "ui" / "index.html").read_text(encoding="utf-8")
        seite = html + "".join(p.read_text(encoding="utf-8") for p in (PROJEKT / "ui").glob("*.js"))

        for skript in re.findall(r'<script src="([^"]+)"', html):
            assert (PROJEKT / "ui" / skript).is_file(), skript
        symbole = set(re.findall(r'id="i-([a-z]+)"', html))
        benutzt = set(re.findall(r'href="#i-([a-z]+)"', html)) | set(re.findall(r'symbol\("([a-z]+)"\)', seite))
        assert benutzt <= symbole, benutzt - symbole
        kennungen = set(re.findall(r'id="([\w-]+)"', seite))  # auch von den Skripten erzeugte Elemente
        gesucht = set(re.findall(r'\$\("#([\w-]+)"\)', seite))
        erzeugt = set(re.findall(r'id: "([\w-]+)"', seite))
        assert gesucht <= kennungen | erzeugt, gesucht - kennungen - erzeugt


class TestSicherungVorDemStart:
    def test_sichert_und_laesst_die_einstellungen_unveraendert(self, umgebung):
        einstellungen = umgebung.ordner / "settings.json"
        daten = json.loads(einstellungen.read_text(encoding="utf-8"))
        einstellungen.write_text(json.dumps({**daten, "zuletzt_genutzte_version": "0.9.0"}), encoding="utf-8")
        vorher = einstellungen.read_bytes()

        ui_fenster.vor_dem_start_sichern()

        sicherungen = sorted(p.name for p in (umgebung.ordner / "backups").glob("*.db"))
        assert sicherungen == [f"auto-{date.today().isoformat()}.db", "vor-update-0.9.0.db"]
        assert einstellungen.read_bytes() == vorher


class TestDatenordner:
    def test_gewuenschter_ordner_gewinnt(self, tmp_path):
        assert ui_fenster.datenordner_bestimmen(str(tmp_path)) == tmp_path

    def test_installierte_app_sonst_projektordner(self, tmp_path, monkeypatch):
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        ohne = ui_fenster.datenordner_bestimmen(None)
        installiert = tmp_path / "Programs" / "Briefly"
        installiert.mkdir(parents=True)
        (installiert / "briefly.db").write_bytes(b"x")

        assert ohne == PROJEKT
        assert ui_fenster.datenordner_bestimmen(None) == installiert
