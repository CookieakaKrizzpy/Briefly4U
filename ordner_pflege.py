"""Absender-Ordner zusammenführen oder umbenennen und die Datenbank nach
Änderungen im Explorer wieder abgleichen.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from database import Database
from storage import ordner_umbenennen_oder_zusammenfuehren


def absender_ordner_auflisten(zielordner: str | Path) -> dict[str, list[str]]:
    """{Absender: [Jahr, ...]} für alle vorhandenen Ordner unter zielordner -
    Grundlage für die "Ordner verwalten"-Ansicht und den Fristen-Scan."""
    zielordner = Path(zielordner)
    ergebnis: dict[str, list[str]] = {}
    if not zielordner.is_dir():
        return ergebnis
    for absender_ordner in sorted((p for p in zielordner.iterdir() if p.is_dir()), key=lambda p: p.name):
        jahre = sorted(p.name for p in absender_ordner.iterdir() if p.is_dir())
        if jahre:
            ergebnis[absender_ordner.name] = jahre
    return ergebnis


def alle_jahre_auflisten(zielordner: str | Path) -> list[str]:
    """Alle Jahresordner über alle Absender."""
    jahre: set[str] = set()
    for jahr_liste in absender_ordner_auflisten(zielordner).values():
        jahre.update(jahr_liste)
    return sorted(jahre)


def zusammenfuehren(
    db: Database, zielordner: str | Path, quell_absender_liste: list[str], neuer_absender: str
) -> int:
    """Führt Absender-Ordner zusammen und liefert die Zahl verschobener Dateien."""
    verschoben = ordner_umbenennen_oder_zusammenfuehren(zielordner, quell_absender_liste, neuer_absender)
    for alter_pfad, neuer_pfad in verschoben:
        db.aktualisiere_pfad_und_absender(str(alter_pfad), str(neuer_pfad), neuer_absender)
    return len(verschoben)


@dataclass
class AbgleichErgebnis:
    aktualisiert: int = 0
    mehrdeutig: list[str] = field(default_factory=list)
    nicht_gefunden: list[str] = field(default_factory=list)

    @property
    def gesamt_veraendert(self) -> int:
        return self.aktualisiert + len(self.mehrdeutig) + len(self.nicht_gefunden)


def _unter_neuem_absender(pfad: Path, dateien: list[Path], vergeben: set[Path]) -> list[Path]:
    """Findet Dateien, die beim Umbenennen eines Absender-Ordners mit umbenannt wurden.

    Nur im selben Jahr, nur wenn der alte Ordner weg ist und die Datei zu keinem
    Dokument gehört.
    """
    alter_ordner = pfad.parent.parent
    if alter_ordner.exists() or alter_ordner.name not in pfad.name:
        return []
    vorn, hinten = pfad.name.split(alter_ordner.name, 1)
    return [
        d for d in dateien
        if d.parent.name == pfad.parent.name and d.name == f"{vorn}{d.parent.parent.name}{hinten}" and d not in vergeben
    ]


def auf_aenderungen_pruefen(db: Database, zielordner: str | Path) -> AbgleichErgebnis:
    """Sucht verschobene Dateien wieder und aktualisiert die Datenbank.

    Nur bei eindeutigem Treffer, sonst wird der Fall gemeldet.
    """
    zielordner = Path(zielordner)
    ergebnis = AbgleichErgebnis()

    index: dict[str, list[Path]] = {}
    if zielordner.is_dir():
        for datei in zielordner.rglob("*"):
            if datei.is_file():
                index.setdefault(datei.name, []).append(datei)

    dokumente = db.alle_dokumente()
    dateien = [d for gleichnamige in index.values() for d in gleichnamige]
    vergeben = {Path(dok.zielpfad) for dok in dokumente}

    for dok in dokumente:
        pfad = Path(dok.zielpfad)
        if pfad.is_file():
            continue  # unverändert, nichts zu tun

        kandidaten = index.get(pfad.name) or _unter_neuem_absender(pfad, dateien, vergeben)
        if len(kandidaten) == 1:
            neuer_pfad = kandidaten[0]
            # Aufbau: <Zielordner>/<Absender>/<Jahr>/<Datei>.
            neuer_absender = neuer_pfad.parent.parent.name
            db.aktualisiere_pfad_und_absender(dok.zielpfad, str(neuer_pfad), neuer_absender)
            vergeben.add(neuer_pfad)
            ergebnis.aktualisiert += 1
        elif len(kandidaten) > 1:
            ergebnis.mehrdeutig.append(dok.zielpfad)
        else:
            ergebnis.nicht_gefunden.append(dok.zielpfad)

    return ergebnis
