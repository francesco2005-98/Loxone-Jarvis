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

## Satzende und Weg bis zum ersten Ton

`python -m benchmarks.durchlauf --models /pfad/modelle --uhr` zerlegt für jeden Satz die Zeit vom letzten Wort bis zum Schalten und bis zum ersten Ton. Mit `--uhr` läuft eine gedachte Uhr: Warten wird übersprungen, Rechnen zählt als Rechenzeit. Die Werte bleiben damit auch auf einem ausgelasteten Rechner vergleichbar, die Laufzeit im Haus geben sie nicht wieder.

`python -m benchmarks.satzende --models /pfad/modelle` prüft Sätze mit Denkpausen von 350 bis 1100 ms, langsame Sprecher und Befehle, die nach einem Atemzug weitergehen. Gezählt werden abgeschnittene Sätze und Schaltungen, die der ganze Satz nicht ausgelöst hätte. `--teil dev` dient zum Abstimmen, `halt` und `frisch` haben andere Sätze und Stimmen (`frisch`: `miro-high`, `dii-high`, `pavoque-low`). `--kurz` stellt schnell gesprochene kurze Fragen gegen Husten, Klicken, Fernsehfetzen und Reste des Weckworts. `--lesung` nimmt vorgelesene Sätze von Menschen (FLEURS).

## Spracherkennung im Raum

`python -m benchmarks.stt_eval --models /pfad/modelle` lässt die Sätze der Routing-Prüfung von Piper-Stimmen sprechen, verschlechtert sie wie ein Raummikrofon (Nachhall, Lüfter, Fernseher, leise, übersteuert, angeschnitten) und schickt sie durch Satzerkennung, Kroko, den zweiten Blick (`voice/ear.py`), die Namenskorrektur und die Befehlslogik des simulierten Hauses. Benötigt `piper-tts` und im Modellverzeichnis die Ordner `kroko`, `thorsten`, `kerstin`, `eva`, `ramona`, `karlsson`. Kroko legt dort eine Datei `bpe.vocab` ab, das Verzeichnis muss also nicht schreibgeschützt sein.

`--voices natural` nimmt statt Piper zehn Supertonic-Stimmen, die Menschen deutlich näher kommen (Ordner `supertonic` im Modellverzeichnis). Auch hier kommt keine Stimme in beiden Teilen vor.

`--split dev` ist der Teil zum Abstimmen. Ohne Angabe laufen Sätze aus `routing_holdout.tsv` mit zwei Stimmen, die beim Abstimmen nicht vorkamen. `--per 5` nimmt je Satz fünf der elf Bedingungen, `--misses` zeigt jeden Fehlschlag.

Zurückgehaltener Teil, `--per 5`, 620 Aufnahmen, gleiche Aufnahmen und gleiche Befehlslogik für beide Zeilen, Angaben in Prozent:

| Stand | Wortfehler | Satz fehlerfrei | Befehl richtig | falsch geschaltet | offene Frage richtig |
|---|---|---|---|---|---|
| vorher | 46,8 | 21,0 | 25,6 | 0 | 78,2 |
| nachher | 33,2 | 30,8 | 38,7 | 0 | 95,1 |

Befehle richtig nach Bedingung, vorher und nachher: ohne Störung 38,9 und 52,8, zwei Meter Abstand 50,0 und 64,7, vier Meter 27,8 und 44,4, leise 21,6 und 51,4, Fernseher leise 22,9 und 45,7, Fernseher laut 5,4 und 5,4.

Das ist künstliche Sprache mit künstlichen Störungen. Die beiden Stimmen des zurückgehaltenen Teils sind undeutlicher als Menschen, die Werte taugen deshalb zum Vergleich zweier Stände und nicht als Trefferquote im Haus. Gegen einen laut laufenden Fernseher hilft keine der Änderungen.

## Abnahme mit zurückgehaltenen Sätzen

`python -m benchmarks.abnahme` beurteilt einen fertigen Stand von außen. `abnahme_saetze.tsv` enthält 155 Aufträge und Fragen und 64 Sätze Gerede, das nichts schalten darf. Sie wurden geschrieben, ohne die Muster oder die anderen Testsätze zu kennen. **Nicht zum Abstimmen verwenden**: Wer einen Fehlschlag aus dieser Datei gezielt behebt, macht die Zahl wertlos. Ist ein Satz einmal bekannt geworden, gehört er ersetzt und der Vergleichslauf wiederholt.

Gesprochen wird mit den zehn Supertonic-Stimmen und den Piper-Stimmen miro, dii und pavoque, in acht Bedingungen: nah, zwei Meter, vier Meter, Lüfter, leise, leiser Fernseher, lauter Fernseher, angeschnittener Anfang. Der Ton geht in den echten Ablauf ab dem Weckwort, geschaltet wird im simulierten Haus, Gemini ist eine Attrappe. Jedes dritte Gespräch führt Friday. Eine Person wohnt im Haus, und ihre Stimme gilt immer als erkannt, sonst käme keine Torfrage zustande.

```
python -m benchmarks.abnahme --models M --supertonic ST --cache TON --shard 1/4 --save vorher   # ebenso 2/4 bis 4/4, gern gleichzeitig
python -m benchmarks.abnahme --bericht vorher --misses     # Tabelle über alle Teile
python -m benchmarks.abnahme --compare vorher nachher      # jeder Rückschritt einzeln, Rückgabewert 1 bei neuem Fehlschalten
python -m benchmarks.abnahme --text --save vorher-text     # ohne Ton, in Sekunden
```

`M` braucht `kroko`, möglichst `parakeet` und `voxlock`, dazu `miro-high`, `dii-high` und `pavoque-low`. Fertige Aufnahmen bleiben in `--cache`; für einen Vergleich denselben Ordner benutzen, Piper spricht sonst jedes Mal etwas anders. Zwei Läufe nur mit demselben `--per` vergleichen (Vorgabe: drei Bedingungen je Gespräch, 0 nimmt alle acht).

Die Uhr ist simuliert: Warten kostet nichts, jede Erkennung dauert für den Ablauf 0,25 Sekunden, und es ist immer derselbe Dienstagabend. Gehörtes, Befehle und Antworten sind dadurch bei jedem Lauf gleich, auch unter Last und unabhängig von der Aufteilung. `pause` und `ton` sind deshalb simulierte Millisekunden ab dem letzten Wort (`ton` ohne die Zeit der Stimme und des Audioservers), `hoeren`, `blick` und `denken` gemessene Prozessorzeit. Die echte Wartezeit misst `benchmarks.durchlauf`.

`Befehl %` zählt nur, wenn genau die erwarteten Befehle kamen. Ein Auftrag, den Gemini im Haus ausführen würde, zählt hier als nicht erfüllt. `falsch` und `Gerede schaltet` müssen null sein. Jedes Gespräch hat eine feste Stimme und läuft nur in einem Teil der Bedingungen, die Zeilen der Tabelle enthalten also verschiedene Sätze: Sie taugen zum Vergleich zweier Stände, nicht zum Vergleich der Bedingungen oder Stimmen untereinander. Sätze, die ein missglücktes Gespräch fortsetzen, zählen nicht in die Prozente, ein falscher Befehl darin aber schon.
