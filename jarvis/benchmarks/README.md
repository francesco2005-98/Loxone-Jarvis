# Latenz lokal prüfen

Beide Programme aus dem Verzeichnis `jarvis/` mit den Entwicklungsabhängigkeiten ausführen. Sie legen ihre Datenbank vorübergehend an.

## Gemini-Verbindungsprüfung

`python -m benchmarks.gemini_transport` führt die Verbindungsprüfung dreimal gegen einen lokalen HTTP-Server aus. Im dritten Durchlauf schließt der Server die erste Verbindung vor der Antwort. Die JSON-Zeilen enthalten die von JARVIS gemeldete Dauer, die Anzahl eingegangener Anfragen und die Zeit zwischen erster und letzter Anfrage. Der Versuch isoliert das Verhalten des SDK bei einem Verbindungsabbruch. Die Antwortzeit des Google-Dienstes muss separat gemessen werden.

## Gemini-Ausfälle

`python -m benchmarks.gemini_faults` spielt gut fünfzig Störungen durch (Kontingent, Überlastung, langsames oder ausbleibendes erstes Wort, Stillstand, Abbruch, leere, abgeschnittene oder gesperrte Antwort, erfundene und wiederholte Werkzeugaufrufe, falsche Sprache, Websuche) und zeigt, was der Raum nach wie vielen Sekunden hört, wie viele Anfragen es brauchte und ob der Raum danach frei ist. Der Server ist eine örtliche Nachbildung der Schnittstelle, ein Schlüssel ist nicht nötig. Wie schnell Google selbst antwortet, zeigt das nicht. Einzelne Fälle: `python -m benchmarks.gemini_faults "503" "Suche hängt"`.

## Lokale Sprachsteuerung

`python -m benchmarks.voice_audio --voice /pfad/de.onnx --models-dir /pfad/modelle` benötigt Linux mit libseccomp, piper-tts, SciPy, eine deutsche Piper-Stimme samt benachbarter Datei `de.onnx.json` und das lokal installierte Kroko-Modell im Modellverzeichnis.

Das Programm speist zehn synthetische Lichtbefehle in Echtzeit nach erkannter Aktivierung ein. Kroko erkennt die Sprache und Piper erzeugt die Antworten. Miniserver und Audioserver werden simuliert. Jede JSON-Zeile zeigt den Schaltaufruf sowie die Übergabe der Audiodatei (`file_ms`) relativ zum Satzende. `word_ms` addiert die Zeit bis zum ersten Signal über der Amplitudenschwelle in der Datei. Für die tatsächliche Wiedergabe im Raum kommt die Latenz des Audioservers hinzu.

Ab Durchlauf drei ist der Cache für die Schaltbestätigungen vorgewärmt. Ab Durchlauf sieben simuliert das Programm zusätzlich einen kürzeren Audiovorlauf. Für vergleichbare Laufzeiten die Messung ohne parallel laufende Tests ausführen.

## Gemini-Sprachstream

`python -m benchmarks.gemini_stream` sendet drei synthetische Fragen mit gewünschter Antwortlänge von einem, drei und acht Sätzen an Google. Der Schlüssel kommt aus der Umgebungsvariable `GEMINI_API_KEY`; mit `--model` lässt sich das Modell der Installation wählen. Jede Messung zeigt die Zeit bis zur Übergabe des ersten Textsegments an die Sprachausgabe und die Zeit bis zur vollständigen Antwort. Die Messung verwendet eine temporäre, leere Hauskonfiguration und simuliert die Wiedergabe. Die tatsächliche Lautsprecherlatenz erfordert eine Messung im Haus.

## Spracherkennung im Raum

`python -m benchmarks.stt_eval --models /pfad/modelle` lässt die Sätze der Routing-Prüfung von Piper-Stimmen sprechen, verschlechtert sie wie ein Raummikrofon (Nachhall, Lüfter, Fernseher, leise, übersteuert, angeschnitten) und schickt sie durch Satzerkennung, Kroko, den zweiten Blick (`voice/ear.py`), die Namenskorrektur und die Befehlslogik des simulierten Hauses. Benötigt `piper-tts` und im Modellverzeichnis die Ordner `kroko`, `thorsten`, `kerstin`, `eva`, `ramona`, `karlsson`. Kroko legt dort eine Datei `bpe.vocab` ab, das Verzeichnis muss also nicht schreibgeschützt sein.

`--split dev` ist der Teil zum Abstimmen. Ohne Angabe laufen Sätze aus `routing_holdout.tsv` mit zwei Stimmen, die beim Abstimmen nicht vorkamen. `--per 5` nimmt je Satz fünf der elf Bedingungen, `--misses` zeigt jeden Fehlschlag.

Zurückgehaltener Teil, `--per 5`, 620 Aufnahmen, gleiche Aufnahmen und gleiche Befehlslogik für beide Zeilen, Angaben in Prozent:

| Stand | Wortfehler | Satz fehlerfrei | Befehl richtig | falsch geschaltet | offene Frage richtig |
|---|---|---|---|---|---|
| vorher | 46,8 | 21,0 | 25,6 | 0 | 78,2 |
| nachher | 33,2 | 30,8 | 38,7 | 0 | 95,1 |

Befehle richtig nach Bedingung, vorher und nachher: ohne Störung 38,9 und 52,8, zwei Meter Abstand 50,0 und 64,7, vier Meter 27,8 und 44,4, leise 21,6 und 51,4, Fernseher leise 22,9 und 45,7, Fernseher laut 5,4 und 5,4.

Das ist künstliche Sprache mit künstlichen Störungen. Die beiden Stimmen des zurückgehaltenen Teils sind undeutlicher als Menschen, die Werte taugen deshalb zum Vergleich zweier Stände und nicht als Trefferquote im Haus. Gegen einen laut laufenden Fernseher hilft keine der Änderungen.
