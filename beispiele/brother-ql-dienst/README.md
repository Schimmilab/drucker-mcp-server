# Beispiel: Brother QL per USB als zweiter Etikettendrucker

Ein Container für einen Linux-Rechner, an dem ein Brother QL per USB hängt (erprobt mit einem **QL-570**,
Rolle DK-11209 62 × 29 mm). Er stellt zwei Dinge bereit:

1. **CUPS-Freigabe** (Port 631) mit dem freien Treiber `printer-driver-ptouch`. Ein Mac bindet sie ohne
   Brother-Treiber ein (`lpadmin -p QL -E -v ipp://<host>:631/printers/QL-570 -m everywhere`) und druckt aus jeder App.
2. **HTTP-Dienst** (Port 8000) für den drucker-mcp-server (`drucker='zweit'`):
   - `GET /status` → `{"modell": "QL-570", "medium": "62x29"}` (Rolle vom Gerät gelesen)
   - `POST /print?label=62x29&kopien=1`, PNG im Body, Header `X-Token` → liest die Rolle erneut; passt sie
     nicht: **409, nichts gedruckt**.

Nur CUPS greift aufs Gerät zu. Der Dienst erzeugt die Rasterdaten mit
[brother_ql_next](https://pypi.org/project/brother_ql_next/) und gibt sie *raw* an dieselbe Queue, damit sich
Aufträge vom Mac und vom Dienst nicht in die Quere kommen.

## Start

```
printf "TOKEN=%s\n" "$(openssl rand -hex 16)" > ql.env && chmod 600 ql.env
docker compose up -d --build
curl http://<host>:8000/status
```

Im drucker-mcp-server: `DRUCKER_ETIKETT2_URL=https://<host>` und das Token (`DRUCKER_ETIKETT2_TOKEN` oder
`DRUCKER_ETIKETT2_KEYCHAIN`).

## Am Gerät beobachtet (QL-570, Dezember 2026)

- Die erste Statusabfrage kommt fast immer nur halb an (16 statt 32 Byte); der Dienst fragt bis zu dreimal.
- Die brother_ql-Kommandozeile mit `-p file://…` legt die Datei nicht an und will danach daraus lesen —
  deshalb erzeugt der Dienst die Rasterdaten über die Bibliothek (`brother_ql.conversion.convert`).
- Der ptouch-Treiber führt den QL-570 als „unverifiziert“; Textdruck vom Mac war in unserem Test einwandfrei lesbar.

## Sicherheit

- Drucken nur mit Token (Vergleich mit `hmac.compare_digest`), ein Auftrag nach dem anderen, max. 20 Kopien, max. 5 MB.
- `cupsd.conf` erlaubt nur private Adressbereiche, Verwaltung nur im Container, Weboberfläche aus.
- Port 8000 nicht ins Internet freigeben; vor den Dienst gehört ein Reverse-Proxy mit TLS.
