"""Example sentences for the page "Was kann ich sagen?", grouped by topic.

Written so that they fit the house they are shown in: {light}, {shading} and {climate} become a room that has such a
device, and a topic the house cannot do is left out. A test sends every sentence through the recognition of commands.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .brain import saying

if TYPE_CHECKING:
    from .house import House


@dataclass(frozen=True)
class Topic:
    title: str
    hint: str
    sentences: tuple[str, ...]
    need: str = ""  # Kind of device without which the topic makes no sense.
    gemini: bool = False


TOPICS = (
    Topic("Licht", "Ohne Raum gilt der Bereich, in dem gesprochen wird.", (
        "Mach das Licht {light} an",
        "Licht aus",
        "Dimm das Licht {light} auf 30 Prozent",
        "Etwas heller",
        "Mach das Licht {light} in 20 Minuten aus",
        "Mach im ganzen Haus das Licht aus",
        "Alle Lichter außer im Flur aus",
        "Licht {light} halb so hell",
        "Mach es gemütlich",
        "Dimm das Licht {light} in zehn Minuten langsam aus",
    ), "light"),
    Topic("Rollos und Beschattung", "", (
        "Rollos {shading} runter",
        "Fahr die Rollos {shading} auf 50 Prozent",
        "Alle Rollos im ganzen Haus hoch",
        "Rollo {shading} einen Spalt auf",
        "Mach {shading} Schatten",
        "Welche Rollos sind unten?",
    ), "shading"),
    Topic("Heizung", "", (
        "Wie warm ist es {climate}?",
        "Stell die Heizung {climate} auf 21 Grad",
        "Mach es {climate} ein Grad wärmer",
        "Heizung {climate} für eine Stunde auf 24 Grad",
        "Alle Heizungen auf 18 Grad",
        "Welcher Raum ist am wärmsten?",
    ), "climate"),
    Topic("Fragen zum Haus", "Beantwortet Jarvis aus den Werten des Miniservers und dem Verlauf der letzten 14 Tage.", (
        "Ist alles zu und aus?",
        "Statusbericht",
        "Was steht heute an?",
        "Welche Fenster sind offen?",
        "Wie warm ist es draußen?",
    )),
    Topic("Tore", "Tore, Schlösser und Alarm bewegt Jarvis nur nach einem gesprochenen Ja.", (
        "Öffne das Garagentor",
        "Ist das Garagentor zu?",
        "Wann wurde das Garagentor zuletzt geöffnet?",
        "Sag mir Bescheid, wenn das Garagentor länger als zehn Minuten offen ist",
    ), "gate"),
    Topic("Gehen, Schlafen, Heimkommen", "Jarvis nennt, was noch offen oder an ist, und schaltet erst nach einem Ja.", (
        "Ich gehe zur Arbeit",
        "Ich gehe schlafen",
        "Wir fahren in den Urlaub",
        "Ich bin wieder da",
    ), "light"),
    Topic("Musik", "In der Audio-Zone des Bereichs.", (
        "Musik an",
        "Mach die Musik leiser",
        "Lautstärke auf 20 Prozent",
        "Nächstes Lied",
        "Musik aus",
    ), "music"),
    Topic("Timer und Erinnerungen", "", (
        "Stell einen Timer auf zehn Minuten",
        "Wie lange läuft der Timer noch?",
        "Lösch den Timer",
        "Erinnere mich morgen um 8 Uhr an den Zahnarzt",
        "Weck mich morgen um 6:30 Uhr",
        "Nudel-Timer acht Minuten",
        "Verschieb den Wecker auf acht",
        "Welche Erinnerungen habe ich?",
    )),
    Topic("Abläufe", "Eingerichtete Abläufe stehen auf der Seite „Abläufe“ und lassen sich dort anhalten oder löschen.", (
        "Mach werktags um 6:30 Uhr das Licht {light} an",
        "Mach jeden Tag eine halbe Stunde vor Sonnenuntergang das Licht {light} an",
        "Welche Abläufe gibt es?",
    ), "light"),
    Topic("Listen und Notizen", "", (
        "Setz Milch und Brot auf die Einkaufsliste",
        "Was steht auf der Einkaufsliste?",
        "Streich Milch von der Einkaufsliste",
        "Merk dir, dass die Tonne donnerstags kommt",
        "Was hast du dir gemerkt?",
        "Merk dir, Anna hat am 3. Mai Geburtstag",
    )),
    Topic("Durchsagen", "", (
        "Sag im ganzen Haus: Das Essen ist fertig",
        "Ruf alle zum Essen",
    ), "music"),
    Topic("Rechnen und Umrechnen", "Beantwortet Jarvis selbst, ohne Internet.", (
        "Was ist 17 mal 23?",
        "100 Euro plus 19 Prozent",
        "Wie viel sind 5 Meilen in Kilometern?",
        "Rechne 300 Gramm Mehl von 4 auf 6 Personen um",
    )),
    Topic("Kalender und Uhrzeit", "Beantwortet Jarvis selbst, ohne Internet.", (
        "Wie viele Tage noch bis Weihnachten?",
        "Wann ist Ostern 2027?",
        "Ist morgen Feiertag?",
        "Welche Kalenderwoche haben wir?",
        "Wie spät ist es in New York?",
        "Wann ist Vollmond?",
    )),
    Topic("Küche und Spiele", "", (
        "Wie lange muss ein weiches Ei kochen?",
        "Starte die Stoppuhr",
        "Wirf eine Münze",
        "Neues Spiel mit Anna und Ben",
        "Erzähl mir einen Witz",
    )),
    Topic("Zwischendurch", "", (
        "Mach das rückgängig",
        "Wie spät ist es?",
        "Welcher Tag ist heute?",
    )),
    Topic("Offene Fragen", "Was kein Hausbefehl ist, beantwortet Gemini. Dafür braucht Jarvis einen Schlüssel auf der KI-Seite.", (
        "Wie wird das Wetter morgen?",
        "Was koche ich aus Kartoffeln und Lauch?",
        "Wie hoch ist der Eiffelturm?",
        "Erzähl mir eine Gute-Nacht-Geschichte für Kinder",
    ), gemini=True),
)
# For a house that is not connected yet.
FALLBACK_ROOM = {"light": "Wohnzimmer", "shading": "Wohnzimmer", "climate": "Bad"}


def for_house(house: "House") -> list[dict[str, Any]]:
    entries = house.catalog.entries(only_allowed=True)
    kinds = {entry.group for entry in entries}
    if any(area.zone_uuid for area in house.areas.list()):
        kinds.add("music")
    # Rooms of the Bereiche first: those are the names people use.
    own = {room for area in house.areas.list() for room in area.rooms}
    rooms: dict[str, str] = {}
    for kind, spare in FALLBACK_ROOM.items():
        known = sorted({e.room for e in entries if e.group == kind and e.room}, key=lambda room: (room not in own, room))
        rooms[kind] = saying.room_phrase(known[0] if known else spare)
    return [
        {"title": topic.title, "hint": topic.hint, "gemini": topic.gemini, "sentences": [s.format(**rooms) for s in topic.sentences]}
        for topic in TOPICS if not kinds or not topic.need or topic.need in kinds
    ]
