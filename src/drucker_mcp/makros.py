"""Makros in Etikettentexten: {datum}, {kw}, {nr} … werden erst bei Vorschau und Druck ausgefuellt."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

_TAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
_MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]

# Kuerzel: (Name, Erklaerung, Wert aus Zeitpunkt und laufender Nummer). Bei der Zeit verschiebt +N um Tage, bei {nr} die Zahl.
MAKROS = {
    "datum": ("Druckdatum", "Datum, an dem gedruckt wird", lambda t, n: f"{t:%d.%m.%y}"),
    "datum lang": ("Druckdatum lang", "mit vierstelligem Jahr", lambda t, n: f"{t:%d.%m.%Y}"),
    "tag": ("Wochentag", "Wochentag des Druckdatums", lambda t, n: _TAGE[t.weekday()]),
    "monat": ("Monat und Jahr", "z. B. für Vorräte", lambda t, n: f"{_MONATE[t.month - 1]} {t.year}"),
    "kw": ("Kalenderwoche", "Woche des Druckdatums", lambda t, n: f"KW {t.isocalendar().week}"),
    "jahr": ("Jahr", "vierstellig", lambda t, n: f"{t.year}"),
    "uhrzeit": ("Uhrzeit", "Uhrzeit beim Drucken", lambda t, n: f"{t:%H:%M}"),
    "nr": ("Laufende Nummer", "zählt bei mehreren Etiketten hoch: 1, 2, 3 …", lambda t, n: str(n)),
}
_MUSTER = re.compile(r"\{(" + "|".join(sorted(MAKROS, key=len, reverse=True)) + r")(?:\+(\d{1,4}))?\}")


def fuelle_aus(text: str, jetzt: date | None = None, nr: int = 1) -> str:
    jetzt = jetzt or datetime.now()

    def wert(m: re.Match) -> str:
        plus = int(m[2] or 0)
        return MAKROS[m[1]][2](jetzt if m[1] == "nr" else jetzt + timedelta(days=plus), nr + plus)
    return _MUSTER.sub(wert, text)


def zaehlt(text: str) -> bool:
    return any(m[1] == "nr" for m in _MUSTER.finditer(text))


def ist_makro(name: str) -> bool:
    return bool(_MUSTER.fullmatch(f"{{{name}}}"))


def liste(plus: int = 0, jetzt: date | None = None) -> list[dict]:
    """Auswahl fuer die App, mit Beispiel. plus: Tage in die Zukunft, bei Uhrzeit und Nummer ohne Wirkung."""
    aus = []
    for k, (name, text, _) in MAKROS.items():
        code = f"{{{k}+{plus}}}" if plus and k not in ("uhrzeit", "nr") else f"{{{k}}}"
        aus.append({"code": code, "name": name, "text": text, "beispiel": fuelle_aus(code, jetzt)})
    return aus
