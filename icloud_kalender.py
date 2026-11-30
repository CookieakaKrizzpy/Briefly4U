"""Kleiner CalDAV-Client für den iCloud-Kalender "Briefly".

Zugangsdaten gehen nur per HTTPS an Server unter icloud.com, auch bei
Weiterleitungen.
"""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx

logger = logging.getLogger(__name__)

BASIS_URL = "https://caldav.icloud.com/"
ERLAUBTE_DOMAIN = "icloud.com"
KALENDER_NAME = "Briefly"
_TIMEOUT = 20.0
_MAX_WEITERLEITUNGEN = 5
_DAV = "{DAV:}"
_CAL = "{urn:ietf:params:xml:ns:caldav}"
_XML_KOPF = '<?xml version="1.0" encoding="utf-8"?>'
_NS = 'xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"'


class KalenderFehler(Exception):
    """iCloud-Kalender nicht nutzbar."""


class AnmeldeFehler(KalenderFehler):
    """Apple-ID oder app-spezifisches Passwort wurden abgelehnt."""


class ICloudKalender:
    def __init__(self, benutzer: str, passwort: str, basis_url: str = BASIS_URL, transport=None) -> None:
        self.basis_url = basis_url
        self._client = httpx.Client(
            auth=(benutzer, passwort), timeout=_TIMEOUT, transport=transport, follow_redirects=False,
            headers={"User-Agent": "Briefly"},
        )
        self._kalender_url: str | None = None

    def schliessen(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.schliessen()
        return False

    # --- HTTP -----------------------------------------------------------------

    def _pruefe_adresse(self, url: str) -> None:
        teile = urlsplit(url)
        host = (teile.hostname or "").lower()
        if teile.scheme != "https" or not (host == ERLAUBTE_DOMAIN or host.endswith("." + ERLAUBTE_DOMAIN)):
            raise KalenderFehler(f"Unerwartete Serveradresse ({host or url}) - Zugangsdaten werden nicht dorthin gesendet.")

    def _anfrage(self, methode: str, url: str, inhalt: str | None = None, kopf: dict | None = None,
                 erlaubt: tuple[int, ...] = ()) -> httpx.Response:
        for _ in range(_MAX_WEITERLEITUNGEN):
            self._pruefe_adresse(url)
            try:
                antwort = self._client.request(
                    methode, url, content=inhalt.encode("utf-8") if inhalt is not None else None, headers=kopf or {}
                )
            except httpx.HTTPError as e:
                raise KalenderFehler(f"iCloud ist nicht erreichbar (kein Internet?): {type(e).__name__}") from e
            if antwort.status_code in (301, 302, 307, 308) and "location" in antwort.headers:
                url = urljoin(url, antwort.headers["location"])
                continue
            if antwort.status_code == 401:
                raise AnmeldeFehler(
                    "iCloud hat die Anmeldung abgelehnt. Bitte Apple-ID und das app-spezifische Passwort prüfen "
                    "(nicht das normale Apple-Passwort)."
                )
            if antwort.status_code >= 400 and antwort.status_code not in erlaubt:
                raise KalenderFehler(f"iCloud antwortete mit Fehler {antwort.status_code}.")
            return antwort
        raise KalenderFehler("Zu viele Weiterleitungen durch den Server.")

    def _propfind(self, url: str, eigenschaften: str, tiefe: int) -> list[tuple[str, ET.Element]]:
        """[(absolute Adresse, <prop>-Element)] der erfolgreichen Antworten."""
        inhalt = f"{_XML_KOPF}<D:propfind {_NS}><D:prop>{eigenschaften}</D:prop></D:propfind>"
        antwort = self._anfrage(
            "PROPFIND", url, inhalt, {"Depth": str(tiefe), "Content-Type": "application/xml; charset=utf-8"}
        )
        try:
            wurzel = ET.fromstring(antwort.content)
        except ET.ParseError as e:
            raise KalenderFehler("iCloud lieferte eine unlesbare Antwort.") from e
        ergebnis = []
        for response in wurzel.findall(f"{_DAV}response"):
            href = response.findtext(f"{_DAV}href")
            for propstat in response.findall(f"{_DAV}propstat"):
                status = propstat.findtext(f"{_DAV}status") or ""
                prop = propstat.find(f"{_DAV}prop")
                if href and prop is not None and " 200 " in f"{status} ":
                    ergebnis.append((urljoin(str(antwort.url), href.strip()), prop))
        return ergebnis

    def _href_aus(self, url: str, eigenschaft: str, tag: str) -> str:
        for basis, prop in self._propfind(url, eigenschaft, 0):
            href = prop.findtext(f"{tag}/{_DAV}href")
            if href:
                return urljoin(basis, href.strip())
        raise KalenderFehler("iCloud hat keinen Kalender für dieses Konto gemeldet.")

    # --- Kalender -------------------------------------------------------------

    def kalender_ordner(self) -> str:
        """Adresse, unter der die Kalender des Kontos liegen (prüft nebenbei die Anmeldung)."""
        principal = self._href_aus(self.basis_url, "<D:current-user-principal/>", f"{_DAV}current-user-principal")
        return self._href_aus(principal, "<C:calendar-home-set/>", f"{_CAL}calendar-home-set")

    def _suche_kalender(self, ordner: str) -> str | None:
        eintraege = self._propfind(ordner, "<D:resourcetype/><D:displayname/>", 1)
        for url, prop in eintraege:
            ist_kalender = prop.find(f"{_DAV}resourcetype/{_CAL}calendar") is not None
            if ist_kalender and (prop.findtext(f"{_DAV}displayname") or "").strip() == KALENDER_NAME:
                return url if url.endswith("/") else url + "/"
        return None

    def briefly_kalender(self, anlegen: bool = True) -> str | None:
        """Adresse des Kalenders "Briefly", legt ihn bei Bedarf an."""
        if self._kalender_url:
            return self._kalender_url
        ordner = self.kalender_ordner()
        url = self._suche_kalender(ordner)
        if url is None and anlegen:
            inhalt = (
                f"{_XML_KOPF}<C:mkcalendar {_NS}><D:set><D:prop><D:displayname>{KALENDER_NAME}</D:displayname>"
                '<C:supported-calendar-component-set><C:comp name="VEVENT"/></C:supported-calendar-component-set>'
                "</D:prop></D:set></C:mkcalendar>"
            )
            neu = urljoin(ordner if ordner.endswith("/") else ordner + "/", "briefly-fristen/")
            self._anfrage("MKCALENDAR", neu, inhalt, {"Content-Type": "application/xml; charset=utf-8"}, erlaubt=(405,))
            url = self._suche_kalender(ordner)
            if url is None:
                raise KalenderFehler("Der Kalender 'Briefly' konnte in iCloud nicht angelegt werden.")
            logger.info("iCloud-Kalender '%s' angelegt", KALENDER_NAME)
        self._kalender_url = url
        return url

    def eintraege(self) -> set[str]:
        """Dateinamen aller Einträge im Briefly-Kalender."""
        url = self.briefly_kalender()
        namen = set()
        for adresse, prop in self._propfind(url, "<D:getetag/>", 1):
            name = unquote(urlsplit(adresse).path.rstrip("/").rsplit("/", 1)[-1])
            if name.endswith(".ics"):
                namen.add(name)
        return namen

    def speichern(self, name: str, ics: str) -> None:
        self._anfrage(
            "PUT", urljoin(self.briefly_kalender(), quote(name)), ics, {"Content-Type": "text/calendar; charset=utf-8"}
        )

    def loeschen(self, name: str) -> None:
        self._anfrage("DELETE", urljoin(self.briefly_kalender(), quote(name)), erlaubt=(404,))
