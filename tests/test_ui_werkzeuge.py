"""Werkzeuge der Oberfläche, ohne Modell, Netz und Papierkorb."""
from __future__ import annotations

import base64
import json
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import pytest
from PIL import Image

import bildbearbeitung
import dokumente_scan
import duplikate
import fristen_scan
import hintergrund
import ui_fenster
import ui_werkzeuge
from bildbearbeitung import BildFehler
from database import Database
from extraction import ExtractionError, ExtractionResult
from storage import StorageError
from ui_daten import Uebersicht, UiFehler
from ui_update import Aktualisierung
from ui_werkzeuge import Werkzeuge
from update_check import UpdateFehler, UpdateInfo, UpdatePruefung

SPAETER = (date.today() + timedelta(days=30)).isoformat()


def _foto(pfad: Path, groesse=(200, 100)) -> Path:
    bild = Image.new("RGB", groesse, "white")
    bild.paste((255, 0, 0), (0, 0, 20, 20))  # rote Ecke oben links
    bild.save(pfad)
    return pfad


def _weg(pfade) -> None:
    for p in pfade:
        Path(p).unlink()


class TestBild:
    def test_drehen_im_uhrzeigersinn(self):
        bild = Image.new("RGB", (200, 100), "white")
        bild.paste((255, 0, 0), (0, 0, 20, 20))

        gedreht = bildbearbeitung.anwenden(bild, 90, None)

        assert gedreht.size == (100, 200) and gedreht.getpixel((95, 5)) == (255, 0, 0)

    def test_rechteck_in_beliebiger_richtung(self):
        bild = Image.new("RGB", (200, 100), "white")

        teil = bildbearbeitung.anwenden(bild, 0, {"art": "rechteck", "punkte": [[0.75, 0.9], [0.25, 0.1]]})

        assert teil.size == (100, 80)

    def test_vier_eckpunkte(self):
        bild = Image.new("RGB", (200, 100), "white")
        ecken = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]

        teil = bildbearbeitung.anwenden(bild, 0, {"art": "vier", "punkte": ecken})

        assert abs(teil.width - 160) <= 2 and abs(teil.height - 80) <= 2

    @pytest.mark.parametrize("drehung, auswahl", [
        (45, None),
        (0, {"art": "rechteck", "punkte": [[0.5, 0.5], [0.5, 0.5]]}),
        (0, {"art": "rechteck", "punkte": [[0, 0], [2, 1]]}),
        (0, {"art": "vier", "punkte": [[0, 0], [1, 0], [1, 1]]}),
        (0, {"art": "kreis", "punkte": []}),
        (0, {"art": "rechteck"}),
    ])
    def test_ungueltig(self, drehung, auswahl):
        with pytest.raises(BildFehler):
            bildbearbeitung.anwenden(Image.new("RGB", (200, 100)), drehung, auswahl)

    @pytest.mark.parametrize("endung", [".jpg", ".png", ".heic", ".webp"])
    def test_datei_original_geht_in_den_papierkorb(self, tmp_path, endung):
        pfad = _foto(tmp_path / "x.png")
        if endung != ".png":
            bildbearbeitung._oeffne(pfad).save(pfad.with_suffix(endung))
            pfad = pfad.with_suffix(endung)
        gesehen: list[tuple[str, tuple]] = []

        def papierkorb(pfade):
            with Image.open(pfade[0]) as alt:
                gesehen.append((pfade[0].name, alt.size))
            _weg(pfade)

        bildbearbeitung.bearbeite_datei(pfad, 90, None, papierkorb)

        with Image.open(pfad) as neu:
            assert neu.size == (100, 200)
        assert gesehen == [(pfad.name, (200, 100))] and not list(tmp_path.glob(".briefly-bild-*"))

    def test_ohne_papierkorb_bleibt_alles(self, tmp_path):
        pfad = _foto(tmp_path / "x.png")
        vorher = pfad.read_bytes()

        def kaputt(_pfade):
            raise StorageError("gesperrt")

        with pytest.raises(BildFehler, match="nichts geändert"):
            bildbearbeitung.bearbeite_datei(pfad, 90, None, kaputt)
        assert pfad.read_bytes() == vorher and list(tmp_path.iterdir()) == [pfad]

    def test_nichts_zu_tun_und_falsche_art(self, tmp_path):
        with pytest.raises(BildFehler):
            bildbearbeitung.bearbeite_datei(_foto(tmp_path / "x.png"), 360, None, _weg)
        with pytest.raises(BildFehler):
            bildbearbeitung.vorschau(tmp_path / "x.pdf")
        (tmp_path / "kaputt.jpg").write_bytes(b"kein bild")
        with pytest.raises(BildFehler):
            bildbearbeitung.vorschau(tmp_path / "kaputt.jpg")

    def test_vorschau(self, tmp_path):
        assert bildbearbeitung.vorschau(_foto(tmp_path / "x.png")).startswith("data:image/jpeg;base64,")


@pytest.fixture
def ordner(isolierte_umgebung) -> Path:
    for name in ("Eingang", "Archiv"):
        (isolierte_umgebung / name).mkdir()
    (isolierte_umgebung / "settings.json").write_text(json.dumps({
        "eingangsordner": str(isolierte_umgebung / "Eingang"), "zielordner": str(isolierte_umgebung / "Archiv"),
    }), encoding="utf-8")
    return isolierte_umgebung


class TestHineinziehen:
    def test_legt_ab_ohne_zu_ueberschreiben(self, ordner):
        u = Uebersicht(Database())
        (ordner / "Eingang" / "brief.pdf").write_bytes(b"alt")

        name = u.datei_aus_inhalt("brief.pdf", b"neu")

        assert name != "brief.pdf" and (ordner / "Eingang" / name).read_bytes() == b"neu"
        assert (ordner / "Eingang" / "brief.pdf").read_bytes() == b"alt"
        assert not list((ordner / "Eingang").glob(".briefly-ablage-*"))

    @pytest.mark.parametrize("name", ["..\\..\\boese.pdf", "../../boese.pdf", "C:\\Windows\\boese.pdf", ".boese.pdf"])
    def test_pfade_werden_ignoriert(self, ordner, name):
        neu = Uebersicht(Database()).datei_aus_inhalt(name, b"x")

        assert neu == "boese.pdf" and (ordner / "Eingang" / neu).is_file()

    @pytest.mark.parametrize("name, inhalt", [("virus.exe", b"x"), ("leer.pdf", b""), ("", b"x")])
    def test_abgelehnt(self, ordner, name, inhalt):
        with pytest.raises(UiFehler):
            Uebersicht(Database()).datei_aus_inhalt(name, inhalt)
        assert not list((ordner / "Eingang").iterdir())

    def test_zu_gross(self, ordner, monkeypatch):
        import ui_daten

        monkeypatch.setattr(ui_daten, "MAX_ABLEGEN_BYTES", 3)
        with pytest.raises(UiFehler, match="zu groß"):
            Uebersicht(Database()).datei_aus_inhalt("x.pdf", b"1234")

    def test_bruecke(self, ordner):
        bruecke = ui_fenster.Bruecke(Uebersicht(Database()))

        assert bruecke.datei_ablegen("a.pdf", base64.b64encode(b"x").decode()) == {"ok": True, "datei": "a.pdf"}
        assert bruecke.datei_ablegen("b.pdf", "kein base64!")["ok"] is False


class Erkennung:
    def __init__(self, bereit: bool = True) -> None:
        self.bereit = bereit
        self.volltext = 0

    def volltext_starten(self) -> None:
        self.volltext += 1


class Umgebung:
    def __init__(self, ordner: Path) -> None:
        self.ziel = ordner / "Archiv"
        self.db = Database()
        self.gesichert = 0
        self.eingang = Erkennung()
        self.w = Werkzeuge(self.db, self._sichern, self.eingang)

    def _sichern(self) -> None:
        self.gesichert += 1

    def datei(self, pfad: str, inhalt: bytes = b"x") -> Path:
        ziel = self.ziel / pfad
        ziel.parent.mkdir(parents=True, exist_ok=True)
        ziel.write_bytes(inhalt)
        return ziel

    def fertig(self) -> dict:
        self.w.thread.join(10)
        assert not self.w.thread.is_alive()
        return self.w.stand()


@pytest.fixture
def w(ordner, monkeypatch):
    monkeypatch.setattr(ui_werkzeuge.kalender_sync, "frist_synchronisieren", lambda *_a: None)
    monkeypatch.setattr(ui_werkzeuge.kalender_sync, "frist_entfernen", lambda *_a: None)
    return Umgebung(ordner)


def _kandidat(klasse, pfad: Path, **daten):
    return klasse(pfad, {"absender": "Amt", "betreff": "Bescheid", "datum": "2026-03-04", "kategorie": "Behoerde",
                         "hat_frist": True, "frist_datum": SPAETER, "frist_art": "Zahlungsfrist", **daten})


class TestEinlesen:
    def test_finden_und_uebernehmen(self, w, monkeypatch):
        pfad = w.datei("Amt/2026/brief.pdf")
        monkeypatch.setattr(dokumente_scan, "kandidaten_suchen",
                            lambda *_a, **_k: [_kandidat(dokumente_scan.DokumentKandidat, pfad, konfidenz=0.2)])
        w.w.einlesen_starten()
        fund = w.fertig()["funde"][0]
        assert fund["ort"] == "Amt / 2026 / brief.pdf" and fund["unsicher"] and w.gesichert == 0

        w.w.uebernehmen(fund["id"], {**fund["felder"], "absender": "Bauamt"})

        dok = w.db.alle_dokumente()[0]
        assert dok.absender == "Bauamt" and Path(dok.zielpfad) == pfad and pfad.is_file()
        assert [f.frist_datum for f in w.db.fristen_fuer_dokument(dok.id)] == [SPAETER]
        assert w.gesichert == 1 and w.eingang.volltext == 1 and w.w.stand()["funde"] == []
        with pytest.raises(UiFehler):
            w.w.uebernehmen(fund["id"], fund["felder"])

    def test_ungueltige_angaben_bleiben_offen(self, w, monkeypatch):
        pfad = w.datei("a.pdf")
        monkeypatch.setattr(dokumente_scan, "kandidaten_suchen",
                            lambda *_a, **_k: [_kandidat(dokumente_scan.DokumentKandidat, pfad)])
        w.w.einlesen_starten()
        fund = w.fertig()["funde"][0]

        with pytest.raises(UiFehler):
            w.w.uebernehmen(fund["id"], {**fund["felder"], "frist_datum": "morgen"})
        assert w.db.alle_dokumente() == [] and len(w.w.stand()["funde"]) == 1
        w.w.ueberspringen(fund["id"])
        assert w.w.stand()["funde"] == []

    def test_folgeseiten_sind_keine_funde(self, w, monkeypatch):
        erste = w.datei("Amt/2026/brief.jpg")
        zweite = w.datei("Amt/2026/brief_Seite2.jpg")
        w.db.add_dokument(["a.jpg", "b.jpg"], str(erste), {"absender": "Amt"}, provider="ollama")
        monkeypatch.setattr(ui_werkzeuge, "dokument_seitenpfade", lambda *_a: [erste, zweite])
        monkeypatch.setattr(dokumente_scan, "kandidaten_suchen",
                            lambda *_a, **_k: [_kandidat(dokumente_scan.DokumentKandidat, zweite)])

        w.w.einlesen_starten()

        assert w.fertig()["funde"] == []

    def test_ohne_erkennung(self, w):
        w.eingang.bereit = False
        for starten in (w.w.einlesen_starten, w.w.fristen_starten):
            with pytest.raises(UiFehler, match="Erkennung"):
                starten()

    def test_ohne_zielordner(self, w, ordner):
        (ordner / "settings.json").write_text("{}", encoding="utf-8")
        with pytest.raises(UiFehler, match="Zielordner"):
            w.w.einlesen_starten()


class TestFristenScan:
    def test_finden_und_uebernehmen(self, w, monkeypatch):
        pfad = w.datei("Amt/2026/brief.pdf")
        ordner: list[Path] = []

        def suchen(_db, wo, **_k):
            ordner.append(Path(wo))
            return [_kandidat(fristen_scan.FristKandidat, pfad)]

        monkeypatch.setattr(fristen_scan, "kandidaten_suchen", suchen)
        w.w.fristen_starten("Amt")
        fund = w.fertig()["funde"][0]
        assert ordner == [w.ziel / "Amt"]

        with pytest.raises(UiFehler, match="Fristdatum"):
            w.w.uebernehmen(fund["id"], {**fund["felder"], "frist_datum": ""})
        w.w.uebernehmen(fund["id"], fund["felder"])

        assert [(f.frist_datum, f.frist_art) for f in w.db.alle_fristen()] == [(SPAETER, "Zahlungsfrist")]

    def test_nur_vorhandene_absender(self, w):
        w.datei("Amt/2026/brief.pdf")
        with pytest.raises(UiFehler):
            w.w.fristen_starten("..")

    def test_abbrechen_und_nur_eine_aufgabe(self, w, monkeypatch):
        weiter = threading.Event()

        def suchen(_db, _wo, status_cb, **_k):
            weiter.wait(5)
            status_cb(1, 1, "x.pdf")
            return []

        monkeypatch.setattr(fristen_scan, "kandidaten_suchen", suchen)
        w.w.fristen_starten()
        with pytest.raises(UiFehler, match="läuft schon"):
            w.w.duplikate_starten()
        w.w.abbrechen()
        weiter.set()

        stand = w.fertig()
        assert stand["text"] == "Abgebrochen." and not stand["laeuft"] and not stand["fehler"]

    def test_fehler_wird_gemeldet(self, w, monkeypatch):
        def kaputt(*_a, **_k):
            raise RuntimeError("Modell weg")

        monkeypatch.setattr(fristen_scan, "kandidaten_suchen", kaputt)
        w.w.fristen_starten()

        assert "Modell weg" in w.fertig()["fehler"]


class TestTermineNachpruefen:
    def _dokument(self, w, name: str, betreff: str, text: str = "", **frist) -> int:
        pfad = w.datei(f"Amt/2026/{name}.pdf")
        nummer = w.db.add_dokument([f"{name}.pdf"], str(pfad), {"absender": "Amt", "betreff": betreff, "datum": "2026-03-04",
                                   **frist}, provider="ollama")
        if text:
            w.db.speichere_dokument_text(nummer, text, "ocr")
        return nummer

    def _modell(self, monkeypatch, antworten: dict) -> list[str]:
        gesehen: list[str] = []

        def extrahieren(pfad):
            gesehen.append(pfad.stem)
            if antworten.get(pfad.stem) == "kaputt":
                raise ExtractionError("kaputt")
            daten = {"absender": "Falsch gelesen", "hat_frist": True, "frist_datum": SPAETER, "frist_art": "Termin",
                     "termin_uhrzeit": "08:30", "termin_ort": "Raum 1", **antworten.get(pfad.stem, {})}
            return ExtractionResult(data=daten, quelle_datei=pfad)

        monkeypatch.setattr(fristen_scan, "extract_document", extrahieren)
        return gesehen

    def test_nur_moegliche_einladungen_ohne_termin(self, w):
        self._dokument(w, "betreff", "Einladung zum Gespräch")
        self._dokument(w, "text", "Schreiben", text="Bitte kommen Sie am Montag zu uns.")
        self._dokument(w, "rechnung", "Rechnung", text="Ihr Zahlungstermin ist der erste.")
        self._dokument(w, "schon", "Einladung", hat_frist=True, frist_datum=SPAETER, frist_art="Termin")
        weg = self._dokument(w, "weg", "Einladung")
        Path(w.db.get_dokument(weg).zielpfad).unlink()

        assert sorted(Path(d.zielpfad).stem for d in fristen_scan.moegliche_termine(w.db)) == ["betreff", "text"]

    def test_fund_ersetzt_den_falschen_eintrag(self, w, monkeypatch):
        nummer = self._dokument(w, "einladung", "Einladung", hat_frist=True, frist_datum=SPAETER, frist_art="Zahlungsfrist")
        alt = w.db.fristen_fuer_dokument(nummer)[0]
        self._modell(monkeypatch, {})
        w.w.termine_starten()
        stand = w.fertig()
        fund = stand["funde"][0]
        assert stand["text"] == "1 Dokument(e) geprüft, 1 Termin(e) gefunden."
        assert fund["felder"]["absender"] == "Amt" and [b["id"] for b in fund["bisher"]] == [alt.id]

        w.w.uebernehmen(fund["id"], {**fund["felder"], "ersetzen": str(alt.id)})

        fristen = w.db.alle_fristen()
        assert [(f.id, f.frist_art, f.uhrzeit, f.ort) for f in fristen] == [(alt.id, "Termin", "08:30", "Raum 1")]
        assert fristen_scan.moegliche_termine(w.db) == [] and w.gesichert == 1

    def test_zusaetzlich_anlegen_und_fremder_eintrag(self, w, monkeypatch):
        nummer = self._dokument(w, "einladung", "Einladung", hat_frist=True, frist_datum=SPAETER, frist_art="Widerspruchsfrist")
        fremd = w.db.add_frist("x.pdf", SPAETER)
        self._modell(monkeypatch, {})
        w.w.termine_starten()
        fund = w.fertig()["funde"][0]

        with pytest.raises(UiFehler, match="ersetzt"):
            w.w.uebernehmen(fund["id"], {**fund["felder"], "ersetzen": str(fremd)})
        w.w.uebernehmen(fund["id"], {**fund["felder"], "ersetzen": "0"})

        assert sorted(f.frist_art for f in w.db.fristen_fuer_dokument(nummer)) == ["Termin", "Widerspruchsfrist"]
        assert w.db.frist(fremd).frist_art is None

    def test_keine_termine_und_unlesbares(self, w, monkeypatch):
        self._dokument(w, "frist", "Einladung")
        self._dokument(w, "kaputt", "Einladung")
        self._modell(monkeypatch, {"frist": {"frist_art": "Zahlungsfrist"}, "kaputt": "kaputt"})
        w.w.termine_starten()

        stand = w.fertig()

        assert stand["funde"] == [] and stand["text"].startswith("1 Dokument(e) geprüft, 0 Termin(e)")
        assert "1 ließen sich nicht lesen" in stand["text"] and w.db.alle_fristen() == []

    def test_ohne_kandidaten(self, w):
        w.w.termine_starten()

        assert "Kein abgelegtes Dokument" in w.fertig()["text"]


class TestDuplikate:
    def _zwei(self, w) -> tuple[Path, Path, dict]:
        a = _foto(w.datei("Amt/2026/a.png"))
        b = w.datei("Amt/2026/b.png", a.read_bytes())
        nummer = w.db.add_dokument(["a.png"], str(a), {"absender": "Amt", "hat_frist": True, "frist_datum": SPAETER}, provider="ollama")
        assert nummer
        w.w.duplikate_starten()
        funde = w.fertig()["funde"]
        assert len(funde) == 1 and funde[0]["art"] == "identisch"
        return a, b, funde[0]

    def test_aufraeumen_uebernimmt_fristen(self, w, monkeypatch):
        monkeypatch.setattr(duplikate, "in_papierkorb", _weg)
        a, b, gruppe = self._zwei(w)
        neu = next(e for e in gruppe["eintraege"] if not e["erfasst"])
        assert w.w.pfad(gruppe["id"], neu["schluessel"]) == b

        ergebnis = w.w.duplikate_aufraeumen(gruppe["id"], neu["schluessel"])

        assert ergebnis == {"entfernt": 1, "uebernommeneFristen": 1, "fehler": []}
        assert b.is_file() and not a.exists() and w.gesichert == 1 and w.w.stand()["funde"] == []
        assert [f.frist_datum for f in w.db.alle_fristen()] == [SPAETER]

    def test_unbekannter_eintrag_loescht_nichts(self, w, monkeypatch):
        monkeypatch.setattr(duplikate, "in_papierkorb", _weg)
        a, b, gruppe = self._zwei(w)

        with pytest.raises(UiFehler):
            w.w.duplikate_aufraeumen(gruppe["id"], "d999")
        assert a.exists() and b.exists()

    def test_kein_duplikat_wird_gemerkt(self, w):
        _a, _b, gruppe = self._zwei(w)

        w.w.kein_duplikat(gruppe["id"])
        w.w.duplikate_starten()
        assert w.fertig()["funde"] == []

        w.w.ausnahmen_zuruecksetzen()
        w.w.duplikate_starten()
        assert len(w.fertig()["funde"]) == 1

    def test_bruecke(self, w):
        bruecke = ui_fenster.Bruecke(None, werkzeuge=w.w)

        assert bruecke.werkzeug_starten("duplikate") == {"ok": True}
        w.fertig()
        assert bruecke.werkzeug_stand()["daten"]["art"] == "duplikate"
        assert bruecke.werkzeug_starten("format_c")["ok"] is False
        assert bruecke.fund_bild("f999", 100)["ok"] is False


class TestUpdate:
    def _aktualisierung(self, ergebnis=None, selbst=True, **k) -> Aktualisierung:
        info = UpdateInfo("9.0.0", "https://x", installer_url="https://x/s.exe", installer_name="s.exe",
                          installer_groesse=5 * 1024 ** 2, installer_sha256="0" * 64)
        ergebnis = ergebnis or UpdatePruefung("update", info)
        return Aktualisierung(pruefen=lambda: ergebnis, selbst_moeglich=lambda: selbst, **k)

    @pytest.mark.parametrize("ergebnis, status, text", [
        (UpdatePruefung("aktuell"), "aktuell", "neueste"),
        (UpdatePruefung("fehler", fehler="Kein Netz."), "fehler", "nicht festgestellt"),
    ])
    def test_pruefen(self, ergebnis, status, text):
        a = self._aktualisierung(ergebnis)

        antwort = a.pruefen()

        assert antwort["status"] == status and text in antwort["text"] and a.stand()["version"] == ""

    def test_installieren_beendet_die_app(self):
        ablauf: list = []
        a = self._aktualisierung(herunterladen=lambda _i, fortschritt: fortschritt(1.0) or "s.exe",
                                 installieren=ablauf.append)
        a.beenden = lambda: ablauf.append("ende")
        a.pruefen()
        assert a.stand()["version"] == "9.0.0" and a.stand()["installierbar"] and a.stand()["megabyte"] == 5

        a.installieren()
        a.thread.join(5)

        assert ablauf == ["s.exe", "ende"]

    def test_fehler_beim_laden_laesst_die_app_laufen(self):
        def laden(_info, _fortschritt):
            raise UpdateFehler("Prüfsumme falsch.")

        ablauf: list = []
        a = self._aktualisierung(herunterladen=laden, installieren=ablauf.append)
        a.beenden = lambda: ablauf.append("ende")
        a.pruefen()
        a.installieren()
        a.thread.join(5)

        assert ablauf == [] and a.stand()["fehler"] == "Prüfsumme falsch." and not a.stand()["laeuft"]

    def test_ohne_update_oder_aus_dem_quelltext(self):
        with pytest.raises(UpdateFehler):
            self._aktualisierung().installieren()  # noch nicht geprüft
        a = self._aktualisierung(selbst=False)
        a.pruefen()
        assert a.stand()["installierbar"] is False
        with pytest.raises(UpdateFehler):
            a.installieren()

    def test_download_seite_nur_mit_update(self):
        geoeffnet: list = []
        a = self._aktualisierung()
        bruecke = ui_fenster.Bruecke(None, aktualisierung=a, oeffne_adresse=geoeffnet.append)

        bruecke.update_seite_oeffnen()
        assert geoeffnet == []
        assert bruecke.update_pruefen()["status"] == "update"
        bruecke.update_seite_oeffnen()
        assert geoeffnet == [a.release_seite()] and geoeffnet[0].startswith("https://github.com/")


class TestHintergrund:
    def test_prueft_wiederholt_und_endet(self, monkeypatch):
        pruefungen: list = []
        feed: list = []
        monkeypatch.setattr(hintergrund, "pruefe_und_benachrichtige", pruefungen.append)
        monkeypatch.setattr(hintergrund, "get_kalender_anbindung", lambda: "thunderbird")
        monkeypatch.setattr(hintergrund.kalender_feed, "starten", lambda _db: feed.append("an"))
        monkeypatch.setattr(hintergrund.kalender_feed, "stoppen", lambda: feed.append("aus"))
        h = hintergrund.Hintergrund("db", intervall=0.02)

        h.starten()
        ende = time.time() + 5
        while len(pruefungen) < 2:
            assert time.time() < ende
            time.sleep(0.01)
        h.beenden()
        h.thread.join(2)

        assert not h.thread.is_alive() and feed == ["an", "aus"]

    def test_fehler_beenden_die_schleife_nicht(self, monkeypatch):
        anzahl: list = []

        def kaputt(_db):
            anzahl.append(1)
            raise RuntimeError("x")

        monkeypatch.setattr(hintergrund, "pruefe_und_benachrichtige", kaputt)
        monkeypatch.setattr(hintergrund, "get_kalender_anbindung", lambda: "keine")
        monkeypatch.setattr(hintergrund.kalender_feed, "stoppen", lambda: None)
        h = hintergrund.Hintergrund("db", intervall=0.02)
        h.starten()
        ende = time.time() + 5
        while len(anzahl) < 2:
            assert time.time() < ende
            time.sleep(0.01)
        h.beenden()
