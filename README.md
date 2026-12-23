# drucker-mcp-server

MCP-Server für CUPS-Drucker. Er druckt **Etiketten passend zur eingelegten Rolle** (getestet mit Brother QL-820NWB) und **Dokumente** (PDF, Markdown, HTML) auf einem normalen Drucker. Ein Satz wie „Druck mir ein Etikett *Salz-Dillgurken* mit Datum“ reicht.

Vor jedem Etikettendruck fragt der Server den Drucker per IPP, welche Rolle eingelegt ist, und baut das Layout danach:

| Rolle (Drucker meldet) | Layout |
|---|---|
| Endlos, z. B. `roll_current_38x0mm` | Höhe = Rollenbreite, Länge ergibt sich aus dem Text (oder `laenge_mm`) |
| Vorgestanzt, z. B. `…_38x90mm` | feste Größe; ein Auftrag mit anderer Länge wird **nicht** gedruckt |

Die Schriftgröße wählt man über `groesse`: `klein` (~4 mm), `mittel` (~7 mm, Standard) oder `gross` (füllt die Rollenbreite). Auf einer Endlosrolle legt sie damit auch die Länge fest. Mit `laenge_mm` gibt man stattdessen eine feste Länge vor, die Schrift passt sich dann an. Mit `quer=true` läuft der Text quer zur Rolle; `laenge_mm` ist dann die Höhe des Etiketts. So entstehen kurze Etiketten wie 25 × 38 mm für schmale Klebeflächen (z. B. Steckdosen), ohne Nachschneiden. Ein QR-Code wächst mit dem Text, ist aber nie kleiner als 15 mm. In jeder Zeile wird `{datum}` durch das heutige Datum ersetzt.

**Symbole und Bilder (ab 0.4.0):** Emojis stehen direkt in den Zeilen und werden einfarbig gedruckt. `bild` nimmt eine PNG- oder JPG-Datei (auf dem Mac auch HEIC, PDF und SVG), `bild_platz` und `bild_groesse` legen Lage und Größe fest. Zeichnungen werden schwarz-weiß umgesetzt, Fotos gerastert. Ein Symbol oder Bild allein füllt das ganze Etikett, auch auf runden Rollen.

## Werkzeuge

| Tool | Wirkung |
|---|---|
| `drucker_liste` | alle CUPS-Drucker mit Status, beim Etikettendrucker die eingelegte Rolle |
| `etikett_rolle` | liest die eingelegte Rolle (Breite, endlos/vorgestanzt) |
| `etikett_vorschau` | rendert das Etikett als PNG, **ohne zu drucken** |
| `etikett_drucken` | druckt 1–20 Kopien; Zeilen, Größe, optional feste Länge, QR-Code, Bild und Rahmen |
| `datei_drucken` | PDF/Markdown/HTML, Farbe oder SW, Duplex, Seitenbereich, Kopien; Markdown/HTML wird per Chrome headless zu A4-PDF. Über 20 Druckseiten (Seiten × Kopien) nur mit `bestaetigt=True` |
| `druckauftraege` | offene Aufträge (z. B. wenn ein Drucker aus ist) |
| `druckauftrag_abbrechen` | offenen Auftrag abbrechen |

Die Server-Anweisung verlangt: Drucken nur auf ausdrücklichen Auftrag, bei Etiketten zuerst die Vorschau.

Die drei Etiketten-Werkzeuge haben den Parameter `drucker`: `haupt` (Standard, CUPS-Queue) `zweit` (zweiter Etikettendrucker über HTTP, siehe unten) oder `niimbot` (Niimbot per USB, Rot/Schwarz möglich, siehe unten).

## Voraussetzungen

- CUPS mit eingerichteten Druckern (`lp`, `lpstat`, `cancel`). Unter macOS ist das eingebaut.
- Etikettendrucker mit IPP (Brother QL-8xxNWB und die meisten Netzwerk-Etikettendrucker). Ist die CUPS-Queue eine Bonjour-Adresse (`dnssd://…`), löst der Server sie selbst auf.
- Für Markdown/HTML: Google Chrome oder Chromium.

## Betrieb

```
uv sync
uv run pytest            # Tests, darunter Muss-rot-Fälle (falsche Rolle, unlesbares Medium, Collection-Parsing)
claude mcp add drucker -s user \
  -e DRUCKER_ETIKETT=Brother_QL_820NWB \
  -e DRUCKER_DOKUMENT=HP_Color_LaserJet_Pro_MFP_3302 \
  -- uv run --directory <pfad> drucker-mcp
```

Die Queue-Namen zeigt `lpstat -p`.

| Variable | Bedeutung |
|---|---|
| `DRUCKER_ETIKETT` | CUPS-Queue des Etikettendruckers (Pflicht für Etiketten) |
| `DRUCKER_ETIKETT_URI` | `ipp://host:631/ipp/print`, falls die Queue keine ipp/dnssd-Adresse hat |
| `DRUCKER_DOKUMENT` | Queue für Dokumente (sonst CUPS-Standarddrucker) |
| `DRUCKER_AUSGABE` | Ordner für Vorschauen und PDFs (Standard `~/.cache/drucker-mcp`) |
| `DRUCKER_SCHRIFT` | TTF für Etiketten (Standard: Arial Bold bzw. DejaVu Sans Bold) |
| `DRUCKER_CHROME` | Pfad zu Chrome/Chromium |
| `DRUCKER_ETIKETT2_URL` | Basis-URL eines zweiten Etikettendruckers als HTTP-Dienst (optional) |
| `DRUCKER_ETIKETT2_TOKEN` | Token für dessen `POST /print` — oder `DRUCKER_ETIKETT2_KEYCHAIN` = Name des macOS-Keychain-Eintrags |
| `DRUCKER_NIIMBOT_PORT` | serieller Port des Niimbot (optional; sonst automatisch über USB-VID `0x3513`) |
| `DRUCKER_NIIMBOT_ROLLEN` | weitere Niimbot-Rollen als JSON, z. B. `{"12345678": "50x30"}` oder `"50x30 rot"` |
| `DRUCKER_NIIMBOT_ROLLEN_DATEI` | JSON-Datei mit selbst angelegten Rollen (Standard `~/.config/drucker-mcp/niimbot-rollen.json`), gleiches Format; `DRUCKER_NIIMBOT_ROLLEN` hat Vorrang |

## Zweiter Etikettendrucker über HTTP (ab 0.2.0)

Für einen Brother QL, der per USB an einem anderen Rechner hängt (z. B. ein QL-570 an einem Linux-Server). Dort läuft ein kleiner Dienst mit [brother_ql_next](https://pypi.org/project/brother_ql_next/), der zwei Aufrufe anbietet:

| Aufruf | Antwort |
|---|---|
| `GET /status` | `{"modell": "QL-570", "medium": "62x29"}` — `medium` ist die brother_ql-Label-ID der eingelegten Rolle, vom Gerät gelesen |
| `POST /print?label=<id>&kopien=<n>` mit PNG im Body, Header `X-Token` | `{"gedruckt": n, "medium": "<id>"}`; passt `label` nicht zur eingelegten Rolle: **409, nichts gedruckt** |

Ein lauffähiges Beispiel (Docker, CUPS-Freigabe + Dienst, am QL-570 erprobt) liegt unter [`beispiele/brother-ql-dienst`](beispiele/brother-ql-dienst/).

Der MCP-Server rendert das Etikett genau in der Punktzahl, die brother_ql für das Label erwartet (z. B. 62 × 29 → 696 × 271). Unterstützt sind alle 28 brother_ql-Formate: endlos 12–103 mm, vorgestanzt 17 × 54 bis 104 × 164, rund Ø 12/24/58. Querformat-Etiketten werden quer beschriftet, Hochformat längs. Die Rolle wird vor jedem Druck gelesen, vom MCP-Server und noch einmal vom Dienst.

## Niimbot per USB (ab 0.3.0)

Niimbot-Drucker (am **B2 Pro** erprobt) sprechen über das USB-Kabel dasselbe serielle Protokoll wie über Bluetooth. Der Server druckt damit direkt, ohne App und ohne Konto (Protokoll nach [niimprint](https://github.com/AndBondStyle/niimprint) und [niimbluelib](https://github.com/MultiMote/niimbluelib)).

- **Rolle per RFID:** Jede Niimbot-Rolle hat ein RFID-Tag mit Artikelnummer, Zähler und **Etikettenart** (Lücke, Schwarzmarke …). Die Etikettenart wird vor jedem Druck gelesen und an den Drucker gegeben; mit der falschen schiebt er mehrere Etiketten durch.
- **Größe:** steht nicht im Tag. Bekannte Artikelnummern sind eingebaut (50 × 30 weiß, 50 × 30 Rot/Schwarz), weitere über `DRUCKER_NIIMBOT_ROLLEN` oder die Rollendatei (die Etiketten-App fragt danach und schreibt sie). Rechteckige Rollen von 20 bis 50 mm Breite; am Gerät geprüft sind 50 mm und rund 34 mm. Unbekannte Rolle → Abbruch mit der Artikelnummer in der Meldung.
- **Rot/Schwarz:** auf Rot/Schwarz-Rollen `rote_zeilen=[2]` (Zeilennummern ab 1) und `rahmen_rot=True`. Auf einer einfarbigen Rolle wird Rot abgelehnt.
- **Layout:** Text quer über die 50 mm, Druckbreite 560 Punkte bei 300 dpi, 1 mm Rand oben und 2 mm unten (am Gerät gemessen: unten druckt der B2 Pro die letzten ~1,4 mm nicht). Die Vorschau zeigt genau das Druckbild.
- Vor dem Druck wird die Rolle erneut gelesen; wurde sie seit der Vorschau gewechselt, wird nicht gedruckt.
- Der Zähler im Tag zählt gedruckte Etiketten.

## Dienst für eine Etiketten-App (ab 0.4.0)

`drucker-app-dienst` ist die Grundlage für eine eigene Oberfläche. Er nutzt dieselben Drucker und dasselbe Layout wie der MCP-Server, liest JSON-Zeilen von stdin und schreibt JSON-Zeilen nach stdout. Er öffnet keinen Netzwerk-Port und endet mit der App. Eine Oberfläche liegt diesem Repo nicht bei.

```
echo '{"id": 1, "op": "liste"}' | uv run drucker-app-dienst --vorlagen vorlagen.json
```

- **Aktionen:** Drucker und Rolle lesen, Live-Vorschau, Drucken, Vorlagen verwalten und tauschen, Serien aus CSV oder Numbers, Makros, neue Niimbot-Rollen anlegen, Entwürfe per Chat. Alle Namen stehen in `OPS` in `app_dienst.py`.
- **Layout:** Schriftstufe je Zeile, linksbündig, Hoch- und Querformat und automatische Länge auf Endlosrollen.
- **Makros:** `{datum}`, `{datum+30}`, `{datum lang}`, `{tag}`, `{monat}`, `{kw}`, `{jahr}`, `{uhrzeit}` und `{nr}` (laufende Nummer). Sie werden bei jedem Druck neu ausgefüllt und bleiben in Vorlagen stehen. Im MCP-Server selbst gibt es nur `{datum}`.
- **Sicherheit:** Gedruckt wird nur bei `op="drucken"`. Die Rolle wird direkt davor neu gelesen; weicht sie von der Vorschau ab, wird nichts gedruckt. Der Chat hat keine Werkzeuge und kann nicht drucken.
- **Einstellungen:** die `DRUCKER_*`-Variablen von oben. Sind keine gesetzt, übernimmt der Dienst sie aus dem Eintrag `drucker` in `~/.claude.json`.
- **Optional:** Der Chat braucht ein installiertes Claude Code (`claude` im Pfad oder `CLAUDE_CLI`). Numbers-Dateien brauchen den Zusatz `numbers` (`uv sync --extra numbers`).

## Warum IPP und nicht der Brother-Rasterstatus

Der Brother-Rasterbefehl `ESC i S` über Port 9100 bleibt im Netzwerkbetrieb stumm. Auch CUPS liefert `media-ready` für eine Bonjour-Queue nicht. Der Drucker selbst beantwortet `Get-Printer-Attributes` aber sauber (`media-ready`, `media-col-ready`). Der Server spricht das mit einem kleinen IPP-Client in reinem Python, ohne `ipptool`.

Kein Docker-Image: Der Server braucht das CUPS des Hosts.

## Lizenz

MIT. Die mitgelieferte Schrift Noto Emoji steht unter der SIL Open Font License 1.1 (`src/drucker_mcp/schrift/OFL.txt`).
