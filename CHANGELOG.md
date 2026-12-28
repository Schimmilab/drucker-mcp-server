# Changelog

## Unveröffentlicht

- **Niimbot-Rollen mit zwei Etiketten nebeneinander** (nachleuchtend, 2 × 35 × 13 mm, am B2 Pro erprobt): Text entlang der langen Seite, `zeilen_rechts` für einen anderen Text auf dem rechten Etikett. `kopien` zählt dort Reihen.
- **App-Dienst:** Feld `rechts` für das rechte Etikett, `rolle` meldet mit `zwei`, wo es liegt (`rechts` oder `unten`). Der Chat kann beide Texte füllen.
- **Niimbot-Rollen mit zwei Etiketten übereinander** (transparent, 2 × 30 × 15 mm ohne Lücke): Der Drucker schiebt je Paar vor. `zeilen_rechts` ist dort das untere Etikett.
- **Niimbot-Rollen mit Etikettenblock** (weiß, 6 × 15 × 8 mm als 2 × 3): `zeilen_rechts` enthält dort eine Zeile je weiterem Etikett, fehlende bekommen den Text des ersten.

## 0.4.0 (2026-12-23)

- **Dienst für eine Etiketten-App** (`drucker-app-dienst`): JSON-Zeilen über stdin/stdout, kein Netzwerk-Port. Rolle lesen, Vorlagen, Live-Vorschau, Drucken und Entwürfe per Claude Code. Der Chat hat keine Werkzeuge und kann nicht drucken. Weicht die Rolle beim Druck von der Vorschau ab, wird nichts gedruckt.
- **Symbole und Bilder auf Etiketten.** Emojis stehen direkt in den Zeilen und werden einfarbig gedruckt (Noto Emoji, SIL OFL 1.1). `etikett_vorschau` und `etikett_drucken` nehmen `bild` (PNG, JPG; auf dem Mac auch HEIC, PDF, SVG), `bild_platz` und `bild_groesse`. Zeichnungen per Schwelle, Fotos gerastert. Zeichen, die keine Schrift kennt, werden abgelehnt.
- **App-Dienst:** Schriftstufe je Zeile, linksbündig, Vorlagen speichern, ändern, entfernen, exportieren und importieren, Serien aus CSV oder Numbers (Zusatz `numbers`).
- **Formatfüllend:** Ein Symbol oder Bild allein füllt das Etikett, auf runden Rollen bis zum Rand des Druckkreises. Mit Text zusammen richtet sich ein Symbol nach seiner Form statt nach dem Schriftkasten und wird größer.
- **Makros im App-Dienst:** `{datum}`, `{datum lang}`, `{tag}`, `{monat}`, `{kw}`, `{jahr}`, `{uhrzeit}` (Datum mit `+Tage`) und `{nr}` als laufende Nummer über die Kopien. Sie werden erst bei Vorschau und Druck ausgefüllt, der Chat lässt sie stehen.
- **Automatische Länge auf Endlosrollen** (`laenge_auto` im App-Dienst): Das Etikett wird so lang wie sein Inhalt, 12 bis 100 mm.
- **Hoch- und Querformat auf Endlosrollen** im App-Dienst (`format`). Hoch: Text über die Rollenbreite. Quer: um 90 Grad gedreht, entlang des Bandes. Die Vorschau zeigt das Etikett so, wie es aus dem Drucker kommt.
- **Neue Niimbot-Rollen** lassen sich über den App-Dienst anlegen (`rolle_anlegen`) und stehen in einer Datei, die auch der MCP-Server liest. Rechteckige Rollen jetzt ab 20 mm Breite (bisher nur 50 mm; schmalere noch nicht am Gerät geprüft).

## 0.3.1 (2026-12-21)

- **Niimbot: Kopien als ein Auftrag.** `kopien > 1` schickte bisher mehrere Druckaufträge direkt hintereinander; der B2 Pro beantwortet den zweiten nicht (PageStart ohne Antwort), es kam nur ein Etikett. Jetzt steht die Anzahl in PrintStart und SetPageSize, der Drucker druckt die Kopien selbst; gewartet wird, bis alle gedruckt sind. Am Gerät: 3 Kopien, RFID-Zähler 2 → 5 (zählt Etiketten). Test mit Sabotage.

## 0.3.0 (2026-12-21)

- **Niimbot rund** (Ø 34 mm, Rot/Schwarz, am B2 Pro erprobt): Kreisrahmen mit 2 mm Rand statt Rechteck, Text im Quadrat darin; die schmale Rolle läuft mittig unter dem Kopf. Weitere runde Rollen über `DRUCKER_NIIMBOT_ROLLEN` mit `" rund"`.
- **Niimbot im Netz** (`DRUCKER_NIIMBOT_URL`): Beispiel `beispiele/niimbot-dienst` (HTTP-Dienst, gleiches `niimbot.py`); ist die URL gesetzt, gehen Rolle und Druck über den Dienst statt über USB. Unter Linux erprobt (cdc_acm, kein Treiber nötig).
- **Niimbot per USB** (`drucker='niimbot'`, am B2 Pro erprobt): direkt über das serielle Protokoll, ohne App und Konto. Rolle über ihr RFID-Tag (Artikelnummer, Etikettenart, Zähler); Etikettenart geht vor jedem Druck an den Drucker. Rot/Schwarz-Rollen: `rote_zeilen`, `rahmen_rot`. 1 mm Rand oben, 2 mm unten (der B2 Pro druckt die letzten ~1,4 mm nicht). Rolle wird vor dem Druck erneut gelesen. Neue Abhängigkeit `pyserial`. Tests `test_niimbot.py` (20) mit echten Bytefolgen vom Gerät; 4 Sabotagen je rot.

- **Beispiel `beispiele/brother-ql-dienst`**: Brother QL per USB als zweiter Etikettendrucker — CUPS-Freigabe (ptouch) + HTTP-Dienst in einem Container, am QL-570 erprobt. Im nächsten Release hervorheben.

## 0.2.1 (2026-12-06)

- **Alle 28 brother_ql-Formate** für den zweiten Drucker: Endlos 12–103 mm (inkl. `62red`), vorgestanzt 17 × 54 bis 104 × 164, rund Ø 12/24/58. Tabelle aus `brother_ql_next 0.12.0` ausgelesen, nicht von Hand. Korrektur: das 38 × 90-Format heißt dort `39x90` (0.2.0 hatte `38x90`).
- Vorgestanzt auf dem zweiten Drucker: Querformat (62 × 29 …) → Text quer, Hochformat (29 × 90 …) → Text längs. Test: Druckbild exakt in brother_ql-Größe für 62x29, 29x90, d24; Rundweg px → mm → px für jedes Format.

## 0.2.0 (2026-12-06)

- **Zweiter Etikettendrucker über HTTP** (`drucker='zweit'` in `etikett_rolle`, `etikett_vorschau`, `etikett_drucken`; `drucker_liste` zeigt ihn mit Rolle). Gedacht für einen USB-Brother an einem anderen Rechner, der einen kleinen brother_ql-Dienst anbietet (`GET /status`, `POST /print?label=…&kopien=…` mit `X-Token`). Konfiguration: `DRUCKER_ETIKETT2_URL` und `DRUCKER_ETIKETT2_TOKEN` oder `DRUCKER_ETIKETT2_KEYCHAIN`.
- brother_ql-Label-IDs (`62x29`, `62`, `38` …) werden auf den **druckbaren Bereich** abgebildet, damit das Bild exakt die erwartete Punktzahl hat (62 × 29 → 696 × 271, am QL-570 geprüft).
- Vorgestanzte Etiketten mit Text quer (Text läuft über die 62 mm) sind jetzt erlaubt, wenn die Länge der Etikettlänge entspricht. Auf dem zweiten Drucker wird bei vorgestanzten Etiketten immer quer gesetzt.
- Tests `test_zweit.py` (8).

## 0.1.5 (2026-11-18)

- `etikett_drucken` mit `kopien > 1` schickt jetzt je Kopie einen eigenen Auftrag. Vorher ging ein Auftrag mit `-n N` und `CutMedia=EndOfJob` raus, der Brother schnitt nur am Ende: N Etiketten am Stück. Test `test_kopien.py` (rot gegen 0.1.4).

## 0.1.4 (2026-11-05)

- Umfangsgrenze für `datei_drucken`: Mehr als 20 Druckseiten (Seiten im Bereich × Kopien) nur mit `bestaetigt=True`. Vorher konnte ein einzelner Aufruf ein beliebig langes PDF bis zu 50-mal drucken. Seitenzahl per `pypdf`, Prüfung vor der Übergabe an CUPS; die Antwort nennt den Umfang.

## 0.1.3 (2026-10-29)

- IPP: HTTP 503 wird bis zu zweimal wiederholt (Brother QL antwortet so bei mehreren Abfragen kurz hintereinander).
- Vorschau-Dateinamen eindeutig (Millisekunden + Zähler); vorher überschrieben sich Vorschauen derselben Sekunde.

## 0.1.2 (2026-10-29)

- `quer`: Text quer zur Rolle für kurze Etiketten (z. B. 25 × 38 mm auf 38-mm-Endlos), passend für schmale Klebeflächen ohne Nachschneiden. Nur auf Endlosrollen.

## 0.1.1 (2026-10-29)

- Größenstufe `groesse` für Etiketten (`klein`/`mittel`/`gross`, Standard `mittel`). Vorher füllte die Schrift immer die Rollenbreite, zwei kurze Zeilen mit QR ergaben auf 38 mm endlos ein 155-mm-Etikett (jetzt 70 mm).
- QR-Code skaliert mit dem Textblock, mindestens 15 mm.
- Vorschau quer und lesbar, Druckdatei getrennt (hochkant).
- Klartext-Fehler, wenn der Drucker nicht erreichbar ist.

## 0.1.0 (2026-10-29)

- Etiketten passend zur eingelegten Rolle: Rolle per IPP lesen (Bonjour-Queue wird selbst aufgelöst), Layout für Endlos- und vorgestanzte Rollen, Schrift automatisch, QR-Code, Rahmen, `{datum}`.
- Vorschau ohne Druck; Abbruch, wenn der Auftrag nicht zur Rolle passt.
- Dokumente: PDF direkt, Markdown/HTML per Chrome headless als A4-PDF; Farbe/SW, Duplex, Seitenbereich, Kopien.
- Druckaufträge anzeigen und abbrechen.
