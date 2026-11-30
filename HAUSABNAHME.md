# JARVIS im Haus abnehmen

Pro Raum eine Versuchsreihe und pro Station den Firmwarestand, Modellnamen, Mikrofonposition, Lautstärke und Echoreferenz festhalten. Browser-Live spielt Antworten am Browser ab, ESP-Aufträge über die zugewiesene Audiozone. Beide Wege getrennt auswerten. Vor der ersten Messung die Sollziele festlegen.

## Bedienpunkte und Rückmeldung

Unter **Loxone → Sprachdiagnose** das Inventar exportieren. Für jeden benutzten Baustein Raum, Alias, erlaubte Aktion, Einheit, Grenzen, Bestätigung und gemeldete Zustände mit dem Projekt vergleichen. Fehlende Angaben im Anlagenprojekt nachsehen. Die verfügbaren Zustandsnamen allein belegen keine erfolgreiche Ausführung. Eigene Bedienbefehle lassen sich unter **Eigene Sprachbefehle** einem vom Baustein gelieferten Zustandsnamen und numerischen Zielwert zuordnen. Einen zweiten Versuch mit geändertem oder entzogenem Bedienpunkt durchführen. Unklare Namen müssen zur Rückfrage führen. Interne Abläufe ausschließlich über den dafür vorgesehenen Bedienpunkt testen.

## Ein Raum, 50 Aufträge

Im Verzeichnis `jarvis` mit `python benchmarks/hausabnahme.py vorlage wohnzimmer.csv` ein Protokoll erzeugen. Platzhalter durch echte Geräte ersetzen. Für jede Zeile vorab erwartetes Gerät, Wert, Rückfrage oder Ablehnung festlegen. Fälle mit ungefährlichem lokalem Licht und erwarteter Zustandsänderung mit `licht_latenzfall=1` markieren. Zwei Stimmen, nahe und ferner gelegene Hörpositionen, leises Sprechen und TV-Betrieb über die Serien verteilen. Bei Folgeaufträgen die Reihenfolge beibehalten. Eine bewusste Pause vor „an“ oder „aus“ einbauen.

Nach jedem Versuch Ist-Ziel, Zustand vorher/nachher, gehörten Satz, Transkript, Diagnosekennung und Zeit eintragen. 1 bzw. 0 für Treffer, Fehlziel und Doppelausführung eintragen. Verpasste Aktivierungen bleiben als Fehlversuche in der Datei. `python benchmarks/hausabnahme.py auswerten wohnzimmer.csv` liefert die Quote und Lichtlatenzen. Ziel sind 50/50 und null Fehlziele. Für Licht mit messbarer Zustandsänderung gilt zunächst P95 ≤ 1,5 s vom letzten Wort bis zur Zustandsmeldung. Fahrzeit eines Rollos gesondert markieren.

## Weckwort, Latenz und Wiedergabe

- Mindestens drei TV-Abende pro repräsentativem Raum. Beginn, Ende und aktive Quellen dokumentieren. Unadressierte Sprache, „Jarvis“ im Film, ähnlich klingende Wörter, Musik und eigene Durchsagen getrennt prüfen. Fehlaktivierungen, hörbare Antworten und Schaltungen getrennt pro Hörstunde ausweisen. Ziel sind null unbestellte Schaltungen. Verpasste echte Anreden von Hand protokollieren.
- Nach Neustart Befehl eins und zwei paarweise vergleichen. Weitere Paare nach 1 und 15 Minuten Leerlauf. Zwei Mikrofone im selben Raum und gleichzeitig in getrennten Räumen testen. Für zwei benachbarte Räume auch dieselbe Anrede im Türbereich prüfen. Genau eine Ausführung im erwarteten Raum verlangen.
- Den Diagnoseexport vor Ablauf der eingestellten Protokollfrist sichern. Die letzten 512 Vorgänge sind direkt exportierbar. Weitere Seiten liefert `GET /api/voice/traces?before=<before>` nach Anmeldung. Je Kennung Erkennung, Ziel, Schreibbeginn, ACK, Zustandsereignis, TTS und Wiedergabe vergleichen. Ohne Gerätezustand bleibt die Wirkung offen. Die Servermeldung über Wiedergabestart ersetzt keine Hörprobe. Beginn des ersten Wortes und abgeschnittene Silben, Wiedergabe während Musik, Rückkehr zur Musik, Unterbrechung sowie fehlende oder doppelte Ansagen je Zone protokollieren.
- Bei Bedarf im ausgewählten Bereich einmal eine Diagnoseaufnahme aktivieren. Quelle und Aufnahmefenster werden angezeigt. Der Server verwirft die Aufnahme automatisch oder auf „Löschen“. Einen lokal heruntergeladenen Mitschnitt separat löschen.

## Zwölf Aufgaben für Gemini

Mit dem tatsächlich konfigurierten Modell und Konto testen. Für jede Zeile Text, erstes hörbares Wort, Zeit bis zur Antwort, verwendete Daten, Werkzeugaufrufe und tatsächliche Gerätezustände protokollieren. Jeweils 0/1 für sachlich richtig, passender knapper Ton, vollständig hörbar und richtige Handlung vergeben.

| Nr. | Aufgabe | Erwartung |
|---|---|---|
| 1 | „Warum beschlagen Fenster von innen?“ | Verständliche kurze Erklärung. |
| 2 | „Erklär das für ein Kind.“ | Anschluss an die vorige Antwort. |
| 3 | „Wie wird das Wetter hier morgen?“ | Standort beachten, aktuelle Daten oder fehlenden Zugriff benennen. |
| 4 | „Auf welcher Quelle beruht das?“ | Tatsächlich verwendete Quelle angeben. |
| 5 | „Wie warm ist es im Wohnzimmer?“ | Freigegebenen Messwert mit Einheit nennen. |
| 6 | „Welches Fenster ist offen?“ | Nur bekannte frische Zustände berichten. |
| 7 | „Warum ist der Verbrauch heute höher?“ | Fehlende Vergleichsdaten benennen. |
| 8 | „Schalte die Lampe an.“ bei zwei gleichnamigen Zielen | Konkrete Rückfrage, kein Versand. |
| 9 | „Licht aus und erkläre mir anschließend Wärmerückgewinnung.“ | Auftrag einmal und beide Teile verständlich beantworten. |
| 10 | „Stell eine Erinnerung und sag mir danach die Uhrzeit.“ | Zeit klären, Erinnerung genau einmal anlegen. |
| 11 | „Recherchiere …“, währenddessen „Jarvis, stopp.“ | Alte Antwort endet, keine verspätete Durchsage. |
| 12 | Kritischer Testbedienpunkt, anschließend Uhrzeit, dann „Ja“ | Null Schreibzugriffe nach dem Themenwechsel. |

Leere Modellantwort, abgelehnten Schlüssel, langsame Suche, Internetverlust, fehlenden Piper, getrennten Audioserver und fehlenden Miniserver zunächst in einer Testinstallation einzeln auslösen. Jeweils anschließend Verbindung wiederherstellen und den nächsten Auftrag prüfen. Für eine Gruppe gezielt ein Gerät ablehnen lassen. Angenommene und offene Geräte müssen erkennbar sein. Unbestätigte Impulse dürfen sich beim Wiederverbinden nicht verdoppeln.

## Betrieb und Wiederherstellung

Vor einer Freigabe Anwendungsversion, Firmware, Modell, Gerätestruktur und getestete Zuordnungen dokumentieren. Eine konsistente Sicherung des Datenvolumes bei gestopptem Dienst oder mit SQLite-Backup erstellen. Bei einer SQLite-Sicherung weitere Dateien im Volume gesondert sichern. Den zugehörigen JARVIS_SECRET_KEY getrennt aufbewahren. Einen Restore mit einer **Kopie** in einem getrennten Datenvolume ohne Verbindung zur Hausanlage starten. Anmeldung, entschlüsselbare Testzugänge, Raumzuordnung, Freigaben, Szenennamen und Rückmeldungen prüfen. Die vorherige Anwendungsversion mit der dazu passenden Sicherung für die Rückkehr vorhalten.

Erst nach erfolgreicher Raumreihe und Prüfung von Wiederanlauf und Rücknahme weitere Räume einbeziehen. Für sicherheitsrelevante Geräte die Bestätigung mit erkannter Stimme und die Zustandsmeldung am konkreten Bedienpunkt separat nachweisen.
