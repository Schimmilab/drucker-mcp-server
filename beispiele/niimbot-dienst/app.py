"""Niimbot (B2 Pro …) per USB als kleiner HTTP-Dienst fuer den drucker-mcp-server (drucker='niimbot').

Nutzt dasselbe Modul niimbot.py wie der Server (beim Bauen ins Image kopiert). Ein Thread, ein Auftrag
nach dem anderen, die serielle Schnittstelle wird je Anfrage geoeffnet und wieder geschlossen.

GET  /status   -> {"barcode", "serie", "gesamt", "verbraucht", "art", "text"}  (Rolle per RFID gelesen)
POST /print?barcode=121725091&zweifarbig=1&kopien=1   Body = fertiges Druckbild (PNG, 560 px breit),
     Header "X-Token: <TOKEN>" -> liest die Rolle erneut; andere Artikelnummer: 409, nichts gedruckt.
Nur fuer das lokale Netz gedacht (davor ein Reverse-Proxy mit TLS). Drucken braucht TOKEN.
"""
import hmac, io, json, os
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
from PIL import Image
import niimbot

TOKEN = os.environ.get("TOKEN", "")
MAX_KOPIEN, MAX_BYTES = 20, 2_000_000


def rolle_json(r: niimbot.Rolle) -> dict:
    return {**asdict(r), "text": r.text()}


class H(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if urlparse(self.path).path != "/status":
            return self._json(404, {"fehler": "nur /status und POST /print"})
        try:
            with niimbot.Verbindung() as v:
                self._json(200, rolle_json(v.rolle()))
        except Exception as e:
            self._json(503, {"fehler": str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/print":
            return self._json(404, {"fehler": "unbekannt"})
        if not TOKEN or not hmac.compare_digest(self.headers.get("X-Token", ""), TOKEN):
            return self._json(401, {"fehler": "Token fehlt oder falsch"})
        q = parse_qs(u.query)
        barcode = (q.get("barcode") or [""])[0]
        zweifarbig = (q.get("zweifarbig") or ["0"])[0] == "1"
        try:
            kopien = int((q.get("kopien") or ["1"])[0])
        except ValueError:
            kopien = 0
        if not barcode or not 1 <= kopien <= MAX_KOPIEN:
            return self._json(400, {"fehler": f"barcode noetig, kopien 1..{MAX_KOPIEN}"})
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 < n <= MAX_BYTES:
            return self._json(400, {"fehler": "PNG im Body fehlt oder zu gross"})
        try:
            bild = Image.open(io.BytesIO(self.rfile.read(n)))
            bild.load()
        except Exception:
            return self._json(400, {"fehler": "Body ist kein lesbares Bild"})
        if bild.width != niimbot.KOPF_PX:
            return self._json(400, {"fehler": f"Druckbild {bild.width} px breit, erwartet {niimbot.KOPF_PX}"})
        try:
            with niimbot.Verbindung() as v:
                rolle = v.rolle()
                if rolle.barcode != barcode:
                    return self._json(409, {"fehler": f"Rolle {rolle.barcode} eingelegt, Auftrag will {barcode} — nichts gedruckt",
                                            **rolle_json(rolle)})
                for _ in range(kopien):
                    v.drucken(bild, rolle, zweifarbig=zweifarbig)
        except Exception as e:
            return self._json(503, {"fehler": str(e)})
        self._json(200, {"gedruckt": kopien, **rolle_json(rolle)})

    def log_message(self, fmt, *a):
        print("niimbot:", fmt % a, flush=True)


if __name__ == "__main__":
    # bewusst ein Thread: nie zwei Auftraege gleichzeitig an die serielle Schnittstelle
    HTTPServer(("0.0.0.0", 8000), H).serve_forever()
