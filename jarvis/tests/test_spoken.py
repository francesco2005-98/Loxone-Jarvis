"""What Jarvis writes and what the voice gets to read. The left side is what the voice said wrongly before."""

import time

import pytest

from jarvis.audio.pronounce import pronounce
from jarvis.audio.spoken import spoken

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
    for text in ("1." * 4000, "9" * 8000, "a-" * 4000, "- " * 4000, "1:2" * 3000, "z. B. " * 1500, " der" * 3000 + " 1.1."):
        started = time.perf_counter()
        spoken(text)
        assert time.perf_counter() - started < 0.5, text[:10]
