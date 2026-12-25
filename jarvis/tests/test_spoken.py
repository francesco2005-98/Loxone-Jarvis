"""What Jarvis writes and what the voice gets to read. The left side is what the voice said wrongly before."""

import time

import pytest

from jarvis.audio.pronounce import pronounce
from jarvis.audio.spoken import addresses, spoken

TABLE = """
Es sind 22,5 Grad.|Es sind 22,5 Grad.
Es sind 22.5 Grad.|Es sind 22,5 Grad.
Es sind 21.4°C.|Es sind 21,4 Grad.
Grad: 21,0 °C.|Grad: 21 Grad.
Es sind -5 °C.|Es sind minus 5 Grad.
Es sind −5 Grad.|Es sind minus 5 Grad.
Minimal -3,5 °C heute Nacht.|Minimal minus 3,5 Grad heute Nacht.
-2 bis 3 Grad|minus 2 bis 3 Grad
0 bis -3 °C|0 bis minus 3 Grad
-5 – -2 °C|minus 5 bis minus 2 Grad
20°-22°|20 Grad bis 22 Grad
Draußen - 5 Lampen an.|Draußen - 5 Lampen an.
Um 8:05 Uhr.|Um 8 Uhr 5.
Um 07:00 Uhr.|Um 7 Uhr.
Um 1:00 Uhr.|Um ein Uhr.
Um 0:15.|Um 0 Uhr 15.
Um 16.30 Uhr.|Um 16 Uhr 30.
Um 16.30.|Um 16 Uhr 30.
Von 10-12 Uhr.|Von 10 bis 12 Uhr.
Von 10–12 Uhr.|Von 10 bis 12 Uhr.
Von 8:00-12:30 Uhr offen|Von 8 Uhr bis 12 Uhr 30 offen
Mo.-Fr. von 8-18 Uhr, Sa. 9-13 Uhr|Montag bis Freitag von 8 bis 18 Uhr, Samstag 9 bis 13 Uhr
2:1 für Bayern|2 zu 1 für Bayern
12:30:15|12:30:15
Heute ist Mittwoch, der 23.12.2026.|Heute ist Mittwoch, der dreiundzwanzigste Dezember 2026.
Am 24.12. kommt Besuch.|Am vierundzwanzigsten Dezember kommt Besuch.
Am Donnerstag, dem 24.12., kommt Besuch.|Am Donnerstag, dem vierundzwanzigsten Dezember, kommt Besuch.
Donnerstag, 24.12.: Müllabfuhr|Donnerstag, vierundzwanzigster Dezember: Müllabfuhr
Es ist der 1.1.|Es ist der erste Januar.
Am 24.12. Das Licht ist an.|Am vierundzwanzigsten Dezember. Das Licht ist an.
Am 2026-12-24 ist Heiligabend.|Am vierundzwanzigsten Dezember 2026 ist Heiligabend.
Am 3. Oktober ist Feiertag.|Am dritten Oktober ist Feiertag.
Es sind 22. Das Licht ist an.|Es sind 22. Das Licht ist an.
Der 2. Timer läuft noch 1 Minute.|Der zweite Timer läuft noch eine Minute.
In 1 Stunde.|In einer Stunde.
Noch 21 Minuten.|Noch 21 Minuten.
in der 2. Etage und die 3. Etage|in der zweiten Etage und die dritte Etage
Licht im 1. OG ist an.|Licht im ersten Obergeschoss ist an.
Licht EG ist an.|Licht Erdgeschoss ist an.
Im Jahr 1995 und 2026.|Im Jahr neunzehnhundert 95 und 2026.
Etwa 384.000 Kilometer.|Etwa 384.000 Kilometer.
Es sind 1.234,56 €.|Es sind 1.234 Euro 56.
0,99 € oder 12,50 Euro oder 1,00 €|99 Cent oder 12 Euro 50 oder ein Euro
Strom kostet 32 ct/kWh.|Strom kostet 32 Cent pro Kilowattstunde.
1,8 kW Leistung, heute 12,3 kWh.|1,8 Kilowatt Leistung, heute 12,3 Kilowattstunden.
Der Verbrauch in kWh|Der Verbrauch in Kilowattstunden
Wind 25 km/h, 3 mm Regen, 1013 hPa|Wind 25 Kilometer pro Stunde, 3 Millimeter Regen, 1013 Hektopascal
120 m² und 5 m³|120 Quadratmeter und 5 Kubikmeter
Dauert 5 Min.|Dauert 5 Minuten.
Lichtfarbe 2700 K, 4K Fernseher|Lichtfarbe 2700 Kelvin, 4K Fernseher
3 Mio. Euro|3 Millionen Euro
55 % Luftfeuchtigkeit, 5-10%|55 % Luftfeuchtigkeit, 5 bis 10%
z. B. morgen, d. h. ca. 5 Tage|zum Beispiel morgen, das heißt zirka 5 Tage
Bad, Küche usw.|Bad, Küche und so weiter.
Alles inkl. MwSt.|Alles inklusive Mehrwertsteuer.
max. 30 Grad, min. 5 Grad|maximal 30 Grad, minimal 5 Grad
Dr. Meier, Hauptstr. 12, Nr. 5|Doktor Meier, Hauptstraße 12, Nummer 5
3x täglich, 1x nachts|3 mal täglich, einmal nachts
**Wichtig**: *ja* 😀|Wichtig: ja 
IP 192.168.1.40, Version 3.12|IP 192.168.1.40, Version 3.12
Tel. 0171-2345|Telefon 0171-2345
Rollo Süd-West 3, Zimmer 1 Licht|Rollo Süd-West 3, Zimmer 1 Licht
1. FC Köln|1. FC Köln
Heute ist Mittwoch, der 23. Dezember.|Heute ist Mittwoch, der dreiundzwanzigste Dezember.
bis zum 23. Dezember|bis zum dreiundzwanzigsten Dezember
vom 23. bis 27. Dezember|vom dreiundzwanzigsten bis siebenundzwanzigsten Dezember
vom 23. Dezember bis 6. Januar|vom dreiundzwanzigsten Dezember bis sechsten Januar
zwischen dem 3. und 5. Mai|zwischen dem dritten und fünften Mai
am 3., 4. und 5. Mai|am dritten, vierten und fünften Mai
am 23.12. und 24.12. frei|am dreiundzwanzigsten Dezember und vierundzwanzigsten Dezember frei
der 3. und der 4. Advent|der dritte und der vierte Advent
des 23. Dezembers|des dreiundzwanzigsten Dezembers
am Mittwoch, 23. Dezember, um 1 Uhr|am Mittwoch, dreiundzwanzigsten Dezember, um ein Uhr
Es ist 1 Uhr 30, nicht 21 Uhr.|Es ist ein Uhr 30, nicht 21 Uhr.
gestern um 8 Uhr 05|gestern um 8 Uhr 5
am 3. Mai 1987 und seit 1950|am dritten Mai neunzehnhundert 87 und seit neunzehnhundert 50
Er wurde 1879 in Ulm geboren.|Er wurde achtzehnhundert 79 in Ulm geboren.
Von 1914 bis 1918 war Krieg.|Von neunzehnhundert 14 bis neunzehnhundert 18 war Krieg.
Das kostet 1987 Euro, seit 1200 Stunden.|Das kostet 1987 Euro, seit 1200 Stunden.
Von 1200 bis 1500 Watt, Zähler 1500.|Von 1200 bis 1500 Watt, Zähler 1500.
am dreiundzwanzigsten Dezember neunzehnhundertsiebenundachtzig um ein Uhr|am dreiundzwanzigsten Dezember neunzehnhundertsiebenundachtzig um ein Uhr
"""


@pytest.mark.parametrize("written,said", [line.split("|") for line in TABLE.strip("\n").splitlines()])
def test_written_text_is_said_in_words(written, said):
    assert spoken(written) == said
    assert spoken(said).strip() == said.strip(), "said text stays as it is"


def test_device_names_and_english_answers():
    assert pronounce("Deckenspots und Spots", "de") == "Decken-[[spˈɒts]] und [[spˈɒts]]"
    assert "[[maɾkˈiːzə]]" in pronounce("Die Markise ist eingefahren.", "de")
    assert "[[bˈiːmɐ]]" in pronounce("Beamer", "de")
    assert pronounce("It is -5 °C at 8:05.", "en") == "It is -5 °C at 8:05."
    assert pronounce("Der Sir kommt um 8:05 Uhr.", "de") == "Der [[sˈɜː]] kommt um 8 Uhr 5."


def test_long_and_hostile_text_does_not_hold_the_voice_up():
    for text in ("1." * 4000, "9" * 8000, "a-" * 4000, "- " * 4000, "1:2" * 3000, "z. B. " * 1500, "1. und " * 1500, "1950 und " * 1000, "bis 3. Mai " * 600, " der" * 3000 + " 1.1."):
        started = time.perf_counter()
        spoken(text)
        assert time.perf_counter() - started < 0.5, text[:10]


def test_the_dates_and_times_of_local_answers_are_said_properly():
    from datetime import datetime

    from jarvis.agenda import date_text
    from jarvis.brain.household import past_text

    now = datetime(2026, 12, 1, 12, 0)
    assert spoken(date_text(datetime(2026, 12, 23, 1, 0), now)) == "am dreiundzwanzigsten Dezember um ein Uhr"
    assert spoken(past_text(datetime(2026, 11, 3, 8, 5).timestamp(), now)) == "am dritten November um 8 Uhr 5"


@pytest.mark.parametrize("written, said", [
    ("Ludwig XIV. regierte lange.", "Ludwig der Vierzehnte regierte lange."),
    ("Das war unter Ludwig XIV.", "Das war unter Ludwig dem Vierzehnten."),
    ("Papst Johannes Paul II. kam aus Polen. Er war beliebt.", "Papst Johannes Paul der Zweite kam aus Polen. Er war beliebt."),
    ("Elisabeth II. war Königin.", "Elisabeth die Zweite war Königin."),
    ("Der I. und der II. Weltkrieg", "Der erste und der zweite Weltkrieg"),
    ("Vitamin C. Teil II. Das System V. Es läuft.", "Vitamin C. Teil II. Das System V. Es läuft."),
    ("Er starb 1916.", "Er starb neunzehnhundert 16."),
    ("Das kostet 1250.", "Das kostet 1250."),
    ("Es sind ca. 3 1/2 Stunden.", "Es sind zirka dreieinhalb Stunden."),
    ("1/2 TL Salz, 3/4 Liter Milch, 2 EL Öl", "einen halben Teelöffel Salz, drei Viertel Liter Milch, 2 Esslöffel Öl"),
    ("In 1/2 Stunde, ½ Kilo, 2½ Liter, ¼ davon", "In einer halben Stunde, ein halbes Kilo, zweieinhalb Liter, ein Viertel davon"),
    ("Das dauert von jetzt an nach 1/2 Stunde", "Das dauert von jetzt an nach einer halben Stunde"),
    ("Licht 1/2 ist an.", "Licht 1/2 ist an."),
    ("100 - 58 = 42", "100 minus 58 ist gleich 42"),
    ("3 + 4 = 7, das sind +2 kW.", "3 plus 4 ist gleich 7, das sind plus 2 Kilowatt."),
    ("Der Wind kommt aus NW.", "Der Wind kommt aus Nordwest."),
    ("5 l/100 km", "5 Liter auf hundert Kilometer"),
    ("Am 2. und 3. Jänner", "Am zweiten und dritten Jänner"),
])
def test_what_the_recogniser_heard_wrongly_from_the_voices(written, said):
    assert spoken(written) == said


@pytest.mark.parametrize("written, said", [
    ("Mehr auf www.orf.at/wetter.", "Mehr auf orf Punkt at."),
    ("Siehe https://de.wikipedia.org/wiki/Wien_(Stadt).", "Siehe de Punkt wikipedia Punkt org."),
    ("An max.muster@firma.at schreiben", "An max Punkt muster ät firma Punkt at schreiben"),
    ("Unter http://192.168.1.77:8510 oder 10.0.0.1.", "Unter 192 Punkt 168 Punkt 1 Punkt 77 Port 8510 oder 10 Punkt 0 Punkt 0 Punkt 1."),
    ("Rufen Sie +43 664 12345 an.", "Rufen Sie plus 4 3, 6 6 4, 1 2 3 4 5 an."),
    ("Zimmer 007, 1.024 Lux, am 03.12.2026, 0,5 Grad", "Zimmer 007, 1.024 Lux, am 03.12.2026, 0,5 Grad"),
])
def test_addresses_and_telephone_numbers(written, said):
    assert addresses(written) == said


def test_hostile_addresses_do_not_hold_the_voice_up():
    for text in ("a." * 4000, "a@" * 4000, "www." * 2000, "0664 " * 1600, "Franz " * 1500, "I. " * 2700, "von Kaiser " * 700):
        started = time.perf_counter()
        spoken(addresses(text))
        assert time.perf_counter() - started < 0.5, text[:10]
