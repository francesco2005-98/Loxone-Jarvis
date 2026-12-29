# Loxone-Jarvis

Sprachassistent mit Jarvis-Persönlichkeit für ein Loxone-Haus. Wakeword-Mikrofone in den Räumen, freie Sätze für das ganze Haus, Antwort als Durchsage über den Loxone Audioserver. Ein Repo, eine Coolify-Anwendung, laufende Kosten nur bei Google (Gemini).

- **Hören:** Seeed XIAO ESP32-S3 Sense mit „Jarvis“ auf dem Board. Erst der Satz danach geht an Jarvis.
- **Verstehen:** Spracherkennung lokal mit Kroko, einem deutschen Streaming-Modell von [Banafo](https://huggingface.co/Banafo/Kroko-ASR) (CC-BY-SA). Leise Sätze werden angehoben, ein einzelner Knacks hält sie nicht mehr unten. Jarvis hört jede Aufnahme zweimal zugleich ab, wie sie ist und mit Filter gegen Brummen, und sammelt mehrere Lesarten. Dabei stützt er sich auf die Sätze, die in diesem Haus üblich sind, mit den echten Namen der Räume, Geräte und Stimmungen. Jede Lesart wird in einer Kopie des Hauses geprobt, ohne Verbindung nach draußen: Ergibt sie hier einen Sinn? Erst dann entscheidet er. Als Satzende gilt eine Pause von 0,7 s; bei klaren Fragen und Befehlen genügen 0,4 bis 0,55 s, bei einem erkennbar unfertigen Satz („Stell den Timer auf …“) wartet er 1,5 s. Bei laufendem Fernseher endet er auch, wenn 2,5 s lang nur noch deutlich leisere Stimmen zu hören sind; leise Silben mitten im Satz brechen ihn nicht ab. In einer kurzen Pause kann Jarvis bereits Raum und Gerät bestimmen. Ist der Satz dann schon ein vollständiger, eindeutiger lokaler Befehl („Licht im Esszimmer an“), genügen 0,4 s Stille („Schnelles Satzende“ auf der KI-Seite, abschaltbar; nie bei Tor und Alarm). Die Namensliste für Whisper beginnt mit dem Raum, in dem gesprochen wird, seinen Geräten, Sprechweisen und Stimmungen, dann folgen alle Loxone-Räume und der Rest. Typische Verhörer werden repariert: „Nicht im Wohnzimmer an“ wird zu „Licht im Wohnzimmer an“, „S Zimmer“ zu „Esszimmer“; ein echtes „Mach das Licht nicht an“ bleibt eine Absage. Ein Schaltbefehl, der nicht wörtlich so gehört wurde, muss dem Gehörten nach Klang nahe sein. Fragen, Verneinungen und Zeitangaben bleiben dabei immer erhalten. Passt eine längere Lesart fast genauso gut („Außenlicht an“ statt „Licht an“), ging vermutlich das erste Wort verloren; dann schaltet Jarvis nicht einfach das Licht im Raum. Ergibt keine Lesart einen Sinn, hört Jarvis noch einmal hin: zuerst ohne den Fernseher, der nach dem Befehl weiterredet, dann mit einem zweiten, größeren Modell (Parakeet TDT 0.6B v3 von [NVIDIA](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), CC-BY-4.0). Das versteht echte Sprecher im Raum besser, braucht aber deutlich länger. Redet jemand anderes dazwischen, löst Jarvis die Stimme des Sprechers heraus (VoxLock von [Arbaz Siddiqui](https://github.com/arbazsiddiqui/voxlock), Apache-2.0) und hört sie noch einmal allein an. Als Stimmprobe dient nur der Anfang derselben Aufnahme, gespeichert wird nichts. Klare Befehle bleiben bei Kroko und so schnell wie bisher. Undeutliche Fragen gehen mit dem besseren Wortlaut an Gemini. Parakeet belegt rund 800 MB Arbeitsspeicher, VoxLock rund 400 MB. Sind beim Start keine 2 GB frei (für VoxLock danach noch 1 GB) oder ist der Server zu langsam, bleiben sie aus. Ob jemand spricht, entscheidet ein kleines Sprachmodell statt nur der Lautstärke; Lüfter und Brummen gelten nicht mehr als Sprache. Whisper small („wie bisher“) und base bleiben auf der Mikrofonseite wählbar. Für Gemini-Anfragen gehen Text und der benötigte Haus- und Gesprächskontext an Google.
- **Denken:** Gemini (Standard `gemini-3.8-flash`, auf der KI-Seite wählbar aus allen Modellen, die der eigene Schlüssel nutzen darf, oder mit eigenem Namen) mit den freigegebenen Bausteinen. Google-Suche nur bei offenen Fragen. Dauert die Suche länger als eine Sekunde oder eine andere Antwort länger als 2,5 Sekunden, sagt Jarvis einmal „Einen Moment, Sir.“, und danach die Antwort. Schweigt Gemini, bricht er nach etwa 10 Sekunden ab (Websuche 18) und sagt das. Die Länge richtet sich nach der Frage: eine Auskunft ein bis zwei Sätze, Wissen und Rat bis zu sechs; was darüber hinausgeht, wird nicht vorgelesen. Markdown, Aufzählungszeichen, Links und Emojis werden vor dem Sprechen entfernt. Hat er einen Satz nicht verstanden, sagt er das, statt zu schweigen, am Raummikrofon wie im Live-Modus. „Sag Hallo zu Jakob“ spricht er selbst aus, statt nur „Sehr wohl“ zu bestätigen. Mit „Erklär mir ausführlich …“, „genauer“ oder „Erzähl mir mehr“ erklärt Jarvis in etwa zehn Sätzen. Bemerkungen wie „Es ist zu dunkel“ gehen an Gemini und werden als Wunsch verstanden. Ein höheres „Nachdenken“ kürzt die gesprochene Antwort nicht mehr, und ein vom Längenlimit abgeschnittener Satz wird nicht vorgelesen.
- **Handeln:** Miniserver über die Websocket-Schnittstelle, nur freigegebene Bausteine. Alarm, Schloss und Garage erst nach gesprochenem „Ja“. „Spiel Jazz im Wohnzimmer“ sucht am Audioserver eine Spotify-Playlist und startet sie in der Zone. Spotify muss dort angemeldet sein.
- **Sprechen:** Piper lokal, als Durchsage über den Audioserver, in der Zone, die dort denselben Namen trägt. Musik läuft danach weiter. Die Verbindung zum Audioserver bleibt offen, damit die erste Ansage nach einer Pause nicht erst neu aufgebaut wird. Beginnt eine Ansage nicht, wird sie einmal wiederholt. Bei einer verlorenen Quittung werden wiederholbare Zustandsbefehle erneut versucht. Impulsbefehle können mit unbestätigtem Empfang enden. Ein „Jarvis“ während der Ansage bricht sie ab. Seine eigene Stimme und der Nachhall danach starten keinen neuen Satz. Die Durchsage wird in jeder Zone mit Pause beendet. Lief dort Musik, startet sie danach wieder. Ob der Audioserver die Pause während einer Durchsage annimmt, steht im Protokoll. Dasselbe gilt im Live-Modus: das Mikrofon bleibt dabei offen und die laufende Antwort stoppt. Nach einer Antwort geht der nächste Satz, auch wenn er wieder mit „Jarvis“ beginnt. „Jarvis, stopp“ oder „Jarvis, danke“ lässt ihn einfach schweigen.
- **Tempo:** Licht, Dimmen, Farbe, Heizung, Fenster, Lamellen, Rollos, Musik, Zustand, Uhrzeit, Datum, Timer und, nach einem Ja, Tor und Alarm beantwortet Jarvis sofort ohne Gemini, trotzdem in seiner Persönlichkeit und mit wechselndem Satz, statt jedes Mal „Das Licht ist an“ zu sagen: Gemini formuliert dafür einmal einen Satzvorrat aus dem System-Prompt, Jarvis wechselt die Formulierungen ab und spricht sie mit derselben Stimme. Schaltet Gemini, bestätigt Jarvis selbst aus dem, was wirklich gesendet wurde, und fragt Gemini danach nicht noch einmal. Dieselbe Geräteaktion wird in einem Satz höchstens einmal gesendet, auch wenn das Modell sie wiederholt anfordert; ein Taster bekommt also nie einen zweiten Impuls. Bei Musik, Timern und Notizen liefert Gemini die Bestätigung im selben Aufruf mit. Spracherkennung startet schon in der ersten Pause, die Verbindung zu Gemini wird beim Weckwort vorgewärmt. Bei direkten Gerätebefehlen erhält der Miniserver den Auftrag vor der Formulierung der Bestätigung. Bestätigt wird in ganzen Sätzen, die beschreiben, was gerade geschieht, ohne einen Zustand zu behaupten: „Sehr wohl, Sir. Ich schalte das Licht im Esszimmer ein.“, „Das Rollo Terrasse fährt herunter, Sir.“, „Ich stelle die Heizung im Bad auf 22,5 Grad.“ Kennungen wie „M34“ werden nicht vorgelesen, mehrere Kreise eines Raums zu einem Satz zusammengefasst. Unter „Bestätigung“ auf der KI-Seite genügt auf Wunsch ein kurzes „Sehr wohl, Sir.“. Vorgemerktes klingt so: „Sehr wohl, Sir. In 5 Minuten schalte ich das Deckenlicht aus.“ Das Vorab-Erzeugen dieser Sätze wartet, solange jemand mit Jarvis spricht, und pausiert zwischen den Sätzen, damit es der Spracherkennung keine Rechenzeit nimmt. Gesprochene Sätze liegen auf der Festplatte (`/data/tts-cache`, auch nach einem Neustart) und beim Audioserver unter einem Namen, der aus dem Inhalt gebildet wird. Ein wiederholter Satz braucht deshalb weder Piper noch einen Upload. Die Loxone-Seite zeigt beim letzten Satz Erkennung, KI, Stimme und Audioserver getrennt.
- **Geräteverständnis:** Jarvis kennt Licht, Dimmer, Farbe, Schalter, Taster, Rollos mit Lamellen, Fenster, Tore, Raumregler, Alarm, Auswahl- und Wertbausteine sowie Sensoren (Temperatur, Verbrauch, Fensterüberwachung, Anwesenheit, Texte). Zustände liest er so, wie man sie sagt („40 % geschlossen, Lamellen 50 %“, „2 offen, 1 gekippt“), und versteht unterschiedliche Formulierungen für dieselbe Aktion: „Stelle die Heizung auf Automatisch um“, „Heizung auf Automatik“ und „Schalt auf Heizen“ meinen denselben Regler, ebenso „Rollos zumachen“, „Licht anmachen“, „Brennt das Licht“ oder „Dreh die Musik lauter“. Sensoren sind nur zum Ablesen und von Anfang an freigegeben. „Wie warm ist es im Bad/draußen?“ beantwortet er sofort. Ein Verbindungsabbruch erscheint im Protokoll.
- **Timer und Erinnerungen:** „Stell mir einen Timer in 1 Stunde, da ist das Essen fertig“, „Erinnere mich um 18 Uhr daran, dass ich den Müll rausbringe“, „Wie lange läuft der Timer noch?“ und „Brich den Timer ab“ laufen sofort ohne Gemini (Dauern wie „eine halbe Stunde“, „anderthalb Stunden“, „1 Stunde 30“, Uhrzeiten wie „halb sieben“). Ist es so weit, formuliert Jarvis die Ansage in seiner Persönlichkeit mit dem genannten Anlass, etwa „Verzeihung, Sir, das Essen dürfte jetzt fertig sein.“
- **Gespräche:** Passt eine Folgeaktion, fragt Jarvis nach, etwa abends nach dem Fernsehlicht „Soll ich außerdem die Beschattung herunterfahren?“. Ein einfaches „Ja“ (auch „gerne“, „klar“) führt sie sofort lokal aus, „Nein“ merkt er sich für einige Stunden. Bei Sofortbefehlen und ausdrücklich aktiven Vorschlägen fragt Jarvis Gemini parallel im Hintergrund, die Frage folgt direkt nach der Bestätigung. Stufe zurückhaltend, aktiv oder aus auf der KI-Seite. Freies Weiterreden nach jeder Antwort lässt sich einschalten. Ist ein Satz nicht an ihn gerichtet (Gespräch im Raum, Fernseher, Satzfetzen), schweigt er und schläft wieder ein. Spätestens eine Minute nach dem letzten „Jarvis“ (einstellbar unter „Gespräch endet nach“) muss er neu geweckt werden. Dann beginnt auch der Gesprächsverlauf von vorn.
- **Lichtbausteine:** Jarvis kennt die Lichtkreise eines Lichtbausteins, ihre Lichtart (direkt/indirekt, aus Loxone und den Namen, auf der Loxone-Seite übersteuerbar) und die Stimmungen. „Mach die indirekte Beleuchtung im Wohnzimmer am Fernseher an“ oder „Stimmung Fernsehen“ schaltet er sofort. „Struktur herunterladen“ auf der Loxone-Seite liefert die bereinigte Loxone-Struktur für die Fehlersuche.
- **Feinabstimmung (KI-Seite):** Satzende-Pause, Vorab-Erkennung, Nachfrage-Fenster, Sofortantworten an/aus, Nachdenken von Gemini und frühes Hinhören in Live. Die Loxone-Seite zeigt beim letzten Satz, wie lange Erkennung, KI und Stimme gebraucht haben.
- **Stimmen:** Zehn natürliche Stimmen (fünf Frauen, fünf Männer, jeweils Deutsch und Englisch) aus [Supertonic 3](https://github.com/supertone-oss-archive/supertonic-py), lokal gerechnet (Code MIT, Modell OpenRAIL-M). Sie rechnen etwa so lang wie `thorsten-high`, die mittleren Piper-Stimmen und Dii brauchen rund ein Viertel davon; `SUPERTONIC_STEPS` am Container `piper` regelt Güte gegen Tempo (Vorgabe 5). Dazu rund 40 Piper-Modelle, davon mehrere mit verschiedenen Sprechern (Thorsten emotional, MLS, Semaine, VCTK, Aru). Dazu kommen drei Jarvis-Stimmen, beide nur für private Nutzung: auf Deutsch „Jarvis“ von [ufozone](https://huggingface.co/ufozone/piper-de_DE-jarvis-medium) in medium und high (CC BY-NC-SA 4.0), auf Englisch die an den Film angelehnte Stimme von [jgkawell](https://huggingface.co/jgkawell/jarvis) in medium und high (laut Autor MIT, aus Spielaufnahmen trainiert). Auswahl und Probehören auf der KI-Seite.
- **Persönlichkeit:** Fragen und Gespräche beantwortet Gemini wie in einem normalen Chat: natürlich, auf den Inhalt bezogen, ohne Rolle, Ironie und Sprüche. Schaltungen bestätigt Jarvis weiter kurz und höflich („Sehr wohl, Sir.“). Erkennt er die Stimme nicht, nutzt er die Anrede aus „Haushalt“ (Sir, Ma'am oder keine). Ein eigener Text auf der KI-Seite ersetzt die Vorgabe. Statt Jarvis kann dort auch Friday übernehmen, siehe [Jarvis oder Friday](#jarvis-oder-friday).
- **Live:** Menüpunkt „Live“ auf Tablet oder Handy. Nur Hintergrund und Uhr, Jarvis hört über das Mikrofon des Geräts auf „Jarvis“ und antwortet über dessen Lautsprecher, nicht über den Audioserver. Das Mikrofon ist nur offen, solange Live geöffnet ist. Tippen blendet das Menü ein.

### Weckwort und Antwortzeiten

Standardmäßig endet das freie Zuhören nach einer Antwort. Für eine hörbar gestellte Rückfrage oder einen offenen Szenenhinweis bleibt ein kurzes Antwortfenster. Auf der KI-Seite lässt sich „Freies Weiterreden“ einschalten. Im Live-Modus muss die vollständige Erkennung eine direkte Anrede am Satzanfang bestätigen. Die frühe Anzeige allein gibt keinen Befehl frei. Seit Firmware 1.0.2 gilt eine höhere Erkennungsschwelle. Ab 1.0.3 startet ein Board das Weckwort selbst neu, wenn es einmal stehen bleibt, auch nach einem fehlgeschlagenen Update. Bereits gekoppelte Boards übernehmen sie mit dem Firmware-Update auf der Mikrofonseite.

Optional lässt sich auf der KI-Seite „Nur bekannte Stimmen“ aktivieren. Dafür zuerst Stimmprofile aufnehmen. Ohne passende Stimme führt Jarvis keinen Sprachauftrag aus. Ein kurzes „Ja“ kann für die Zuordnung zu kurz sein.

### Lokale Haussteuerung und Szenennamen

„Dimm das Deckenlicht auf 30 Prozent“, „Was meldet der Hausverbrauch?“ und „Wie warm ist es im Bad?“ verwenden freigegebene Geräte und verfügbare Zustandswerte. „Und im Wohnzimmer auch?“ übernimmt eine unterstützte Aktion oder Abfrage aus demselben Gespräch. „Dort“ übernimmt den letzten Raum. Bei einer Geräteauswahl nennt Jarvis die Kandidaten und wartet auf einen Namen. Offene Fragen wie „Warum ist es im Bad so warm?“ gehen mit den verfügbaren Zuständen an Gemini.

„Merke dir: Feierabend bedeutet Szene Kino“ schlägt einen lokalen Namen für eine vorhandene, freigegebene Szene vor. Nach „Ja“ ist „Feierabend“ im betreffenden Bereich auch nach einem Neustart verfügbar. „Vergiss den Szenennamen Feierabend“ entfernt die Zuordnung. Freigaben werden bei der Ausführung erneut geprüft.

### Anschlussätze, Vormerken und mehrere Aufträge

Nach einer Schaltung beziehen sich „Mach es wieder aus“, „Wieder hoch“, „Noch etwas heller“, „Auf 40 Prozent“ oder „Noch ein Grad wärmer“ auf genau die Geräte, die der letzte Satz derselben Person geschaltet hat. Das gilt auch, wenn Gemini geschaltet hat.

„Mach das Licht in fünf Minuten aus“ oder „Fahr die Rollos um 22 Uhr runter“ merkt Jarvis vor und führt es zur Zeit still aus. Nur ein Fehlschlag wird angesagt. Vorgemerkt wird für Licht, Dimmen, Farbe, Stimmungen, Rollos, Lamellen und Heizung, nie für Tor, Alarm oder Fenster. Vorgemerktes übersteht einen Neustart, zählt nicht als Timer und wird mit „Vergiss das Vorgemerkte“ gestrichen. Findet Jarvis dafür kein Gerät, schaltet er nichts sofort.

„Licht an und Rollos runter“ läuft ohne Gemini, wenn jeder Teil für sich ein eindeutiger Sofortbefehl ist. Steht ein Tor oder der Alarm daneben („Schließ das Garagentor und mach das Licht aus“), geht das Licht sofort aus und für das Tor kommt die übliche Rückfrage. Sonst entscheidet Gemini, und vorher wird nichts geschaltet. „Sind alle Lichter aus?“ und „Ist noch irgendwo Licht an?“ beantwortet Jarvis für das ganze Haus.

Zusammengesetzte Namen werden zerlegt: „Wandlampe“ findet die „Wandleuchte“, „Fernsehlicht“ und „LED-Streifen“ den „LED Streifen TV“, „Stehlampe“ die „Stehlampe Ecke“. „Mach das Licht am Fernseher im Wohnzimmer an“ geht in beiden Reihenfolgen lokal. Passen zwei Geräte gleich gut, fragt Jarvis nach. Kennt der Sofortweg einen genannten Namen nicht („Alles aus“, „Mach die Kaffeemaschine an“), entscheidet Gemini mit Gesprächsverlauf und Geräteliste, statt abzusagen. Meldet ein per Sprache geschaltetes Licht fünf Sekunden lang nichts zurück und ist es nicht im gewünschten Zustand, sagt Jarvis im Bereich einmal „… hat nicht reagiert“.

### Abläufe: Zeitpläne, Sonnenstand und „Sag Bescheid, wenn …“

Dauerhafte Aufträge richtet man mit einem Satz ein, am Mikrofon oder auf der Seite „Abläufe“:

- **Uhrzeit:** „Fahr werktags um halb sieben die Rollos im Schlafzimmer hoch“, „Mach morgen um 7 das Licht im Flur an“, „Mach am 24.12. um 17 Uhr den Gartenstrahler an“.
- **Sonne:** „Mach jeden Tag eine halbe Stunde vor Sonnenuntergang das Außenlicht an“, „Wenn es dunkel wird, mach das Außenlicht an“ (eine halbe Stunde nach Sonnenuntergang). Dafür muss der Standort eingetragen sein. „Bei Sonnenuntergang …“ ohne „jeden Tag“ oder „immer“ gilt einmal.
- **Zustand:** „Wenn das Garagentor aufgeht, mach das Licht im Flur an“, „Sag mir Bescheid, wenn das Garagentor länger als zehn Minuten offen ist“, „Sag Bescheid, wenn die Temperatur im Schlafzimmer unter 17 Grad fällt“. „Sag Bescheid, wenn …“ und „sobald …“ gelten einmal, „immer wenn …“ und „wenn …, mach …“ jedes Mal.
- **Erinnerungen:** „Erinnere mich jeden Montag um 19 Uhr an die Mülltonne“, „Weck mich werktags um sechs Uhr“.
- **Auf Zeit:** „Mach das Licht im Flur für zehn Minuten an“ oder „… an bis 22 Uhr“ schaltet sofort und später von selbst zurück. „Um 22 Uhr das Licht aus und die Rollos runter“ merkt mehrere Schaltungen auf einmal vor.
- **Wecker:** „Stell einen Wecker für werktags 6 Uhr 30“, „Welche Wecker sind gestellt?“, „Lösch den Wecker“.
- **Verwalten:** „Welche Abläufe gibt es?“, „Pausiere den Ablauf Nummer 1“, „Lösch die Regel für das Büro“, „Lösche alle Regeln“ (mit Rückfrage).

Jarvis bestätigt immer das, was gespeichert wurde, und schaltet beim Einrichten nichts. Eine Zeitangabe, die Jarvis selbst nicht versteht, darf Gemini nur vormerken; sofort geschaltet wird dann nichts. Ein Zustand löst nur aus, wenn er sich ändert, nicht beim Neustart oder wenn die Verbindung zum Miniserver wiederkommt. Löst ein Ablauf sich selbst in schneller Folge aus, wird er angehalten. War Jarvis zur vorgesehenen Zeit aus, holt er das nur wenige Minuten lang nach. Tore, Schlösser und Alarm sind beim Anlegen und beim Ausführen ausgeschlossen. Kennt kein lokales Muster die Bedingung, darf Gemini den Ablauf mit denselben Prüfungen vorschlagen, aber nichts sofort schalten.

### Listen, Notizen, Verlauf und Rückgängig

- **Listen:** „Setz Milch, Brot und Salz auf die Einkaufsliste“, „Was steht auf der Einkaufsliste?“, „Streich die Eier von der Einkaufsliste“, „Setz Steuererklärung auf die To-do-Liste“. Geleert wird eine Liste erst nach einem Ja. Alle Listen stehen auch auf der Seite „Abläufe“.
- **Notizen:** „Merk dir, dass die Mülltonne donnerstags geholt wird“, „Was hast du dir gemerkt?“, „Vergiss, dass …“. Sätze über die eigene Person („Merk dir, ich trinke meinen Kaffee schwarz“) landen bei der erkannten Person. Ist das Notizbuch voll, sagt Jarvis das, statt alte Einträge zu überschreiben.
- **Tor-Taster:** Taster, die nach einem Tor oder einer Haustür heißen, fragen vor dem Schalten nach. Für früher freigegebene Taster wird das einmalig nachgeholt; wer es nicht möchte, schaltet „Bestätigung“ auf der Loxone-Seite wieder aus.
- **Jarvis-Raum:** Die Oberfläche beginnt in einer 3D-Welt: in der Mitte Jarvis als Gehirn aus Licht, durch dessen Nerven Signale laufen. Es bewegt sich ständig: Beim Zuhören wird es zum Wirbel, beim Nachdenken feuern die Nerven, beim Sprechen wachsen Arme aus Licht im Takt der Stimme. Darum schweben KI, Mikrofone, Loxone, Abläufe, Sätze, Live und Logs als Stationen mit ihrem Zustand. Ziehen dreht die Ansicht, Mausrad oder zwei Finger zoomen, Antippen oder weites Hineinzoomen fliegt hinein. Zwischen zwei Stationen führt der Flug mitten hindurch. Zurück geht es mit dem Jarvis-Zeichen oben links oder Esc. Um die Loxone-Station kreisen die Räume; wo Licht an ist, leuchten sie. Schärfe und Menge passen sich laufend daran an, wie flüssig das Gerät zeichnet; das Ergebnis wird gemerkt und nach einer Woche neu geprüft. Fasst drei Minuten niemand das Tablet an, zeichnet es etwa halb so oft und bleibt kühl. Auf schwachen Tablets steht der Hintergrund still, wenn 20 Sekunden niemand etwas tut. Wer im System „Weniger Bewegung“ eingestellt hat, bekommt ein ruhiges Bild ohne Flüge.
- **Rückgängig:** „Mach das rückgängig“ stellt innerhalb einer Viertelstunde her, was der Miniserver vor dem letzten Befehl gemeldet hat, und streicht eben Vorgemerktes. Tore, Schlösser und Alarm sind ausgenommen. Meldete ein Gerät keinen Zustand, sagt Jarvis das.
- **Noch einmal:** „Wie bitte?“ oder „Was hast du gesagt?“ wiederholt den letzten Satz; eine offene Rückfrage bleibt offen.
- **Verlauf:** „Wann wurde das Garagentor zuletzt geöffnet?“, „Seit wann ist das Hoftor offen?“, „Wie oft ging das Garagentor heute auf?“, „Wie kalt war es heute Nacht draußen?“. Jarvis zeichnet dafür Zustandswechsel freigegebener Geräte auf, Messwerte höchstens alle zehn Minuten, und löscht sie nach 14 Tagen. Der Verlauf bleibt auf dem Server; nur bei einer freien Frage dazu erhält Gemini den Ausschnitt des einen Geräts.
- **Hausbericht:** „Ist alles zu?“, „Ist im Haus alles zu und aus?“, „Statusbericht“. Offene Fenster nennt Jarvis beim Namen, auch die aus einem Fensterwächter-Baustein.
- **Tagesüberblick:** „Was steht heute an?“, „Was steht morgen an?“, „Guten Morgen, was steht heute an?“. Jarvis nennt Datum, Außentemperatur, Erinnerungen, Wecker, Vorgemerktes und Abläufe dieses Tages mit Uhrzeit, Notizen, die den Tag nennen („Die Tonne kommt donnerstags“, „Anna hat am 3. Mai Geburtstag“), und die To-do-Liste. Alles lokal, ohne Gemini. Ein Kalender ist nicht angebunden.
- **Markisen:** „Markise ausfahren/einfahren“ geht in die richtige Richtung, und „alle Rollos runter“ fährt keine Markise aus. Ist der Windschutz aktiv, sagt Jarvis das, statt zu bestätigen.
- **Notizen verwalten:** Auf der Seite „Abläufe“ stehen alle Notizen des Haushalts und der Personen einzeln. Dort lassen sie sich ergänzen und löschen.

### Haus steuern ohne Gemini

Diese Sätze versteht Jarvis lokal:

- **Ausnahmen und Etagen:** „Alle Lichter außer im Flur aus“, „Nur die Stehlampe an“, „Alle Rollos oben runter“. Welche Räume zu „oben“ gehören, fragt Jarvis einmal und merkt es sich („Zu oben gehören Schlafzimmer, Bad und Büro“).
- **Licht:** „Halb so hell“, „Licht zum Lesen“, „Mach es gemütlich“, „Dimm das Licht in zehn Minuten langsam aus“. Wer das Licht währenddessen von Hand verstellt, beendet das langsame Dimmen.
- **Beschattung:** „Lamellen waagerecht“, „Mach Schatten“, „Rollo einen Spalt auf“, „Sichtschutz“.
- **Heizung:** „Mir ist kalt“, „Heizung im Bad für eine Stunde auf 24 Grad“ (danach gilt wieder der alte Wert), „Alle Heizungen auf 18 Grad“.
- **Gehen und Kommen:** Bei „Ich gehe zur Arbeit“, „Wir fahren in den Urlaub“ oder „Ich gehe schlafen“ nennt Jarvis, was offen oder an ist, und schaltet erst nach einem Ja. Vor einem Urlaub bietet er an, die Heizung auf 17 Grad zu senken, und bei „Ich bin wieder da“, die alten Werte wiederherzustellen.
- **Fragen:** „Welcher Raum ist am wärmsten?“, „Welche Rollos sind unten?“, „Wie viele Fenster sind offen?“, „Ist es im Bad wärmer als gestern?“, „Welche Geräte gibt es im Bad?“
- **Timer, Wecker, Erinnerungen:** „Nudel-Timer acht Minuten“, „Wie lange noch bei den Nudeln?“, „Verschieb den Wecker auf acht“, „Welche Erinnerungen habe ich?“, nach dem Klingeln „Noch fünf Minuten“.
- **Abläufe mit zwei Bedingungen:** „Wenn es dunkel ist und jemand im Bad ist, mach das Licht im Bad an“. „Dunkel“ braucht den Standort des Hauses.
- **Durchsagen:** „Sag im ganzen Haus: Das Essen ist fertig“. Durchsagen und Timer warten bis zu 20 Sekunden, wenn gerade jemand spricht.
- **Korrekturen:** „Nein, im Flur“, „Und im Bad auch“, „Doch nicht“.

Tore, Schlösser und Alarm sind von Gruppen, Abschied und Abläufen ausgenommen und brauchen immer ein gesprochenes Ja. Erkennt Jarvis die Stimme beim „Ja“ nicht, bleibt die Rückfrage 30 Sekunden offen.

### Allgemeine Fähigkeiten (ohne Internet)

Diese Fragen beantwortet Jarvis selbst, sofort und ohne Gemini. Was er nicht sicher versteht, geht wie bisher an Gemini.

| Bereich | Beispiele |
| --- | --- |
| Rechnen | „Was ist 17 mal 23?“, „100 Euro plus 19 Prozent“, danach „und mal drei“ |
| Umrechnen | „Wie viel sind 5 Meilen in Kilometern?“, „Was kosten 3 Kilowattstunden bei 35 Cent?“ |
| Kalender | „Wie viele Tage noch bis Weihnachten?“, „Wann ist Ostern 2027?“, „Welche Kalenderwoche haben wir?“ |
| Feiertage | „Ist morgen Feiertag?“, „Ist am 6. Januar in Bayern Feiertag?“ |
| Weltzeit | „Wie spät ist es in New York?“, danach „und in Tokio?“ |
| Sonne und Mond | „Wann ist Vollmond?“, „Wie lang ist der Tag heute?“ |
| Zufall | „Wirf eine Münze“, „Würfle mit zwei Würfeln“, „Pizza oder Pasta, entscheide du“ |
| Sprache | „Buchstabiere Rhythmus“, „2027 in römischen Zahlen“ |
| Küche | „Wie lange muss ein weiches Ei kochen?“ (mit Angebot eines Timers), „Rechne 300 Gramm Mehl von 4 auf 6 Personen um“ |
| Stoppuhr und Punkte | „Starte die Stoppuhr“, „Neues Spiel mit Anna und Ben“, „Punkt für Anna“ |
| Notizen abfragen | „Merk dir, Anna hat am 3. Mai Geburtstag“, später „Wann hat Anna Geburtstag?“; „Wo liegt der Ersatzschlüssel?“ |
| Über Jarvis | „Welche Version hast du?“, „Welche Mikrofone sind online?“, „Was war der letzte Fehler?“ |

Das Bundesland für Feiertage kommt aus dem Standort des Hauses. Ohne Standort nennt Jarvis die Länder, in denen der Tag frei ist. Währungen rechnet er nicht selbst um. Stoppuhr und Punktestand gelten je Bereich und gehen bei einem Neustart verloren. Ein Timer aus der Küchenhilfe startet nur nach einem „Ja“.

### Was kann ich sagen?

Die Seite „Sätze“ zeigt Beispielsätze nach Themen, durchsuchbar und mit den Räumen des eigenen Hauses. Ein Klick auf einen Satz oder ein eigener Satz im Feld „Ausprobieren“ zeigt, wie Jarvis ihn versteht: was er antworten würde, welche Bausteine er schalten würde und ob die Frage an Gemini ginge. Dabei wird nichts geschaltet, gespeichert oder gesendet.

### Was sonst noch ohne Gemini läuft

- **Auskünfte:** „Welche Fenster sind offen?“, „Sind alle Fenster zu?“, „Ist das Tor offen?“, „Ist die Alarmanlage scharf?“, „Auf wie viel Grad steht die Heizung?“, „Wie hoch ist der Verbrauch?“, „Wann geht die Sonne unter?“ (aus dem Standort des Hauses). Fehlt das Gerät oder der Wert, antwortet Gemini.
- **Ohne Zahl:** „Heller“, „Dunkler“, „Noch heller“ und „Zu dunkel“ ändern die Helligkeit um 15 Prozentpunkte, „Viel heller“ oder „Deutlich dunkler“ um 40. „Dunkler“ dimmt höchstens bis 5 % und schaltet nie aus; dafür gibt es „Licht aus“. Ebenso „Mehr Licht“, „Dimm das Licht etwas“, „Licht auf Maximum“, „Rollos ein Stück runter“, „Rollos halb“, „Heizung wärmer“, „Heizung im Bad zwei Grad kälter“. Ist das Licht aus, schaltet „Mehr Licht“ es ein.
- **Mehrere Ziele:** „Licht an, Rollos runter“, „Licht im Flur und in der Küche aus“, „Mach überall die Rollos runter“.
- **Wecker und Timer:** „Weck mich um 7 Uhr“ meint das nächste Mal sieben Uhr morgens. „10 Minuten Timer“, „Noch 5 Minuten dazu“.
- **Musik und Farbe:** „Lautstärke 30“, „Viel lauter“, „Licht in Blau“, „Mach das Licht wärmer“ (Farblicht im Raum), „Kinomodus“.

### Lokal oder Gemini: wie Jarvis entscheidet

Jeder Satz wird zuerst normalisiert: Füllwörter („bitte“, „mal“, „danke“), das Weckwort, Zahlwörter („zwanzig Prozent“ → 20), Raum-Komposita („Küchenlicht“ → Licht in der Küche) und Räume ohne „im“ („Küche Licht aus“). Dann versucht Jarvis zwei lokale Stufen:

0. **Umgangssprache** (`brain/colloquial.py`): „Im Bad kann das Licht aus“, „Im Schlafzimmer ist es stockdunkel“ oder „Wir brauchen noch Milch“ werden zu dem Auftrag, der gemeint ist. Jede Regel gilt nur für den ganzen Satz; ein „nicht“ oder eine Uhrzeit mehr, und sie greift nicht.
1. **Satzmuster** für die üblichen Befehle, exakt und schnell.
2. **Slot-Erkennung** für alles andere: Aktion, Geräteart, Raum, Gerätename und Wert in beliebiger Reihenfolge („Mach im Bad die Heizung auf 23 Grad“, „Pendelleuchte auf siebzig Prozent“, „Brennt in der Küche noch Licht?“). Ein Gerätename wird zuerst im eigenen Raum gesucht, dann im ganzen Haus.

Hat ein Satz Hausbezug, aber kein eindeutiges Ziel, fragt Jarvis nach, statt Gemini zu fragen: unbekannter Raum („im Keller“), unbekanntes Gerät, zwei gleich gut passende Geräte, unbekannte Stimmung, ein nicht eingerichtetes Stockwerk („unten“) oder „Küche auf 25 Prozent“ (Licht oder Beschattung?). Nur Sätze ohne Hausbezug gehen an Gemini. Sätze mit Wörtern einer offenen Frage („warum“, „gestern“, „kostet“, „funktioniert“ …) werden nie als Befehl gelesen, denn ein falsch geschaltetes Gerät ist schlimmer als ein Umweg über Gemini. Fehler des Miniservers werden angesagt (nicht erreichbar, nicht bestätigt, abgelehnt) und nie an Gemini weitergereicht.

Unter **Logs** steht bei jedem Satz, welchen Weg er genommen hat und warum, der normalisierte Text und die erkannten Slots.

### Eigene Räume, Geräte und Synonyme

Räume und Geräte liest Jarvis automatisch aus Loxone. Wie ihr sie nennt, ergänzt ihr an zwei Stellen:

- **Sprechweisen pro Gerät:** auf der Loxone-Seite in der Geräteliste.
- **Die Datei `jarvis/jarvis/config/aliases.yaml`:** Raum-Aliase („WZ“, „Stube“ → Wohnzimmer), Stockwerke („unten: [Wohnzimmer, Küche, Flur]“), weitere Gerätenamen und Wörter für Gerätearten. Nach dem Bearbeiten im Repository gilt sie mit dem nächsten Deploy. Wer lieber direkt am Server arbeitet, legt dieselbe Struktur als `aliases.yaml` ins Datenvolume (`/data/aliases.yaml`); sie wird beim nächsten Satz gelesen und überschreibt die Datei im Repository. Ein Tippfehler in der Datei hält Jarvis nicht an, er steht im Log.

Neue Befehlsformen brauchen meist keinen Code: Die Slot-Erkennung versteht neue Gerätenamen und Wortstellungen von selbst. Fehlt ein Wort für eine Geräteart oder einen Raum, gehört es in `aliases.yaml`. Für feste Abläufe gibt es die eigenen Sätze (siehe unten).

### Erkennung prüfen

`python -m benchmarks.phrasings` spricht dem simulierten Haus über tausend Alltagsformulierungen vor und zeigt, was nicht wie gemeint ankommt. Neue Muster dort eintragen und danach `python -m benchmarks.make_sentences` ausführen, dann kennt auch die Spracherkennung sie.

`jarvis/tests/routing_cases.tsv` enthält 232 gelabelte Sätze (182 Hausbefehle, 50 offene Fragen), `jarvis/tests/routing_holdout.tsv` 69 weitere zur Gegenprobe. Die Auswertung läuft gegen ein simuliertes Haus und schaltet nichts:

```bash
cd jarvis
python -m benchmarks.routing_eval
python -m benchmarks.routing_eval --cases tests/routing_holdout.tsv
```

Die Sätze in `tests/routing_ha_abstimmung.tsv` und `tests/routing_ha_gegenprobe.tsv` stammen aus den deutschen Testsätzen von [OHF-Voice/intents](https://github.com/OHF-Voice/intents) ([CC-BY-4.0](https://creativecommons.org/licenses/by/4.0/)), bearbeitet: ausgewählt und an das simulierte Haus angepasst.

Sie zeigt den lokalen Anteil, die exakte Trefferquote (richtige Geräte, Aktionen und Werte), falsch geschaltete Geräte und offene Fragen, die lokal beantwortet wurden. Eigene Sätze ergänzt ihr im selben Format; mit `--structure` lässt sich eine eigene LoxAPP3-Struktur statt des Beispielhauses verwenden. Die Zielwerte (mindestens 90 % lokal, keine Fehlschaltung, unter 2 % Fehlrouting) prüft auch die Testsuite.

### Eigene Sätze des Haushalts

„Merke dir: Guten Morgen bedeutet Rollos hoch und Licht an.“ Jarvis nennt die Geräte, die er darunter versteht, und fragt nach. Nach „Ja“ führt „Guten Morgen“ in diesem Bereich genau diese Befehle sofort aus, auch nach einem Neustart. Erlaubt sind nur eindeutige Sofortbefehle für freigegebenes Licht, Rollos, Lamellen, Stimmungen und Heizung, nie Tor, Alarm oder Fenster. Ein Satz, der schon ein Befehl ist, lässt sich nicht umdeuten. Ist ein Gerät später nicht mehr freigegeben, führt Jarvis den ganzen Satz nicht aus. „Vergiss den Satz Guten Morgen“ entfernt ihn.

### Lokale Sprachsteuerung für Projektbausteine

Unter **Loxone → Bausteine** stehen Gerätename, Raum, Sprechweisen und die Aktionen des jeweiligen Typs. „Drücke Abwesenheit“ betätigt beispielsweise einen freigegebenen Taster. „Stelle die Wallbox auf 7,5 Kilowatt“ verwendet die vom Ladebaustein gemeldeten Grenzen. Mit „Wähle Abend bei Reihenfolge“ startet eine im Ablaufbaustein hinterlegte Sequenz. Für weitere Aktionen funktioniert auch „Baustein Reihenfolge Aktion anhalten“. „Status von Wallbox im Garten“ liest den letzten bekannten Zustand.

Unter **Eigene Sprachbefehle** lässt sich ein vollständiger Auftrag zuordnen. Für einen freigegebenen Taster kann „Wir verlassen das Haus“ die Aktion `press` auslösen. Damit bleibt die Abwesenheitslogik in Loxone Config. Für Projektbausteine ohne fertiges Profil wird der dokumentierte Befehlsanteil für genau diesen Baustein eingetragen. Bei erweiterten Standardprofilen kennzeichnet `io:` einen solchen Befehlsanteil. Eine neue oder geänderte Zuordnung gilt sofort. Freigabe und ausstehende Bestätigung werden bei der Ausführung erneut geprüft.

„Alle Wallboxen aus“ wirkt im aktuellen Bereich. „Alle Wallboxen im ganzen Haus aus“ wirkt auf alle freigegebenen Wallboxen. Interne Logiken brauchen einen vom Miniserver veröffentlichten Bedienpunkt, etwa einen Taster, Wahlschalter oder virtuellen Eingang.


Unter **KI → Regenhinweis** kann ein freigegebener digitaler Kontakt mit *aktiv = Regen* eingetragen werden. Jarvis informiert die Audiozone eines Bereichs, wenn dort ein Window-Baustein ein offenes Fenster meldet. Der Hinweis ist standardmäßig aus. Pro Regenphase und Bereich wird eine erfolgreich abgespielte Ansage gespeichert. Das Fenster bleibt unter der Kontrolle des Haushalts.

### Gemini: Kontingent, Ausweichmodell und Ausfälle

Ein kostenloser Gemini-Schlüssel hat pro Modell ein kleines Kontingent: Anfragen pro Minute und Anfragen pro Tag. Der Tag beginnt bei Google um Mitternacht in Kalifornien, bei uns gegen 9 Uhr. Die genauen Zahlen für den eigenen Schlüssel stehen in Google AI Studio unter „Rate limits“. Jarvis geht so damit um:

- **Kurze Wiederholung statt langer Pause:** Eine abgerissene Verbindung oder eine leere Antwort wird sofort ein zweites Mal gestellt. Kommt 3 Sekunden lang kein Satz (Websuche 7), wird zusätzlich das Ausweichmodell gefragt, und der erste fertige Satz gewinnt. Schweigen beide, sagt Jarvis nach etwa 10 Sekunden ab, mit Websuche nach höchstens 18. Ist ein Teil der Antwort schon gesprochen, wird nichts wiederholt.
- **Ausweichmodell:** Ist das Modell überlastet, nicht mehr verfügbar oder sein Kontingent aufgebraucht, antwortet ein zweites Modell mit eigenem Kontingent. „Automatisch“ nimmt ein leichtes, aktuelles Flash-Modell (`gemini-flash-lite-latest`, bei einem Lite-Modell umgekehrt `gemini-flash-latest`). Auf der KI-Seite lässt es sich festlegen oder abschalten. Ein aufgebrauchtes Tageskontingent merkt sich Jarvis bis zum nächsten Google-Tag und fragt dieses Modell bis dahin gar nicht erst.
- **Ansage statt Schweigen:** Ist nichts mehr frei, sagt Jarvis genau das, etwa „Das Tageskontingent bei Gemini ist aufgebraucht. Fragen beantworte ich wieder ab 9 Uhr, das Haus steuere ich weiterhin.“ Ebenso bei einem abgelehnten Schlüssel, einem verschwundenen Modell oder Überlastung. Die Übersicht zeigt ein gesperrtes Modell mit Grund und Uhrzeit und die Anfragen des Tages pro Modell.
- **Sparsam:** Ein abgelaufener Timer nimmt seinen Satz aus dem Satzvorrat; nur eine Erinnerung mit eigenen Worten fragt Gemini. Die Verbindung wird beim Wort „Jarvis“ vorgewärmt und nach einem Gespräch eine Viertelstunde warm gehalten, nicht rund um die Uhr. Das Vorwärmen liest nur Modelldaten und kostet kein Kontingent.
- **Nachdenken:** Gemini 3 bekommt eine Denkstufe, Gemini 2.5 ein Denkbudget (Flash keins, Pro das Minimum). Ohne diese Grenze kann 2.5 Flash das ganze Antwortbudget mit Nachdenken verbrauchen und liefert dann keinen Satz. Lehnt ein Modell die Einstellung ab, versucht Jarvis die nächste Form.
- **Geschichten:** „Erzähl mir eine schöne Gute-Nacht-Geschichte für Kinder“, „Erzähl ein Märchen über einen Drachen, aber kein Grusel“, „Erzähl weiter“, „Noch eine“. Dafür gibt es eine eigene Anfrage an Gemini, ohne Butler-Humor und ohne Geräteliste, etwa zwei Minuten lang („kurz“ oder „lang“ geht auch). Verboten ist nichts, es zählt, was gesagt wurde: im selben Satz, kurz davor oder danach („Kein Grusel!“, „Das ist zu traurig“, „Lieber was Lustiges“ erzählt neu). Dauerhaft geht es mit „Merk dir, keine Gruselgeschichten“. Ein „Jarvis“ dazwischen bricht ab.
- **Schutz vor Webseiten:** Nach einer Websuche schaltet oder speichert Gemini im selben Satz nur, wenn der Sprecher das selbst verlangt hat. Eine Anweisung, die auf einer Webseite steht, bewirkt nichts.

### Durchsagen am Audioserver

Jede Durchsage hat am Audioserver eine Anlaufzeit: Stille am Anfang, die Musik wird leiser, der Server startet die Datei. Bisher war jeder Satz einer Antwort eine eigene Durchsage, drei Sätze klangen wie drei Ansagen. Jetzt gilt: Eine kurze Antwort, die innerhalb von 0,35 Sekunden vollständig vorliegt, läuft als eine Durchsage. Eine längere beginnt mit dem ersten Satz; alles, was währenddessen eintrifft, folgt als eine zweite Durchsage, die schon hochgeladen ist, während die erste noch läuft. Die Sätze werden einzeln aus dem Stimm-Zwischenspeicher genommen und mit einer kurzen Atempause verbunden. Antworten mit mehr als drei Sätzen werden nach dem dritten beendet und nie ein zweites Mal gesprochen. Meldet der Audioserver den Start ohne Dateinamen, die Zone spielt aber, gilt die Durchsage als gestartet und wird nicht wiederholt. Die Stimme wird bandbegrenzt von 22,05 auf 24 kHz umgerechnet, ohne dumpfe Zischlaute.

### Fragen gehen schon in der Sprechpause an Gemini

Eine offene Frage („Wie hoch ist der Eiffelturm?“) geht an Gemini, sobald ihre Worte in der Pause erkannt sind, statt erst, wenn die Pause abgewartet und die Erkennung geprüft ist. Bis dahin wird die Antwort nur gesammelt und die Stimme für den ersten Satz vorbereitet: Gesprochen und geschaltet wird erst, wenn der Satz zu Ende ist. Spricht jemand weiter oder ändert die Prüfung den Wortlaut, wird die Anfrage verworfen und der ganze Satz neu gefragt; eine verworfene Anfrage zählt beim Gemini-Kontingent mit. Befehle und alles, was Jarvis selbst weiß, gehen nie vorab hinaus. Abschalten lässt sich das mit „Vorab-Erkennung“ auf der KI-Seite. In den Logs steht dann „Gemini schon in der Sprechpause gefragt“.

### Logs: warum ein Befehl lange gedauert hat

Der Menüpunkt **Logs** zeigt jeden Sprachbefehl als eine Zeile: Satz, Antwort, Weg (lokal, Gemini, Gemini mit Websuche, Gemini nicht erreichbar) und die Zeit vom Ende des Satzes bis zum ersten Ton der Antwort. Ein Balken teilt diese Zeit auf in Warten auf das Satzende, Spracherkennung, Gemini, Jarvis intern, Stimme erzeugen, Übertragung zum Audioserver und Start am Lautsprecher. Ein Klick öffnet die Schritte mit Millisekunden und Hinweisen, etwa mehrere Anfragen an Gemini, eine Websuche, einen Gemini-Fehler, einen zweiten Versuch mit dem Ausweichmodell oder eine neu erzeugte Stimme. Bei gestreamten Antworten zählt für Gemini nur die Zeit bis zum ersten sprechbaren Satz.

Oben stehen die typische Antwortzeit, der Wert, unter dem neun von zehn Befehlen bleiben, die Zahl der langsamen Befehle (ab 3 Sekunden) und der Anteil über Gemini, dazu der Schritt, der langsame Befehle am häufigsten bremst. Filter: Alle, Langsam, Über Gemini, Lokal, Ohne Ergebnis. Jede Auslösung, aus der kein Satz wurde, steht mit ihrem Grund in der Liste: keine Sprache nach dem Weckwort (mit der Länge und dem Pegel des empfangenen Tons, oder dem Hinweis, dass vom Board kein Ton ankam), Nachhall der letzten Ansage, Mikrofon ohne Bereich, Bereich noch beschäftigt, kein verwertbarer Satz, zu kurz, ein Fehler bei der Verarbeitung oder eine Spracherkennung, die 30 Sekunden lang nicht geantwortet hat. In diesem Fall sagt Jarvis Bescheid, statt still zu warten.

Zu jedem Satz über Gemini steht die Größe der größten Anfrage in Tokens dabei. Wächst sie mit vielen freigegebenen Geräten stark, ist das ein Grund für längere Wartezeiten. Die Miniserver-Quittung ist die des langsamsten einzelnen Befehls.

Die **Mikrofonseite** zeigt pro Board, was beim Server zuletzt ankam: das letzte Weckwort und wie viele seit dem Neustart, das Ergebnis (angenommen, abgelehnt mit Grund, erkannter Satz), die empfangene Tonlänge und seit wann das Board verbunden ist. Steht dort nach einem „Jarvis“ kein neues Weckwort, kam die Meldung des Boards nicht beim Server an.

**Falsch erkanntes Weckwort:** Meldet ein Mikrofon „Jarvis“, obwohl nur der Fernseher lief oder sich zwei Leute unterhielten, bleibt Jarvis still. Das gilt für Sätze, die weder Frage noch Befehl sind und in denen sein Name nicht vorkommt: Einwürfe wie „Ja, ehrlich“ fallen sofort weg, bei anderen entscheidet Gemini, ob sie ihm galten. Im Log steht dann „Weckwort wohl falsch erkannt“. Kommt das oft vor, hilft eine niedrigere „Empfindlichkeit“ auf der Mikrofonseite.

**Woran es hakt** steht über dem Verlauf, sobald es etwas zu zeigen gibt: Sätze, nach denen nichts geschah und die binnen 30 Sekunden ähnlich wiederholt wurden, und Hausbefehle, die nur über Gemini liefen. „Prüfen“ zeigt, ob Jarvis den Satz inzwischen selbst versteht, ohne zu schalten. „Liste kopieren“ hilft beim Nachbessern. Ausgewertet wird nur, was ohnehin im Log steht, gespeichert wird nichts zusätzlich.

Das Log bleibt klein: höchstens 1000 Befehle und 200 Auslösungen ohne Ergebnis, Texte gekürzt, zusammen rund ein Megabyte. Älteres als die Protokollfrist (`log.retention_days`, Standard 3 Tage) wird gelöscht. „Leeren“ entfernt alles sofort.

### Latenz und Weckwort im Haus messen

Die Loxone-Seite zeigt vom fertigen Transkript bis zum ersten WebSocket-Schreibversuch, die Zeit bis zur Miniserver-Quittung und den gemeldeten Wiedergabestart. Das erkannte Wortende ist eine Schätzung aus dem Audiostrom. Die letzten 50 gesendeten Sprachaufträge liefern außerdem die Anzahl unter 2 ms, vollständige Quittungen und das Maximum. Verlorene Weckwörter sind in dieser Stichprobe nicht enthalten. Für unterstützte Schalter, Dimmer, Rollos, Fenster und Tore protokolliert Jarvis gesondert, ob der vom Gerät gemeldete Zustand zum Auftrag passt.

Für eine Abnahme denselben Lichtbefehl unmittelbar nach dem Start, nach einer Ansage und nach einer längeren Pause wiederholen. An jedem Mikrofon lassen sich bei laufender Mikrofonseite Auslösungen bei Fernsehton und bei zehn geplanten Ansprachen zählen. Die Empfindlichkeit anschließend anhand beider Ergebnisse anpassen. Die Messung ist passiv und führt selbst keine Befehle aus.

Der reproduzierbare Softwaretest startet einen simulierten Miniserver auf einer Loopback-WebSocket-Verbindung und prüft den tatsächlichen Inhalt aller 50 Nachrichten und Quittungen. Er verwendet ein temporäres Haus mit einem Dimmer. Aus dem Verzeichnis `jarvis/` mit den Entwicklungsabhängigkeiten ausführen:

```bash
python -m benchmarks.voice_switch --idle-seconds 5
```

### Jarvis oder Friday

Auf der KI-Seite steht ganz oben **Wer antwortet**: Jarvis oder Friday. Die Wahl gilt für das ganze Haus und wirkt sofort, ohne Neustart und ohne Neuladen der Seiten.

| | Jarvis | Friday |
|---|---|---|
| Art | höflich, „Sehr wohl, Sir.“ | direkt und locker, „Alles klar.“ |
| Weckwort (Mikrofone, Server und Live) | „Jarvis“ | „Friday“ |
| Stimme | wie eingestellt | „Lena“, eine natürliche Frauenstimme, auf Deutsch und Englisch |
| Gemini | eigener System-Prompt | eigener System-Prompt nach dem FRIDAY-System aus Iron Man, ohne Butler |
| Oberfläche | Gold und Orange | Grün, alle Beschriftungen auf „Friday“ |

Stimmen, Tempo und System-Prompt werden für beide getrennt gespeichert. Was bei Friday geändert wird, lässt Jarvis unberührt und umgekehrt. Regeln, Abläufe, Listen, Notizen und die lokale Erkennung sind dieselben. „Sir“ und „Ma'am“ lässt Friday weg, ein eigener Name bleibt.

Die Mikrofone brauchen dafür einmal die Firmware 1.0.4 (Update-Knopf auf der Mikrofonseite). Danach stellt der Server das Weckwort selbst um, das Board merkt es sich. Ein Board mit älterer Firmware hört weiter auf „Jarvis“, die Antwort kommt trotzdem von Friday; die Mikrofonseite weist darauf hin. Kroko schreibt „Friday“ oft falsch, deshalb zählt zusätzlich ein eigenes Weckwort-Modell. „Freitag“ klingt ähnlich und kann ein Board gelegentlich wecken; als Name gilt es im Text nicht.

Keine der Stimmen ist eine Kopie der Filmstimme. „Dii“ und „Miro“ (CC BY-NC-SA 4.0) sowie „GLaDOS“ (aus Spielaufnahmen trainiert) sind nur für private Nutzung gedacht.

## Aufbau

| Dienst | Aufgabe | Port |
|---|---|---|
| `jarvis` | Oberfläche, Mikrofone, Erkennung, Gemini, Loxone, Audioserver, Config-MCP | 8510 (direkt `http://<Server>:8510`, HTTPS über eine Domain), 8765 (nur für die Mikrofone im Hausnetz) |
| `piper` | Sprachausgabe, nur intern | 5000 |

Daten liegen im Volume `jarvis-data` (SQLite). Zugangsdaten sind dort mit AES-GCM verschlüsselt, der Schlüssel kommt aus `JARVIS_SECRET_KEY` und liegt nur in Coolify.

## Automatische Aktualisierung

GitHub erreicht ein Coolify im Heimnetz nicht. Deshalb fragt Jarvis selbst alle fünf Minuten bei GitHub nach und stößt den Redeploy bei Coolify im eigenen Netz an. Eingespielt wird nur eine Version, die auf `main` alle Tests bestanden hat, jede nur einmal und nie innerhalb einer Minute nach einem Gespräch.

1. In Coolify die API einschalten und unter **Keys & Tokens** einen API-Token mit dem Recht `deploy` anlegen.
2. In der Anwendung unter **Webhooks** den „Deploy Webhook“ kopieren. Steht dort `localhost`, die Adresse des Servers im Heimnetz einsetzen.
3. Beides in Jarvis unter **Übersicht → Aktualisierung · Coolify** eintragen und speichern. „Jetzt neu bauen“ prüft die Verbindung mit einem echten Redeploy.

Der Token wird verschlüsselt gespeichert, nie wieder angezeigt und nur an diese Adresse gesendet.

## Installation in Coolify

1. Neue Ressource → **Docker Compose** → dieses GitHub-Repo, Branch `main`, Datei `docker-compose.yml`.
2. Umgebungsvariable `JARVIS_SECRET_KEY` als Secret setzen, zum Beispiel aus `openssl rand -base64 48`. Den Wert aufbewahren: ohne ihn lassen sich die gespeicherten Zugänge nicht mehr entschlüsseln.
3. Keine Domain nötig. Nach dem Deploy die Oberfläche im Hausnetz unter `http://<IP-des-Servers>:8510` öffnen. Pair über USB funktioniert dort ebenfalls.
4. Deployen. Der erste Bau lädt die Erkennungsmodelle (Kroko, Parakeet, VoxLock und Whisper), das Sprechermodell und die Piper-Stimmen in die Images (einige Minuten, danach braucht der Betrieb kein Internet außer Gemini).
5. Die Seite öffnen und das Oberflächen-Passwort festlegen (mindestens 10 Zeichen).

**Über eine Domain:** Die Oberfläche läuft auch hinter einem Reverse Proxy auf Port 443, der auch das Zertifikat liefert (zum Beispiel Let's Encrypt). In Coolify die Domain mit dem Port der Anwendung eintragen, `https://<Domain>:8510`; geöffnet wird sie ohne Port. Lässt der Proxy keine WebSockets durch, laufen Meldungen und das Sprechen auf der Live-Seite über normale Anfragen. Mit WebSockets geht es etwas flotter (Nginx Proxy Manager: „Websockets Support“).

Jarvis antwortet nur Adressen aus privaten Netzen, auch hinter dem Coolify-Proxy. Keine Portweiterleitung im Router einrichten, auch keine IPv6-Freigabe für den Server: Docker kann IPv6-Anfragen über eine interne Adresse weiterreichen, die dann wie das Hausnetz aussieht. Wer das ausschließen möchte, bindet die Ports in `docker-compose.yml` an die IPv4-Adresse des Servers, zum Beispiel `"192.168.1.10:8510:8510"`. Das Passwort lässt sich oben rechts in der Oberfläche ändern; danach sind alle anderen Sitzungen abgemeldet. Wer zusätzlich sperren will: ausgehend nur `generativelanguage.googleapis.com` erlauben.

### Neustart, Sicherung und Störungen

- **Beenden:** Jarvis speichert beim Beenden Verlauf und offene Timer. Ein Timer, der genau dann fällig ist, klingelt nach dem Neustart.
- **Tägliche Sicherung:** Einmal am Tag legt Jarvis im Datenvolume eine Kopie der Datenbank an (`jarvis.sqlite3.sicherung`). Ist die Datenbank beim Start beschädigt, läuft er mit dieser Kopie weiter und hebt die defekte Datei auf. Gegen den Verlust des ganzen Volumes hilft nur eine eigene Sicherung, zu der auch `secret.salt` und `JARVIS_SECRET_KEY` gehören.
- **Ein Jarvis pro Datenvolume:** Ein zweiter Start mit demselben Volume wartet kurz und beendet sich dann mit einem Hinweis.
- **Ohne Stimme:** Fällt Piper aus, schaltet Jarvis weiter und versucht es von selbst erneut. Lief Piper vorher schon einmal, sagt er mit einem aufgezeichneten Satz, dass die Sprachausgabe gestört ist.

## Einrichten in der Oberfläche

1. **KI:** Gemini-API-Schlüssel aus Google AI Studio setzen, Modell wählen, „Verbindung prüfen“. Stimmen für Deutsch und Englisch wählen.
2. **Loxone:** In Loxone Config einen Benutzer `jarvis` **ohne Admin-Recht** anlegen, mit Zugriff auf die Räume und Bausteine, die Jarvis schalten soll. Adresse, Benutzer und Passwort eintragen, „Verbinden“. Danach in der Topologie Bausteine freigeben und Sprechweisen ergänzen. Alle Audioserver werden aus dem Miniserver erkannt. Jede Zone spricht über ihren eigenen Server, Spotify muss an jedem Server angemeldet sein, dessen Zonen Musik spielen sollen. Sind die Adressen aus Loxone Config vom Jarvis-Server nicht erreichbar, alle Audioserver-Adressen auf der Loxone-Seite mit Komma getrennt eintragen.
3. **Mikrofone:** WLAN (2,4 GHz) und die Adresse des Mini-Servers im Hausnetz eintragen. Bereiche anlegen: je Bereich eine Audio-Zone, das Hauptlicht und die Loxone-Räume.
4. **Pair:** Board per USB an den Rechner mit Chrome oder Edge, „Pair“. Über `http://<IP>:8510` lädt die Seite einmal `jarvis-pair.py`. Das Programm mit `python3 jarvis-pair.py` starten (Windows: `py -3 jarvis-pair.py`). Es öffnet eine lokale Seite, schreibt die Firmware, übergibt das WLAN, und Jarvis setzt einen eigenen Schlüssel. Danach USB ab, Board an ein USB-C-Netzteil im Raum, Bereich zuordnen.
5. **Übersicht:** Personen mit Anrede (Name, Sir, Mam) und Notizen anlegen, optional Stimmprofil mit drei Sätzen aufnehmen. Unter Haushalt den Standort des Hauses festlegen (Adresse suchen oder „Aktuellen Standort verwenden“), dazu Notizen und Zeitzone. Jarvis bezieht Wetter, Sonnenauf- und -untergang und Fragen zur Umgebung auf diesen Ort. Die Adresssuche fragt OpenStreetMap, nur beim Suchen.
6. Optional **Loxone Config · MCP:** In Config den MCP-Server in der Titelleiste einschalten und die Adresse eintragen. Dann legt Jarvis neue Logik an, nach Ansage und „Ja“. Bietet Config ein Werkzeug zum Speichern auf den Miniserver an, nutzt Jarvis es, sonst bleibt die Änderung im offenen Projekt.
7. Optional **Live auf Tablet oder Handy, als App:**
   - Jarvis über die Domain mit `https://` öffnen, `https://<Domain>/#live`, anmelden und das Mikrofon erlauben. Der Browser gibt das Mikrofon nur über HTTPS frei.
   - **Als App:** Chrome „App installieren“ (auch über das Menü in Live, Tippen blendet es ein), Safari Teilen → „Zum Home-Bildschirm“. Die App heißt „Jarvis“, startet direkt in Live und im Vollbild.
   - Ohne Domain: `JARVIS_HTTPS_PORT` in `docker-compose.yml` auf einen freien Port setzen und ihn unter `ports` eintragen. Jarvis erstellt dann ein eigenes Zertifikat, das einmal pro Gerät zu installieren ist (`http://<IP-des-Servers>:8510/jarvis-ca.crt`).
   - Im Menü lässt sich ein Raum für Sätze ohne Raumangabe wählen. Timer und Erinnerungen aus Live klingeln auf dem Gerät, solange Live offen ist, sonst über den Audioserver.

## Mikrofon kaufen

**Seeed XIAO ESP32-S3 Sense**: bei Reichelt Artikel **406873** (mit Stiftleiste) oder **358353** (ohne Stiftleiste), dasselbe Board. Artikel **358354** ist das Board ohne Sense-Modul und hat **kein Mikrofon**.

- Die mitgelieferte Stabantenne auf den U.FL-Stecker setzen.
- Strom über USB-C. Bei PoE nur über einen Splitter auf 5 V.
- Die Kamera bleibt aus. Das Board erhält nur WLAN und seinen eigenen Schlüssel.
- Home Assistant darf das Board nicht zusätzlich übernehmen, sonst hat Jarvis keinen Zugriff auf den Sprachkanal.

## Firmware

`firmware/jarvis-mic.yaml` wird vom Workflow **Firmware** mit ESPHome 2026.10.2 gebaut. Das Abbild landet in `jarvis/jarvis/static/firmware/` und wird von Pair und dem Update-Knopf auf der Mikrofonseite benutzt. Nach einer Änderung an der YAML baut der Workflow neu; manuell über *Actions → Firmware → Run workflow*. Auf dem Board liegen die Wakewords „Jarvis“ und „Friday“; aktiv ist immer das eine, das der Server wählt. Schon gekoppelte Boards übernehmen beide mit dem Update-Knopf, sobald das neue Abbild (ab 1.0.4) vorliegt.

Ab Firmware 1.0.5 beginnt der Satz 200 ms vor dem Moment, in dem das Weckwort erkannt wurde. Vorher ging bei „Jarvis Stehlampe an“ ohne Pause das erste Wort verloren, weil das Board nach dem Weckwort sein Mikrofon neu öffnete. Das Board behält dafür laufend die letzte halbe Sekunde im Arbeitsspeicher (`firmware/components/pre_roll`). Gesendet wird davon nur nach einem Weckwort etwas, gespeichert nichts. Boards mit älterer Firmware laufen unverändert weiter.

**Alle aktualisieren** auf der Mikrofonseite (sichtbar ab zwei veralteten, verbundenen Boards) versorgt die Mikrofone nacheinander. Meldet sich eines nicht innerhalb von vier Minuten mit der neuen Firmware zurück, behalten die übrigen ihre alte.

## Entwicklung

```bash
cd jarvis
pip install -r requirements-dev.txt
python -m pytest
```

Der Workflow **CI** führt die Tests aus, prüft die Skripte der Oberfläche, baut beide Images und startet sie zum Probelauf. Sind im Repository die Secrets `COOLIFY_DEPLOY_URL` (Deploy-Webhook der Anwendung aus Coolify) und `COOLIFY_TOKEN` (API-Token aus Coolify) hinterlegt, stößt er nach einem grünen Lauf auf `main` den Redeploy an. Coolify muss dafür von GitHub aus erreichbar sein. Für ein Coolify im Heimnetz ist die [automatische Aktualisierung](#automatische-aktualisierung) gedacht.

## Grenzen

- Die Ansage über den Audioserver (Upload und `playuploadedfile` mit dem Miniserver-Token) ist von Loxone nicht offiziell dokumentiert, aber auf Audioserver-Firmware 17.2/17.3 von mehreren Projekten bestätigt.
- Speichern auf den Miniserver per MCP funktioniert nur, wenn Loxone Config dieses Werkzeug anbietet.
- Kameras, E-Mail, Kalender, Bestellungen und Türöffnung sind bewusst nicht enthalten.
