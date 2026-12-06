"""Brother QL per USB als kleiner HTTP-Dienst fuer den drucker-mcp-server (drucker='zweit').

Nur CUPS greift aufs Geraet zu (Queue, im Netz freigegeben, z. B. fuer einen Mac). Der Dienst erzeugt die
Rasterdaten mit brother_ql und gibt sie raw an dieselbe Queue — so laufen Auftraege aus beiden Richtungen
nacheinander. Den Rollenstatus liest er direkt
vom Geraet, aber nur, wenn die Queue leer ist.

GET  /status          -> {"modell": "QL-570", "medium": "62x29", "medium_text": "..."}  (liest die Rolle vom Geraet)
POST /print?label=62x29&kopien=1   Body = PNG, Header "X-Token: <TOKEN>"
     -> liest vorher die Rolle; passt label nicht zur eingelegten Rolle: 409, nichts gedruckt.
Nur fuer das lokale Netz gedacht (davor ein Reverse-Proxy mit TLS). Drucken braucht TOKEN (Umgebungsvariable).
"""
import hmac, io, json, os, re, subprocess, tempfile, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
from PIL import Image
from brother_ql.conversion import convert
from brother_ql.raster import BrotherQLRaster

DEV = "file://" + os.environ.get("QL_GERAET", "/dev/usb/lp0")
MODELL = os.environ.get("QL_MODELL", "QL-570")      # brother_ql-Modellname
QUEUE = os.environ.get("QL_QUEUE", "QL-570")        # CUPS-Queue (start.sh)
TOKEN = os.environ.get("TOKEN", "")
BQ = ["brother_ql", "-b", "linux_kernel", "-p", DEV, "-m", MODELL]
MAX_KOPIEN, MAX_BYTES = 20, 5_000_000


def queue_leer(warten_s: float = 0) -> bool:
    ende = time.time() + warten_s
    while True:
        r = subprocess.run(["lpstat", "-o", QUEUE], capture_output=True, text=True, timeout=10)
        if not r.stdout.strip():
            return True
        if time.time() >= ende:
            return False
        time.sleep(1)


def status():
    if not queue_leer(warten_s=30):
        raise RuntimeError("Drucker ist gerade mit einem Auftrag beschäftigt — Status später erneut lesen.")
    # Am 06.12. abends belegt: jede zweite Abfrage kam nur halb an ("Insufficient amount of data received",
    # 16 statt 32 Byte). Die naechste Abfrage ist dann wieder vollstaendig -> bis zu 3 Versuche.
    out = ""
    for versuch in range(3):
        r = subprocess.run(BQ + ["status"], capture_output=True, text=True, timeout=20)
        out = r.stdout + r.stderr
        m = re.search(r"Identified Media: (.*?) \(id: ([\w-]+)\)", out)
        if m:
            return {"modell": MODELL, "medium": m.group(2), "medium_text": m.group(1), "versuche": versuch + 1}
        time.sleep(1)
    raise RuntimeError("Rolle nicht lesbar (3 Versuche): " + out.strip()[-300:])


class H(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if urlparse(self.path).path != "/status":
            return self._json(404, {"fehler": "nur /status und POST /print"})
        try:
            self._json(200, status())
        except Exception as e:
            self._json(503, {"fehler": str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/print":
            return self._json(404, {"fehler": "unbekannt"})
        if not TOKEN or not hmac.compare_digest(self.headers.get("X-Token", ""), TOKEN):
            return self._json(401, {"fehler": "Token fehlt oder falsch"})
        q = parse_qs(u.query)
        label = (q.get("label") or [""])[0]
        try:
            kopien = int((q.get("kopien") or ["1"])[0])
        except ValueError:
            kopien = 0
        if not label or not 1 <= kopien <= MAX_KOPIEN:
            return self._json(400, {"fehler": f"label noetig, kopien 1..{MAX_KOPIEN}"})
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 < n <= MAX_BYTES:
            return self._json(400, {"fehler": "PNG im Body fehlt oder zu gross"})
        daten = self.rfile.read(n)
        try:
            Image.open(io.BytesIO(daten)).verify()
        except Exception:
            return self._json(400, {"fehler": "Body ist kein lesbares Bild"})
        try:
            st = status()
        except Exception as e:
            return self._json(503, {"fehler": str(e)})
        if st["medium"] != label:
            return self._json(409, {"fehler": f"Rolle {st['medium']} eingelegt, Auftrag will {label} — nichts gedruckt", **st})
        with tempfile.TemporaryDirectory() as d:
            png, raster = os.path.join(d, "e.png"), os.path.join(d, "e.bin")
            with open(png, "wb") as f:
                f.write(daten)
            # Rasterdaten direkt mit der Bibliothek erzeugen (die CLI mit file:// legt die Datei nicht an
            # und will danach daraus lesen wie vom Geraet — am 06.12. abends belegt).
            try:
                qlr = BrotherQLRaster(MODELL)
                qlr.exception_on_warning = True
                with Image.open(png) as bild:
                    daten_raster = convert(qlr=qlr, images=[bild.copy()], label=label, cut=True)
            except Exception as e:
                return self._json(400, {"fehler": f"Bild passt nicht zum Label {label}: {e}"})
            with open(raster, "wb") as f:
                f.write(daten_raster)
            for _ in range(kopien):
                lp = subprocess.run(["lp", "-d", QUEUE, "-o", "raw", "-t", "ql570-dienst", raster],
                                    capture_output=True, text=True, timeout=30)
                if lp.returncode != 0:
                    return self._json(502, {"fehler": "CUPS nimmt den Auftrag nicht an", "log": lp.stderr[-300:]})
            if not queue_leer(warten_s=60 * kopien):
                return self._json(504, {"fehler": "Auftrag haengt in der Queue (Drucker aus? Rolle leer?)", **st})
        self._json(200, {"gedruckt": kopien, **st})

    def log_message(self, fmt, *a):
        print("ql570:", fmt % a)


if __name__ == "__main__":
    # bewusst ein Thread: nie zwei Auftraege gleichzeitig an /dev/usb/lp0
    HTTPServer(("0.0.0.0", 8000), H).serve_forever()
