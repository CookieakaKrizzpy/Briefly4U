"""Fristen per E-Mail mit Termin-Anhang. Briefly sendet nur, immer verschlüsselt.
Nötig ist ein App-Passwort.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from dataclasses import dataclass
from datetime import date
from email.message import EmailMessage

import handy_ics
from database import Frist

logger = logging.getLogger(__name__)

ANBIETER = {
    # Schlüssel: (Anzeigename, Server, Port, "ssl" | "starttls", Seite für App-Passwörter)
    "gmail": ("Gmail", "smtp.gmail.com", 465, "ssl", "https://myaccount.google.com/apppasswords"),
    "icloud": ("iCloud", "smtp.mail.me.com", 587, "starttls", "https://account.apple.com/account/manage"),
}
_TIMEOUT = 20


class MailFehler(Exception):
    """Versand nicht möglich."""


class MailAnmeldeFehler(MailFehler):
    """Adresse oder App-Passwort wurden abgelehnt."""


@dataclass
class MailKonto:
    anbieter: str
    benutzer: str
    passwort: str
    empfaenger: str = ""

    @property
    def ziel(self) -> str:
        return self.empfaenger.strip() or self.benutzer


def passwort_bereinigen(anbieter: str, passwort: str) -> str:
    """Google zeigt App-Passwörter in Vierergruppen mit Leerzeichen an."""
    passwort = passwort.strip()
    return passwort.replace(" ", "") if anbieter == "gmail" else passwort


def adresse_gueltig(adresse: str) -> bool:
    teile = adresse.strip().split("@")
    return len(teile) == 2 and all(teile) and not any(z in adresse for z in " ,;<>\r\n")


def baue_nachricht(konto: MailKonto, betreff: str, text: str, ics: str | None = None) -> EmailMessage:
    for adresse in (konto.benutzer, konto.ziel):
        if not adresse_gueltig(adresse):
            raise MailFehler(f"Keine gültige E-Mail-Adresse: {adresse!r}")
    nachricht = EmailMessage()
    nachricht["From"] = konto.benutzer
    nachricht["To"] = konto.ziel
    nachricht["Subject"] = betreff
    nachricht.set_content(text)
    if ics is not None:
        nachricht.add_attachment(
            ics.encode("utf-8"), maintype="text", subtype="calendar", filename="fristen.ics",
            params={"method": "PUBLISH", "charset": "utf-8"},
        )
    return nachricht


def sende(konto: MailKonto, nachricht: EmailMessage) -> None:
    if konto.anbieter not in ANBIETER:
        raise MailFehler(f"Unbekannter Mail-Anbieter: {konto.anbieter!r}")
    _, server, port, art, _ = ANBIETER[konto.anbieter]
    kontext = ssl.create_default_context()  # prüft Zertifikat und Servername
    try:
        if art == "ssl":
            with smtplib.SMTP_SSL(server, port, timeout=_TIMEOUT, context=kontext) as smtp:
                _anmelden_und_senden(smtp, konto, nachricht)
        else:
            with smtplib.SMTP(server, port, timeout=_TIMEOUT) as smtp:
                smtp.starttls(context=kontext)  # vor der Anmeldung verschlüsseln
                _anmelden_und_senden(smtp, konto, nachricht)
    except smtplib.SMTPAuthenticationError as e:
        raise MailAnmeldeFehler(
            "Die Anmeldung wurde abgelehnt. Bitte Adresse und App-Passwort prüfen (nicht das normale Passwort)."
        ) from e
    except smtplib.SMTPRecipientsRefused as e:
        raise MailFehler("Der Mailserver hat die Empfängeradresse abgelehnt.") from e
    except (smtplib.SMTPException, OSError) as e:
        raise MailFehler(f"Die E-Mail konnte nicht gesendet werden ({type(e).__name__}).") from e


def _anmelden_und_senden(smtp, konto: MailKonto, nachricht: EmailMessage) -> None:
    smtp.login(konto.benutzer, konto.passwort)
    smtp.send_message(nachricht)


def testnachricht(konto: MailKonto) -> EmailMessage:
    return baue_nachricht(
        konto, "Briefly: Testnachricht",
        "Diese Testnachricht zeigt, dass Briefly dir Fristen per E-Mail schicken kann.\n",
    )


def fristen_nachricht(konto: MailKonto, fristen: list[Frist], installation: str, mit_absender: bool) -> EmailMessage:
    """Eine Mail für eine oder mehrere Fristen: Liste im Text, Termine im Anhang."""
    fristen = sorted(fristen, key=lambda f: f.frist_datum)
    def wann(f: Frist) -> str:
        uhrzeit = f" um {f.uhrzeit} Uhr" if f.ist_termin and f.uhrzeit else ""
        return f"{date.fromisoformat(f.frist_datum):%d.%m.%Y}{uhrzeit}"

    mit_terminen = any(f.ist_termin for f in fristen)
    zeilen = [f"- {wann(f)}: {handy_ics.titel(f, mit_absender)}" for f in fristen]
    betreff = (
        f"Briefly: {handy_ics.titel(fristen[0], mit_absender)} am {wann(fristen[0])}"
        if len(fristen) == 1 else f"Briefly: {len(fristen)} {'Fristen und Termine' if mit_terminen else 'Fristen'}"
    )
    text = (
        f"Deine {'Fristen und Termine' if mit_terminen else 'Fristen'}:\n\n" + "\n".join(zeilen)
        + "\n\nTippe auf den Anhang fristen.ics, um die Termine mit Erinnerung in deinen Kalender zu übernehmen."
        + "\nÄnderungen in Briefly aktualisieren bereits übernommene Termine nicht automatisch.\n"
    )
    ics = handy_ics.kalender(
        [handy_ics.ereignis(f, f"briefly-{installation}-{f.id}", mit_absender) for f in fristen], methode="PUBLISH"
    )
    return baue_nachricht(konto, betreff, text, ics)
