# Beispiel: Niimbot per USB als Etikettendrucker im Netz

Ein kleiner Container für einen Linux-Rechner, an dem ein Niimbot per USB hängt (erprobt mit einem **B2 Pro**).
Linux bindet ihn ohne Treiber als serielle Schnittstelle ein (`cdc_acm`, `/dev/ttyACM0`, fester Name unter
`/dev/serial/by-id/usb-NIIMBOT_…`). Der Dienst nutzt dasselbe Modul `niimbot.py` wie der drucker-mcp-server.

- `GET /status` → `{"barcode", "serie", "gesamt", "verbraucht", "art", "text"}` (Rolle per RFID gelesen)
- `POST /print?barcode=…&zweifarbig=0|1&kopien=1`, fertiges Druckbild (PNG, 560 px breit) im Body,
  Header `X-Token` → liest die Rolle erneut; andere Artikelnummer: **409, nichts gedruckt**.

## Start

```
printf "TOKEN=%s\n" "$(openssl rand -hex 16)" > niimbot.env && chmod 600 niimbot.env
ls /dev/serial/by-id/          # Pfad in docker-compose.yml eintragen
docker compose up -d --build   # Build-Kontext ist die Repo-Wurzel
```

Im drucker-mcp-server: `DRUCKER_NIIMBOT_URL=https://<host>` und das Token (`DRUCKER_NIIMBOT_TOKEN` oder
`DRUCKER_NIIMBOT_KEYCHAIN`). Ist die URL gesetzt, geht `drucker='niimbot'` übers Netz statt über USB.

## Sicherheit

- Drucken nur mit Token (`hmac.compare_digest`), ein Auftrag nach dem anderen, max. 20 Kopien, max. 2 MB.
- Port 8000 nur lokal bzw. hinter einem Reverse-Proxy mit TLS, nicht ins Internet.
