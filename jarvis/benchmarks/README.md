# Latenz lokal prüfen

Beide Programme aus dem Verzeichnis `jarvis/` mit den Entwicklungsabhängigkeiten ausführen. Sie legen ihre Datenbank vorübergehend an.

## Gemini-Verbindungsprüfung

`python -m benchmarks.gemini_transport` führt die Verbindungsprüfung dreimal gegen einen lokalen HTTP-Server aus. Im dritten Durchlauf schließt der Server die erste Verbindung vor der Antwort. Die JSON-Zeilen enthalten die von JARVIS gemeldete Dauer, die Anzahl eingegangener Anfragen und die Zeit zwischen erster und letzter Anfrage. Der Versuch isoliert das Verhalten des SDK bei einem Verbindungsabbruch. Die Antwortzeit des Google-Dienstes muss separat gemessen werden.

## Lokale Sprachsteuerung

`python -m benchmarks.voice_audio --voice /pfad/de.onnx --models-dir /pfad/modelle` benötigt Linux mit libseccomp, piper-tts, SciPy, eine deutsche Piper-Stimme samt benachbarter Datei `de.onnx.json` und das lokal installierte Kroko-Modell im Modellverzeichnis.

Das Programm speist zehn synthetische Lichtbefehle in Echtzeit nach erkannter Aktivierung ein. Kroko erkennt die Sprache und Piper erzeugt die Antworten. Miniserver und Audioserver werden simuliert. Jede JSON-Zeile zeigt den Schaltaufruf sowie die Übergabe der Audiodatei (`file_ms`) relativ zum Satzende. `word_ms` addiert die Zeit bis zum ersten Signal über der Amplitudenschwelle in der Datei. Für die tatsächliche Wiedergabe im Raum kommt die Latenz des Audioservers hinzu.

Ab Durchlauf drei ist der Cache für die Schaltbestätigungen vorgewärmt. Ab Durchlauf sieben simuliert das Programm zusätzlich einen kürzeren Audiovorlauf. Für vergleichbare Laufzeiten die Messung ohne parallel laufende Tests ausführen.
