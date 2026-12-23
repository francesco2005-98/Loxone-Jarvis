"""The general skills: arithmetic, units, calendar, world clock, moon, chance, spelling, kitchen, small talk, notes.

Expected values are known independently of the code: calendars, almanacs and tables, not a copy of its output.
"""

import asyncio
import os
import random
import re
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from jarvis.brain.skills import Skills, days, letters, sky
from jarvis.brain.skills.words import digits, in_words, normal, ordinal, year_text
from jarvis.brain.tools import Turn
from jarvis.voice.arbitration import AreaSession

BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 23, 15, 0, tzinfo=BERLIN)  # A Wednesday.


@pytest.fixture(scope="module")
def shared():
    """One example house for all single questions; the skills keep no state between two sessions."""
    from benchmarks.eval_house import build

    before = dict(os.environ)
    house, area, sent = build()
    house.skills = Skills(house, random.Random(7))
    house.skills.now = lambda: NOW
    house.settings.update({"house.lat": 52.52, "house.lon": 13.405})
    yield house, area, sent
    asyncio.run(house.brain.close())
    asyncio.run(house.audioserver.stop())
    house.db.close()
    os.environ.clear()
    os.environ.update(before)


def ask(house, area, text, session=None, person=None):
    turn = Turn(area=area, lang="de", text=text, person_id=person, session=session or AreaSession(area.id))
    return asyncio.run(house.skills.handle(turn))


@pytest.fixture
def home(dry_house):
    """The whole way of a sentence, from handle_text to the reply."""
    house, area, sent = dry_house
    house.skills.now = lambda: NOW
    session = AreaSession(area.id)

    def say(text, person="p1"):
        reply, _ = asyncio.run(house.coordinator.handle_text(session, area, text, "de", person))
        house.coordinator.note_playback(session, reply, True)
        return reply

    return house, area, sent, say


ANSWERS = """
# arithmetic
Was ist 17 mal 23?|391
Jarvis, wie viel ist sieben mal acht|56
Kannst du mir sagen, wie viel 12 mal 12 ist|144
wie viel ist zwölf plus dreißig|42
Was macht 45 plus 55|100
Wie viel sind dreihundertfünfundzwanzig geteilt durch fünf|65
Was ergibt 1000 minus 1|999
Was ist 48 durch 7|rund 6,86
Was sind 3,5 plus 1,25|4,75
drei komma fünf mal zwei|7
minus fünf mal minus vier|20
Was ist 5 minus 12|minus 7
Wie viel ist eine Million mal eine Million|Billion
Wie viel ist 1.234 plus 1|1235
Zwölf durch null|Durch null
Was ist 0 durch 5|0
Was ist die Wurzel aus 144|12
Quadratwurzel von 81|9
Wurzel aus 2|1,41
Wurzel aus minus 4|keine reelle
Wie viel ist 2 hoch 10|1024
Was ist 5 zum Quadrat|25
Wie viel ist 5 Fakultät|120
Klammer auf 3 plus 4 Klammer zu mal 2|14
(3 + 4) * 2|14
2 plus 3 mal 4|14
Wie viel ist 15 Prozent von 80|12
Was ist 20 Prozent von 150|30
Wie viel Prozent sind 30 von 120|25 Prozent
100 Euro plus 19 Prozent|119 Euro
Wie viel ist 80 Euro mit 25 Prozent Rabatt|60 Euro
20 Prozent Rabatt auf 50 Euro|40 Euro
Wie viel Trinkgeld sind 10 Prozent von 48 Euro|4 Euro 80
Teile die Rechnung von 84 Euro durch 4 Personen|21 Euro
Teile 100 durch 8|12,5
Addiere 5 und 7|12
Zieh 5 von 12 ab|7
Halbiere 9|4,5
Verdopple 21|42
Was ist die Hälfte von 250|125
Was ist das Doppelte von 17|34
Wie viel ist ein Viertel von 200|50
Wie viel ist ein Drittel von 90|30
Runde 3,14159 auf zwei Stellen|3,14
Ist 97 eine Primzahl|Ja
Ist 91 eine Primzahl|Nein
Wie viel ist der Durchschnitt von 3, 5 und 10|6
# units
Wie viele Meter sind 3 Kilometer|3000 Meter
Wie viel sind 5 Meilen in Kilometern|8,05
Wie viel sind 10 Zoll in Zentimeter|25,4
Wie viele Zentimeter sind 2 Meter 50|250 Zentimeter
Was sind 100 Grad Fahrenheit in Celsius|37,8
Wie viel sind 0 Grad Celsius in Fahrenheit|32
Was sind minus 40 Grad Celsius in Fahrenheit|minus 40
Wie viel Gramm hat ein Pfund|500 Gramm
Wie viel ist eine Unze in Gramm|28,35
Wie viel Kilo sind 5 Zentner|250 Kilo
Wie viele Milliliter sind eine Tasse|250 Milliliter
Wie viel ist ein Esslöffel in Milliliter|15 Milliliter
Wie viele Liter hat ein Kubikmeter|1000 Liter
Wie viel Quadratmeter hat ein Hektar|10.000
Rechne 72 km/h in Meter pro Sekunde um|20 Meter
Wie viel sind 100 km/h in Meilen pro Stunde|62,14
Wie viele Minuten hat ein Tag|1440
Wie viele Sekunden hat eine Stunde|3600
Wie viele Stunden sind 90 Minuten|30 Minuten
Wie viele Stunden sind 30 Minuten|halbe Stunde
Wie viel PS sind 100 Kilowatt|135,96
Was kosten 3 Kilowattstunden bei 35 Cent|ein Euro und 5 Cent
Was kostet es, wenn ein Gerät mit 2000 Watt 3 Stunden läuft bei 30 Cent|ein Euro 80
Wie viel Strom verbraucht ein Gerät mit 100 Watt in 24 Stunden|2,4 Kilowattstunden
# calendar, on Wednesday, 23 December 2026
Welcher Wochentag ist der 24. Dezember 2027|Freitag
Welcher Wochentag war der 9. November 1989|Donnerstag
Welcher Wochentag war der 3. Oktober 1990|Mittwoch
Welcher Tag war der 20. Juli 1969|Sonntag
Welcher Tag war der 29. Februar 2000|Dienstag
Welcher Tag ist der 31. April|gibt es nicht
Welcher Tag war gestern|Dienstag, der zweiundzwanzigste
Welcher Tag war vorgestern|Montag, der einundzwanzigste
Was ist übermorgen für ein Tag|Freitag, der fünfundzwanzigste
Was für ein Wochentag ist morgen|Donnerstag
Welches Datum ist morgen|vierundzwanzigste Dezember
Was ist morgen für ein Datum|vierundzwanzigste Dezember
Welches Datum ist nächsten Freitag|fünfundzwanzigste Dezember
Auf welchen Tag fällt Heiligabend|Donnerstag
Ist der 1. Mai ein Samstag|Ja
Ist der 1. Mai 2026 ein Samstag|Nein
Welcher Tag ist in 45 Tagen|Samstag, der sechste Februar 2027
Welcher Tag ist in 9 Tagen|Freitag, der erste Januar 2027
Welches Datum haben wir in zwei Wochen|sechste Januar 2027
Welches Datum ist in zwei Monaten|dreiundzwanzigste Februar 2027
Welcher Tag war vor 100 Tagen|vierzehnte September 2026
Wann ist Ostern 2027|achtundzwanzigsten März 2027
Wann war Ostern 2024|einunddreißigsten März 2024
Wann ist Ostern 2038|fünfundzwanzigsten April 2038
Wann ist nächstes Jahr Ostern|achtundzwanzigsten März 2027
Wann ist Karfreitag 2027|sechsundzwanzigsten März
Wann ist Pfingsten 2027|sechzehnten Mai
Wann ist Rosenmontag 2027|achten Februar
Wann ist Aschermittwoch 2026|achtzehnten Februar
Wann ist Muttertag 2027|neunten Mai
Wann ist Vatertag 2027|sechsten Mai
Wann ist der erste Advent 2027|achtundzwanzigsten November
Wann war der erste Advent 2023|dritten Dezember
Wann war der erste Advent 2022|siebenundzwanzigsten November
Wann ist der vierte Advent 2027|neunzehnten Dezember
Wann ist Totensonntag 2026|zweiundzwanzigsten November
Wann ist Buß- und Bettag 2026|achtzehnten November
Wann ist Weihnachten|Freitag, dem fünfundzwanzigsten Dezember
Wie viele Tage sind es noch bis Weihnachten?|Morgen ist Heiligabend
Wie lange noch bis Silvester|Noch 8 Tage
Wie viele Tage noch bis zum 3. Mai|131 Tage
Wie viele Tage bis zum 1. Januar|9 Tage
Wie viele Tage bis zum 29. Februar|433 Tage
Wie oft muss ich noch schlafen bis Heiligabend|einmal
Wie viele Tage liegen zwischen dem 1. Januar 2024 und dem 1. März 2024|60 Tage
Wie viele Tage liegen zwischen dem 1. Januar 2023 und dem 1. März 2023|59 Tage
Wie viele Tage sind seit dem 1. Januar 2000 vergangen|9853 Tage
Welche Kalenderwoche haben wir|Kalenderwoche 52
In welcher Kalenderwoche ist der 1. Januar 2027|Kalenderwoche 53
In welcher Kalenderwoche ist der 4. Januar 2027|Kalenderwoche 1.
Wann ist Kalenderwoche 1 2027|vierten Januar 2027
Wie viele Wochen hat das Jahr 2026|53
Wie viele Wochen hat das Jahr 2027|52
Ist 2028 ein Schaltjahr|Ja
Ist 1900 ein Schaltjahr|Nein
War 2000 ein Schaltjahr|Ja
Ist nächstes Jahr ein Schaltjahr|Nein
Wann ist das nächste Schaltjahr|2028
Wie viele Tage hat der Februar 2028|29
Wie viele Tage hat der Februar|28
Wie viele Tage hat der September|30
Wie viele Tage hat dieser Monat|31
Der wievielte Tag des Jahres ist heute|dreihundertsiebenundfünfzigste
Wann wird die Uhr umgestellt|achtundzwanzigsten März 2027
Wann beginnt die Winterzeit|einunddreißigsten Oktober 2027
Wird die Uhr im Oktober vor oder zurückgestellt|zurückgestellt
Haben wir gerade Winterzeit|Ja
Haben wir Sommerzeit|Nein
Welches Sternzeichen ist der 3. Mai|Stiers
Welches Sternzeichen hat jemand, der am 10. August geboren ist|Löwen
Welches Sternzeichen ist der 1. Januar|Steinbocks
Wie alt ist jemand, der am 24. Dezember 1980 geboren ist|45 Jahre
Wie alt ist jemand, der am 23. Dezember 1980 geboren ist|46 Jahre
Wie alt ist jemand, der 1980 geboren ist|sonst 45
# holidays
Ist morgen Feiertag?|Nein
Ist übermorgen Feiertag|Ja
Ist der 1. Mai ein Feiertag|Ja
Ist Karfreitag ein Feiertag|Ja
Ist der 6. Januar ein Feiertag|Sachsen-Anhalt
Ist am 6. Januar in Bayern Feiertag|Ja
Ist am 6. Januar in Hessen Feiertag|Nein
Ist am 1. November in Nordrhein-Westfalen Feiertag|Ja
Ist der 31. Oktober in Niedersachsen ein Feiertag|Ja
Ist der 31. Oktober in Bayern ein Feiertag|Nein
Ist am 8. März in Berlin Feiertag|Ja
Ist am 15. August in Bayern Feiertag|kommt auf den Ort an
Ist am 15. August im Saarland Feiertag|Ja
Ist der 20. September in Thüringen ein Feiertag|Ja
Ist der Buß- und Bettag in Deutschland ein Feiertag|Sachsen
Ist Heiligabend ein Feiertag|Nein
Wo ist Fronleichnam Feiertag|Hessen
Wann ist der nächste Feiertag|erste Weihnachtstag
Welche Feiertage gibt es im Juli|keinen
# world clock, 15:00 in Berlin in winter
Wie spät ist es in New York?|In New York ist es 9 Uhr
Wie spät ist es gerade in Tokio|23 Uhr
Wie viel Uhr ist es in London|14 Uhr
Wie spät ist es in Sydney|ein Uhr, dort ist schon Donnerstag
Wie spät ist es in Neu-Delhi|19 Uhr 30
Wie spät ist es in Kathmandu|19 Uhr 45
Wie viel Uhr ist es in China|22 Uhr
Welche Uhrzeit ist es in Kalifornien|6 Uhr
Wie spät ist es auf Hawaii|4 Uhr
Wie spät ist es in der Türkei|17 Uhr
Wie spät ist es in Reykjavik|14 Uhr
Wie spät ist es in den USA|New York ist es 9 Uhr
Wie spät ist es in Australien|Perth ist es 22 Uhr
Wie spät ist es in Los Angeles, wenn es hier 18 Uhr ist|9 Uhr
Wie spät ist es in Tokio, wenn es hier 20 Uhr ist|4 Uhr am nächsten Tag
Wie groß ist der Zeitunterschied zu New York|6 Stunden früher
Zeitunterschied zu Tokio|8 Stunden später
Wie viele Stunden Zeitunterschied haben wir zu Paris|genauso spät
# sun, moon, seasons
Wann ist Vollmond|morgen, um 2 Uhr 28
Wann ist der nächste Neumond|siebten Januar 2027
Ist heute Vollmond|Nein
Nimmt der Mond zu|nimmt zu
Wann beginnt der Frühling|zwanzigsten März 2027 um 21 Uhr 2
Wann ist Sommeranfang|einundzwanzigsten Juni 2027
Welche Jahreszeit haben wir|Winter
Wann ist der längste Tag des Jahres|einundzwanzigsten Juni
Wie lang ist der Tag heute|7 Stunden und 39 Minuten
Werden die Tage schon wieder länger|Ja
Wann geht morgen die Sonne auf|8 Uhr 1
# chance
Wirf eine Münze|~Kopf\\.|Zahl\\.
Kopf oder Zahl|~Kopf\\.|Zahl\\.
Würfel mal|~Eine (Eins|Zwei|Drei|Vier|Fünf|Sechs)\\.
Würfle mit zwei Würfeln|zusammen
Zufallszahl von 7 bis 7|Sieben
Nenn mir eine Zahl zwischen eins und drei|~(Eins|Zwei|Drei)\\.
Pizza oder Pasta, entscheide du|~Pizza|Pasta
Entscheide dich, Pizza oder Pasta|~Pizza|Pasta
Wer fängt an, Anna oder Ben?|~Anna|Ben
Zieh einen Namen aus Anna, Ben und Clara|~Anna|Ben|Clara
Mische Anna, Ben und Clara|Reihenfolge
Bilde zwei Teams aus Anna, Ben, Clara und David|Team zwei
# letters
Buchstabiere Rhythmus|R, H, Y, T, H, M, U, S
Buchstabiere Straße|S, T, R, A, Eszett, E
Buchstabiere Maier mit dem NATO-Alphabet|Mike, Alfa, India, Echo, Romeo
Buchstabiere Müller nach der deutschen Buchstabiertafel|Martha, Übermut, Ludwig, Ludwig, Emil, Richard
Wie viele Buchstaben hat das Wort Donau|5
Wie oft kommt der Buchstabe e in Kaffee vor|2 Mal
Was ist Lager rückwärts|R, E, G, A, L
Was ist 1999 in römischen Zahlen|M, C, M, X, C, I, X
4000 in römischen Zahlen|bis 3999
Was ist die römische Zahl MCMXC|1990
Was bedeutet die römische Zahl XIV|14
42 in binär|1, 0, 1, 0, 1, 0
# kitchen
Wie lange muss ein weiches Ei kochen?|5 Minuten
Wie lange braucht ein hartes Ei|10 Minuten
Wie lange muss ich Eier kochen|wachsweich 7
Wie lange muss grüner Tee ziehen|2 bis 3 Minuten
Wie lange müssen Kartoffeln kochen|20 bis 25
Wie lange muss Reis kochen|15 bis 20
Wie viel Nudeln brauche ich für 5 Personen|500 bis 625 Gramm
Wie viel Reis pro Person|60 bis 80 Gramm
Rechne 300 Gramm Mehl von 4 auf 6 Personen um|450 Gramm Mehl
Rechne 3 Eier von 4 auf 6 Personen um|4,5 Eier
180 Grad Ober- und Unterhitze in Umluft|160 Grad
Gasherd Stufe 3 in Grad|200 Grad
# small talk and himself
Wie geht es dir|~\\w
Hey Jarvis, wie geht es dir heute|~\\w
Wer bist du|Jarvis
Was kannst du alles|Licht
Guten Morgen|Guten Morgen
Hallo Jarvis|~\\w
Vielen Dank|~\\w
Du bist toll|~\\w
Du bist doof|~\\w
Gute Nacht|~\\w
Erzähl mir einen Witz|~\\w
Erzähl mir einen Fun Fact|~\\w
Sing mir ein Lied|Musik
Hörst du mich|~\\w
Bist du ein Mensch|~\\w
Frohe Weihnachten|~\\w
Welche Version hast du|Version 1 Punkt
Wie lange läufst du schon|~\\w
Welche Mikrofone sind online|Mikrofon
Ist der Miniserver verbunden|Miniserver
Zähl bis fünf|Eins, zwei, drei, vier, fünf.
Zähl von drei rückwärts|Drei, zwei, eins, null.
"""


def rows(block):
    return [line.split("|", 1) for line in block.replace("\\\\", "\\").strip().splitlines() if not line.startswith("#")]


@pytest.mark.parametrize("text, needle", rows(ANSWERS))
def test_answers(shared, text, needle):
    house, area, sent = shared
    reply = ask(house, area, text)
    assert reply, "not answered"
    if needle.startswith("~"):
        assert re.search(needle[1:], reply), reply
    else:
        assert needle in reply, reply
    assert not re.match(r"\d+\. ", reply), "read as a list number"
    assert not re.search(r"\{|\bdu\b|\bdir\b|\bdein", reply), reply
    assert not sent


NOT_MINE = """
Mach das Licht im Wohnzimmer auf 50 Prozent|Licht um zehn Prozent heller|Stell die Heizung im Bad auf 22 Grad|Rollo auf 30 Prozent
Rollos halb runter|Mach die Hälfte der Lichter aus|Stell einen Timer auf 10 Minuten|Wie lange läuft der Timer noch|Stopp den Timer
Stoppe die Musik|Stopp|Runde Lampe an|Licht an|Alle Rollos im Haus runter|Jalousie im Bad hoch|Würfel aus|Schalte Gerät 3 ein
Mach morgen das Licht im Bad um 7 Uhr an|In 10 Minuten Licht aus|Weck mich morgen um 7|Erinnere mich in 45 Minuten an die Pizza
Erinnere mich am 3. Mai an Annas Geburtstag|Wie warm ist es im Bad|Wie warm ist es draußen|Wann geht die Sonne auf|Wann geht heute die Sonne unter
Wo ist das Licht noch an|Wo ist noch ein Fenster offen|Wo ist es am wärmsten|Wie viele Fenster sind offen|Wie viele Lichter sind an
Wie viele Rollos sind unten|Wie steht der Rollladen in der Küche|Wie ist die Temperatur im Schlafzimmer|Was ist auf der Einkaufsliste
Setz 3 Eier auf die Einkaufsliste|Setz 500 Gramm Mehl und zwei Liter Milch auf die Einkaufsliste|Wie viel Strom verbrauchen wir gerade
Wie viel Strom haben wir heute verbraucht|Was kostet der Strom gerade|Wie viel Kilowatt macht die Solaranlage|Musik lauter|Spiel Musik
Spiel was Schönes|Spiel ein Lied von Queen|Nächstes Lied|Lauter|Noch lauter|Heller|Noch ein bisschen|Weiter|Mach weiter|Noch einen
Mach das Garagentor auf|Garage zu|Alarm scharf|Ist die Haustür zu|Bist du sicher|Ist morgen Müllabfuhr|Wann wird der Müll abgeholt
Was steht morgen im Kalender|Welche Termine habe ich heute|Wann ist mein nächster Termin|Kinomodus|Szene Kochen|Alles aus|Wie spät ist es
Welcher Raum ist am wärmsten|Guten Morgen, mach das Licht an|Gute Nacht, mach alles aus|Danke, mach das Licht aus|Zähl die offenen Fenster
Wie lange ist das Fenster schon offen|Seit wann ist das Licht an|Wann war das Garagentor zuletzt offen|Wie oft war das Garagentor heute offen
Fünf|Zwei Uhr|Dreißig Prozent|Um acht|50 Prozent|Noch zwei Grad mehr|Zwei Grad wärmer|Plus zwei Grad|Und noch mal 10 Prozent|Und mal drei
Mach es um 5 Prozent dunkler|Fenster 1 zu|Lampe 3 an|Rollladen auf Position 3|Lüftung auf Stufe 2|Stufe 3|Zweite Lampe von links an
Wie viele Tage hat es geregnet|Wie spät war es, als die Titanic sank|Wie spät ist es auf dem Mars|Wie spät ist es in Buxtehude|Wie spät ist es in der Küche
Erzähl mir etwas über Witze im Mittelalter|Erzähl mir einen Witz über Katzen|Wer hat die Wurzelrechnung erfunden|Was ist eine Primzahl
Wie rechnet man Prozent aus|Warum gibt es Schaltjahre|Warum feiern wir Ostern|Was bedeutet Fronleichnam|Warum wird die Uhr umgestellt
Wie entsteht Vollmond|Wie viele Monde hat der Jupiter|Wann geht der Mond auf|Wie weit ist es nach München|Wie weit ist der Mond entfernt
Wie hoch ist der Eiffelturm|Wie alt ist Angela Merkel|Wann hat Goethe Geburtstag|Wer hat heute Geburtstag|Wann wurde Einstein geboren
Wie viel wiegt ein Elefant|Wie schnell läuft ein Mensch 100 Meter|Wie viel kostet ein Liter Benzin|Wie viel sind 100 Euro in Dollar
Wie viel sind 20 Dollar in Euro|Wie viel Kalorien hat eine Banane|Wie viel Zucker ist in einer Cola|Wie viele Einwohner hat Tokio
Wie ist das Wetter in Tokio|Was ist die Hauptstadt von Australien|Wie lange dauert ein Flug nach New York|Soll ich heute einen Schirm mitnehmen
Soll ich das Fenster öffnen oder schließen|Entscheide: Licht an oder aus|Tee oder Kaffee, was ist gesünder|Wer gewinnt die Bundesliga
Wie steht es im Spiel Bayern gegen Dortmund|Wie steht es|Wer führt in der Bundesliga|Was heißt Schmetterling auf Französisch|Wer war Julius Cäsar
Wie koche ich ein perfektes Ei|Wie lange muss ein Braten in den Ofen|Wie lange kocht man Kichererbsen|Wie lange braucht der Trockner noch
Wie lange braucht Licht von der Sonne zur Erde|Welcher Tee hilft gegen Husten|Wie heiß ist die Sonne|Wann ist das nächste Konzert von Coldplay
Wann ist Weihnachten in Russland|Welche Feiertage gibt es in Japan|Ist morgen Feiertag in Italien|Ist morgen in Österreich Feiertag
Welches Sternzeichen passt zu Stier|Wann kommt der nächste Bus|Was ist los|Was gibt es Neues|Was läuft heute im Fernsehen|Kannst du Klavier spielen
Bist du sicher, dass das Fenster zu ist|Mir ist langweilig|Mir ist kalt|Ich bin müde|Ich bin zuhause|Wo bin ich|Wie heiße ich|Wer bin ich
Was habe ich gerade gesagt|Hast du gut geschlafen|Was ist der Sinn des Lebens|Wo liegt der Ersatzschlüssel|Wie schreibt man Portemonnaie
Zwei hoch drei hoch zwei|80 minus 19 Prozent mal 2|Wann geht am Freitag die Sonne in Rom unter|Wann ist das nächste Bundesligaspiel|Bayern hat 3 Punkte
"""


@pytest.mark.parametrize("text", [t for line in NOT_MINE.strip().splitlines() for t in line.split("|")])
def test_everything_else_is_left_alone(shared, text):
    house, area, _ = shared
    assert ask(house, area, text) is None


def test_enough_cases():
    assert len(rows(ANSWERS)) >= 250
    assert sum(len(line.split("|")) for line in NOT_MINE.strip().splitlines()) >= 150


# ------------------------------------------------------------- known values
def test_full_and_new_moons_match_the_almanac():
    full = [datetime(2026, 1, 3, 10, 3), datetime(2026, 3, 3, 11, 38), datetime(2026, 5, 31, 8, 45), datetime(2026, 12, 24, 1, 28)]
    new = [datetime(2026, 8, 12, 17, 37), datetime(2027, 8, 2, 10, 5)]  # Two eclipses of the sun.
    for kind, moments in ((2, full), (0, new)):
        for known in (m.replace(tzinfo=timezone.utc) for m in moments):
            assert abs(sky.next_phase(kind, known - timedelta(days=5)) - known) < timedelta(minutes=2)
    assert sky.moon_light(full[0].replace(tzinfo=timezone.utc)) > 0.995
    assert sky.moon_light(new[0].replace(tzinfo=timezone.utc)) < 0.005


def test_seasons_match_the_almanac():
    known = {2026: ((3, 20, 14, 46), (6, 21, 8, 24), (9, 23, 0, 5), (12, 21, 20, 50)), 2027: ((3, 20, 20, 25), (6, 21, 14, 11), (9, 23, 6, 2), (12, 22, 2, 42))}
    for year, moments in known.items():
        for index, moment in enumerate(moments):
            assert abs(sky.season_start(year, index) - datetime(year, *moment, tzinfo=timezone.utc)) < timedelta(minutes=2)


def test_easter_and_advent():
    known = {1961: (4, 2), 2000: (4, 23), 2008: (3, 23), 2011: (4, 24), 2024: (3, 31), 2025: (4, 20), 2026: (4, 5), 2027: (3, 28), 2028: (4, 16), 2038: (4, 25), 2285: (3, 22)}
    for year, day in known.items():
        assert days.easter(year) == date(year, *day)
    assert days.advent(2017, 4) == date(2017, 12, 24)  # The fourth Sunday can be Christmas Eve itself.
    assert days.advent(2023) == date(2023, 12, 3)


def test_number_of_public_holidays_per_state():
    many = {"BY": 12, "BW": 12, "SL": 12, "NW": 11, "RP": 11, "HE": 10, "BE": 10, "HB": 10, "HH": 10, "NI": 10, "SH": 10, "BB": 12, "MV": 11, "SN": 11, "ST": 11, "TH": 11}
    for state, number in many.items():
        assert sum(days._holds_in(row[2], state) for row in days.holidays(2027)) == number, state
    assert date(2028, 6, 17) in [row[0] for row in days.holidays(2028)] and date(2027, 6, 17) not in [row[0] for row in days.holidays(2027)]


def test_the_state_comes_from_the_address(shared):
    house, area, _ = shared
    for address, reply in (("Köln, Nordrhein-Westfalen, Deutschland", "Nein"), ("München, Bayern, Deutschland", "Ja"), ("Magdeburg, Sachsen-Anhalt", "Ja"), ("Hannover, Niedersachsen", "Nein")):
        house.settings.update({"house.location": address})
        assert ask(house, area, "Ist am 6. Januar Feiertag?").startswith(reply), address
    house.settings.update({"house.location": "Wien, Österreich"})
    assert ask(house, area, "Ist morgen Feiertag?") is None
    house.settings.update({"house.location": ""})


@pytest.mark.parametrize("now, text, needle", [
    (datetime(2027, 3, 27, 12, 0), "Wann wird die Uhr umgestellt", "Nacht zu morgen"),
    (datetime(2027, 7, 1, 12, 0), "Haben wir gerade Sommerzeit", "Ja"),
    (datetime(2027, 7, 1, 12, 0), "Wann wird die Uhr umgestellt", "einunddreißigsten Oktober 2027"),
    (datetime(2027, 3, 20, 15, 0), "Wie spät ist es in New York", "10 Uhr"),  # America changes two weeks earlier.
    (datetime(2027, 3, 28, 12, 0), "Wie spät ist es in New York", "6 Uhr"),
    (datetime(2027, 7, 1, 0, 0), "Wie spät ist es in London", "23 Uhr, dort ist noch Mittwoch"),
    (datetime(2027, 1, 31, 12, 0), "Welches Datum ist in einem Monat", "achtundzwanzigste Februar 2027"),
    (datetime(2028, 1, 31, 12, 0), "Welches Datum ist in einem Monat", "neunundzwanzigste Februar 2028"),
    (datetime(2028, 2, 29, 12, 0), "Welches Datum ist in einem Jahr", "achtundzwanzigste Februar 2029"),
    (datetime(2028, 2, 28, 23, 59), "Welcher Tag ist morgen", "neunundzwanzigste Februar 2028"),
    (datetime(2027, 1, 1, 0, 0), "Welcher Tag war gestern", "einunddreißigste Dezember 2026"),
    (datetime(2027, 1, 1, 9, 0), "Welche Kalenderwoche haben wir", "Kalenderwoche 53"),
    (datetime(2026, 12, 24, 9, 0), "Wie viele Tage sind es noch bis Weihnachten", "heute ist Heiligabend"),
    (datetime(2026, 12, 26, 9, 0), "Wie viele Tage sind es noch bis Weihnachten", "363 Tage"),
    (datetime(2026, 12, 1, 9, 0), "Wie viele Tage sind es noch bis Weihnachten", "23 Tage"),
    (datetime(2026, 4, 5, 9, 0), "Wann ist Ostern", "Heute"),
    (datetime(2026, 4, 6, 9, 0), "Wann ist Ostern", "2027"),
    (datetime(2026, 11, 29, 9, 0), "Wie viele Tage bis zum ersten Advent", "heute"),
])
def test_borders_of_the_calendar(shared, now, text, needle):
    house, area, _ = shared
    house.skills.now = lambda: now.replace(tzinfo=BERLIN)
    try:
        assert needle in ask(house, area, text)
    finally:
        house.skills.now = lambda: NOW


def test_words_in_both_directions():
    assert digits("dreihundertfünfundvierzig") == "345"
    assert digits("zwei millionen fünfhunderttausend") == "2500000"
    assert digits("eintausendneunhundertneunundneunzig") == "1999"
    assert digits("drei komma eins vier") == "3.14"
    assert digits("eine lampe") == "eine lampe"
    assert [int(digits(in_words(n))) for n in range(0, 3000)] == list(range(0, 3000))
    assert [ordinal(n) for n in (1, 3, 7, 8, 19, 20, 31)] == ["ersten", "dritten", "siebten", "achten", "neunzehnten", "zwanzigsten", "einunddreißigsten"]
    assert year_text(1987) == "neunzehnhundertsiebenundachtzig" and year_text(2027) == "2027"
    assert [letters.from_roman(letters.roman(n)) for n in range(1, 4000)] == list(range(1, 4000))
    assert letters.from_roman("IIII") is None
    assert normal("Hey Jarvis, was ist am 3.5.2027?").endswith("3. mai 2027")


def test_arithmetic_never_hangs_and_never_evaluates(shared):
    house, area, _ = shared
    assert "zu groß" in ask(house, area, "9 hoch 999999999")
    assert ask(house, area, "Was ist 9 hoch 9 hoch 9") is None
    for text in ("__import__('os')", "1 plus os", "1 plus", "mal 3", "(" * 200 + "1", "1 plus 2 Licht", "9" * 290):
        assert ask(house, area, text) is None
    from jarvis.brain.skills import calc

    assert calc.compute("0.1 plus 0.2").value == Fraction(3, 10)


# ------------------------------------------------------------- conversations
def test_a_result_is_carried_on(home):
    _, _, sent, say = home
    assert "20" in say("Was ist 4 mal 5?")
    assert "60" in say("und mal drei")
    assert "30" in say("davon die Hälfte")
    assert not sent


def test_a_result_is_forgotten_after_another_answer_or_two_minutes(home, monkeypatch):
    house, area, _, _ = home
    session = AreaSession(area.id)
    ask(house, area, "Was ist 4 mal 5?", session)
    session.last_spoken = "Es ist 15 Uhr."  # The clock was asked in between.
    assert ask(house, area, "und mal drei", session) is None
    session.last_spoken = ""
    monkeypatch.setattr("jarvis.brain.skills.FRESH_S", 0.0)
    assert ask(house, area, "und mal drei", session) is None


def test_a_percentage_after_a_lamp_means_the_lamp(home):
    house, area, sent, _ = home
    session = AreaSession(area.id)
    assert ask(house, area, "Was ist 4 mal 5?", session)
    assert ask(house, area, "plus 10 Prozent", session)
    assert ask(house, area, "Was ist 4 mal 5?", session)
    asyncio.run(house.coordinator.handle_text(session, area, "Licht auf 40 Prozent", "de", "p1"))
    assert sent and ask(house, area, "plus 10 Prozent", session) is None


def test_the_city_and_the_joke_go_on(home):
    _, _, _, say = home
    say("Wie spät ist es in New York?")
    assert say("Und in Tokio?") == "In Tokio ist es 23 Uhr."
    first = say("Erzähl mir einen Witz")
    assert say("Noch einen") != first


def test_the_egg_timer_starts_after_a_yes_only(home):
    house, _, sent, say = home
    assert say("Wie lange muss ein weiches Ei kochen?").endswith("Soll ich einen Timer auf 5 Minuten stellen?")
    assert not house.timers.list()
    assert "5 Minuten" in say("Ja bitte")
    (timer,) = house.timers.list()
    assert timer["label"] == "das Ei" and timer["kind"] == "timer"
    say("Mach das rückgängig")
    assert not house.timers.list()
    say("Wie lange muss grüner Tee ziehen?")
    assert "3 Minuten" in say("Ja, auf 3 Minuten")
    house.timers.cancel(bereich_id=None)
    say("Wie lange kochen Nudeln?")
    assert say("Nein danke") == "Abgebrochen."
    assert not house.timers.list() and not sent


def test_the_yes_of_another_question_starts_no_timer(home):
    house, _, sent, say = home
    say("Wie lange muss ein weiches Ei kochen?")
    assert say("Mach das Garagentor auf").endswith("?")  # The gate asks for itself now.
    say("Nein")
    assert not house.timers.list() and not sent
    say("Setz Milch auf die Einkaufsliste")
    say("Wie lange muss ein weiches Ei kochen?")
    say("Lösch die Einkaufsliste")
    say("Ja")
    assert not house.timers.list() and not house.lists.items("Einkaufsliste")
    say("Wie lange muss ein weiches Ei kochen?")
    assert say("Wie spät ist es in London?") == "In London ist es 14 Uhr."
    assert "nichts offen" in say("Ja")
    assert not house.timers.list()


def test_a_yes_from_somebody_else_starts_no_timer(home):
    house, _, _, say = home
    say("Wie lange muss ein weiches Ei kochen?", person="p1")
    say("Ja", person="p2")
    assert not house.timers.list()


def test_stopwatch_and_score(home):
    house, _, _, say = home
    clock = [NOW]
    house.skills.now = lambda: clock[0]
    assert say("Starte die Stoppuhr") == "Die Zeit läuft."
    clock[0] += timedelta(seconds=65)
    assert say("Zwischenzeit") == "Zwischenzeit: eine Minute und 5 Sekunden."
    clock[0] += timedelta(seconds=25)
    assert say("Stopp die Stoppuhr") == "Gestoppt bei einer Minute und 30 Sekunden."
    assert "keine Stoppuhr" in say("Stoppuhr stoppen")
    say("Neues Spiel mit Anna und Ben")
    say("Punkt für Anna")
    say("Drei Punkte für Ben")
    assert say("Wer führt?") == "Ben führt mit 3 Punkten. Anna 1."
    say("Zieh Ben 2 Punkte ab")
    assert say("Wie steht es?").startswith("Unentschieden")
    say("Spiel beenden")
    assert ask(house, home[1], "Wie steht es") is None


# -------------------------------------------------------------------- notes
def test_birthdays_from_the_notes(home):
    house, _, _, say = home
    say("Merk dir, Anna hat am 3. Mai Geburtstag")
    say("Merk dir, dass Ben am 24. Dezember 1980 Geburtstag hat")
    assert say("Wann hat Anna Geburtstag?") == "Anna hat am dritten Mai Geburtstag. Das ist in 131 Tagen."
    assert say("Wann ist Annas Geburtstag?").startswith("Anna hat am dritten Mai")
    assert say("Wer hat als nächstes Geburtstag?") == "Als Nächstes hat Ben Geburtstag, morgen. Ben wird 46."
    assert say("Wie alt ist Ben?") == "Ben ist 45 und wird am vierundzwanzigsten Dezember 46."
    assert "niemand" in say("Wer hat heute Geburtstag?")
    house.skills.now = lambda: NOW + timedelta(days=1)
    assert say("Guten Morgen").endswith("Heute hat Ben Geburtstag.")


def test_things_numbers_and_dates_from_the_notes(home):
    house, area, _, say = home
    say("Merk dir, der Ersatzschlüssel liegt in der Kommode")
    say("Merk dir, dass die Gästekarte im Flurschrank ist")
    say("Merk dir, die Nummer vom Hausmeister ist 0171 2345678")
    say("Merk dir, der Urlaub beginnt am 3. Juli")
    assert say("Wo liegt der Ersatzschlüssel?") == "Der Ersatzschlüssel liegt in der Kommode."
    assert say("Wo ist die Gästekarte?") == "Sie haben mir gesagt, dass die Gästekarte im Flurschrank ist."
    assert say("Wie ist die Nummer vom Hausmeister?").endswith("0, 1, 7, 1, 2, 3, 4, 5, 6, 7, 8.")
    assert "192 Tage" in say("Wie viele Tage bis zum Urlaub?")
    # The chest is where the key is. That says nothing about where the chest is.
    assert ask(house, area, "Wo ist die Kommode?") is None
    say("Merk dir, der Ersatzschlüssel für das Rad liegt in der Garage")
    assert ask(house, area, "Wo liegt der Ersatzschlüssel?") is None  # Two notes fit, so nothing is claimed.


def test_a_personal_note_is_only_read_to_its_owner(dry_house):
    house, area, _ = dry_house
    anna, ben = (house.people.create(name, "sir", "")["id"] for name in ("Anna", "Ben"))
    house.people.append_note(anna, "Mein Koffer steht im Keller")
    assert "Keller" in ask(house, area, "Wo steht mein Koffer?", person=anna)
    assert ask(house, area, "Wo steht mein Koffer?", person=ben) is None


# ------------------------------------------------------------ himself, scenes
def test_state_of_the_microphones_and_the_last_error(home):
    from types import SimpleNamespace

    house, _, _, say = home
    house.mics.mics = {"a": SimpleNamespace(label="Küche", connected=True), "b": SimpleNamespace(label="Bad", connected=False)}
    assert say("Welche Mikrofone sind online?") == "1 von 2 ist verbunden. Es fehlt Bad."
    assert "kein Fehler" in say("Was war der letzte Fehler?")
    house.events.log("voice", "„Wie heißt der Fehler“", "")  # What people said is no error report.
    assert "kein Fehler" in say("Was war der letzte Fehler?")
    house.events.log("loxone", "Verbindung zum Miniserver getrennt", "")
    assert "Verbindung zum Miniserver getrennt" in say("Was war der letzte Fehler?")
    house.mics.mics = {}


def test_good_night_stays_an_order_where_a_scene_has_that_name(home, monkeypatch):
    house, area, _, _ = home
    assert ask(house, area, "Gute Nacht")
    monkeypatch.setattr("jarvis.brain.skills.quick.targets", lambda *a, **k: ([object()], None))
    assert ask(house, area, "Gute Nacht") is None


def test_a_broken_skill_never_stops_an_order(home, monkeypatch):
    house, _, sent, say = home
    monkeypatch.setattr("jarvis.brain.skills.calc.answer", lambda *a: 1 / 0)
    say("Licht im Bad an")
    assert sent


def test_only_german_and_only_short(home):
    house, area, _, _ = home
    assert asyncio.run(house.skills.handle(Turn(area=area, lang="en", text="2 plus 2"))) is None
    assert ask(house, area, "1 plus " * 100 + "1") is None


def test_small_talk_does_not_repeat_itself(home):
    _, _, _, say = home
    jokes = [say("Erzähl mir einen Witz") for _ in range(8)]
    assert len(set(jokes)) == 8


@pytest.mark.parametrize("cases", ["routing_skills.tsv"])
def test_routing_of_the_skills(cases):
    from benchmarks.routing_eval import evaluate, load, summary

    outcomes = evaluate(load(Path(__file__).parent / cases))
    result = summary(outcomes)
    assert not [f"{o.text}: {o.why} ({o.reply})" for o in outcomes if not o.ok]
    assert result["falsch_geschaltet"] == 0


@pytest.mark.parametrize("sentence, needle", [("Was ist siebzehnmal dreiundzwanzig", "391"), ("Dreimal vier", "12")])
def test_a_factor_written_in_one_word(dry_house, sentence, needle):
    house, area, sent = dry_house
    reply, _ = asyncio.run(house.coordinator.handle_text(AreaSession(area.id), area, sentence, "de", None))
    assert needle in reply and sent == []
