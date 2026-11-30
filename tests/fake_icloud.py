"""Nachgebauter iCloud-CalDAV-Server für Tests (httpx.MockTransport), ohne
Netzzugriff."""
from __future__ import annotations

import base64
from urllib.parse import unquote

import httpx

HOME = "https://p42-caldav.icloud.com:443/123/calendars/"
BENUTZER = "test@example.com"
PASSWORT = "abcd-efgh-ijkl-mnop"  # erfundener Testwert


def _xml(antworten: list[tuple[str, str]]) -> httpx.Response:
    teile = "".join(
        f"<response><href>{href}</href><propstat><prop>{prop}</prop>"
        "<status>HTTP/1.1 200 OK</status></propstat></response>"
        for href, prop in antworten
    )
    body = f'<?xml version="1.0" encoding="UTF-8"?><multistatus xmlns="DAV:">{teile}</multistatus>'
    return httpx.Response(207, content=body.encode("utf-8"))


class FakeICloud:
    def __init__(self, mit_briefly_kalender: bool = False):
        self.kalender = {"/123/calendars/home/": "Privat"}
        self.eintraege: dict[str, str] = {}
        if mit_briefly_kalender:
            self.kalender["/123/calendars/briefly-fristen/"] = "Briefly"
        self.anfragen: list[tuple[str, str]] = []
        self.fehler: int | None = None  # erzwingt diesen Statuscode für alles

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._antworte)

    def methoden(self, methode: str) -> list[str]:
        return [url for m, url in self.anfragen if m == methode]

    def _antworte(self, anfrage: httpx.Request) -> httpx.Response:
        url, methode, pfad = str(anfrage.url), anfrage.method, anfrage.url.path
        self.anfragen.append((methode, url))
        erwartet = "Basic " + base64.b64encode(f"{BENUTZER}:{PASSWORT}".encode()).decode()
        if anfrage.headers.get("authorization") != erwartet:
            return httpx.Response(401)
        if self.fehler:
            return httpx.Response(self.fehler)

        if methode == "PROPFIND" and pfad == "/":
            return _xml([("/", "<current-user-principal><href>/123/principal/</href></current-user-principal>")])
        if methode == "PROPFIND" and pfad == "/123/principal/":
            return _xml([(pfad, '<calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav">'
                                f'<href xmlns="DAV:">{HOME}</href></calendar-home-set>')])
        if methode == "PROPFIND" and pfad == "/123/calendars/":
            antworten = [(pfad, "<resourcetype><collection/></resourcetype>")]
            for k, name in self.kalender.items():
                antworten.append((k, '<resourcetype><collection/><calendar xmlns="urn:ietf:params:xml:ns:caldav"/>'
                                     f"</resourcetype><displayname>{name}</displayname>"))
            return _xml(antworten)
        if methode == "MKCALENDAR":
            self.kalender[pfad] = "Briefly"
            return httpx.Response(201)
        if methode == "PROPFIND" and pfad in self.kalender:
            antworten = [(pfad, "<getetag>\"k\"</getetag>")]
            antworten += [(pfad + name, f'<getetag>"{i}"</getetag>') for i, name in enumerate(self.eintraege)]
            return _xml(antworten)
        name = unquote(pfad.rsplit("/", 1)[-1])
        if methode == "PUT":
            neu = name not in self.eintraege
            self.eintraege[name] = anfrage.content.decode("utf-8")
            return httpx.Response(201 if neu else 204)
        if methode == "DELETE":
            return httpx.Response(204 if self.eintraege.pop(name, None) is not None else 404)
        return httpx.Response(404)
