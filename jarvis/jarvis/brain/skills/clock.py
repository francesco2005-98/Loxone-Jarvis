"""What time it is elsewhere, from the time zone data of the system (or the tzdata package in requirements.txt).

Only places of this list are answered. Any other place goes on to Gemini rather than being guessed.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ...agenda import DAYS
from .words import clock_text, count, upper

# spoken names -> zone, the first name is said back. "auf Hawaii" and "in der Türkei" bring their own preposition.
_PLACES: dict[str, str] = {
    # Europe
    "Berlin|München|Hamburg|Köln|Frankfurt|Deutschland": "Europe/Berlin", "London|Großbritannien|England|Schottland|Edinburgh|Manchester|Wales": "Europe/London",
    "Dublin|Irland": "Europe/Dublin", "Lissabon|Portugal|Porto": "Europe/Lisbon", "Madrid|Spanien|Barcelona|Sevilla|Valencia": "Europe/Madrid",
    "auf Mallorca|auf Ibiza": "Europe/Madrid", "auf Teneriffa|auf den Kanaren|auf Gran Canaria|auf Fuerteventura|auf Lanzarote|auf den Kanarischen Inseln": "Atlantic/Canary",
    "auf Madeira": "Atlantic/Madeira", "auf den Azoren": "Atlantic/Azores",
    "Paris|Frankreich|Lyon|Marseille|Nizza|Straßburg": "Europe/Paris", "Brüssel|Belgien": "Europe/Brussels", "Amsterdam|Holland|in den Niederlanden|Rotterdam": "Europe/Amsterdam",
    "Luxemburg": "Europe/Luxembourg", "Zürich|in der Schweiz|Bern|Genf|Basel": "Europe/Zurich", "Wien|Österreich|Salzburg|Graz|Innsbruck": "Europe/Vienna",
    "Rom|Italien|Mailand|Venedig|Neapel|Florenz|auf Sizilien|auf Sardinien|Südtirol": "Europe/Rome", "auf Malta|Malta": "Europe/Malta",
    "Athen|Griechenland|auf Kreta|auf Rhodos|auf Korfu": "Europe/Athens", "auf Zypern|Zypern": "Asia/Nicosia",
    "Istanbul|in der Türkei|Ankara|Antalya|Izmir": "Europe/Istanbul", "Kopenhagen|Dänemark": "Europe/Copenhagen", "Oslo|Norwegen": "Europe/Oslo",
    "Stockholm|Schweden": "Europe/Stockholm", "Helsinki|Finnland": "Europe/Helsinki", "Reykjavik|auf Island|Island": "Atlantic/Reykjavik",
    "Warschau|Polen|Krakau|Danzig|Breslau": "Europe/Warsaw", "Prag|Tschechien": "Europe/Prague", "Bratislava|in der Slowakei": "Europe/Bratislava",
    "Budapest|Ungarn": "Europe/Budapest", "Bukarest|Rumänien": "Europe/Bucharest", "Sofia|Bulgarien": "Europe/Sofia",
    "Zagreb|Kroatien|Split|Dubrovnik": "Europe/Zagreb", "Ljubljana|Slowenien": "Europe/Ljubljana", "Belgrad|Serbien": "Europe/Belgrade",
    "Sarajevo|Bosnien": "Europe/Sarajevo", "Tirana|Albanien": "Europe/Tirane", "Tallinn|Estland": "Europe/Tallinn", "Riga|Lettland": "Europe/Riga",
    "Vilnius|Litauen": "Europe/Vilnius", "Kiew|in der Ukraine": "Europe/Kyiv", "Moskau|Sankt Petersburg": "Europe/Moscow", "Minsk|Belarus": "Europe/Minsk",
    # Africa and the Near East
    "Kairo|Ägypten|Hurghada": "Africa/Cairo", "Marrakesch|Marokko|Casablanca": "Africa/Casablanca", "Tunis|Tunesien": "Africa/Tunis", "Algier|Algerien": "Africa/Algiers",
    "Kapstadt|Südafrika|Johannesburg": "Africa/Johannesburg", "Nairobi|Kenia": "Africa/Nairobi", "Lagos|Nigeria": "Africa/Lagos", "Windhoek|Namibia": "Africa/Windhoek",
    "auf Sansibar|Tansania": "Africa/Dar_es_Salaam", "auf Mauritius": "Indian/Mauritius", "auf den Seychellen": "Indian/Mahe", "auf den Kapverden": "Atlantic/Cape_Verde",
    "Accra|Ghana": "Africa/Accra", "Addis Abeba|Äthiopien": "Africa/Addis_Ababa",
    "Jerusalem|Israel|Tel Aviv": "Asia/Jerusalem", "Beirut|im Libanon|Libanon": "Asia/Beirut", "Amman|Jordanien": "Asia/Amman", "Dubai|Abu Dhabi|in den Emiraten": "Asia/Dubai",
    "Doha|Katar": "Asia/Qatar", "Riad|Saudi Arabien|Saudi-Arabien": "Asia/Riyadh", "Teheran|im Iran|Iran": "Asia/Tehran", "Bagdad|im Irak|Irak": "Asia/Baghdad",
    # Asia
    "Delhi|Neu Delhi|Neu-Delhi|Indien|Mumbai|Bangalore|Kalkutta|Goa": "Asia/Kolkata", "Colombo|Sri Lanka|auf Sri Lanka": "Asia/Colombo", "Kathmandu|Nepal": "Asia/Kathmandu",
    "auf den Malediven": "Indian/Maldives", "Karatschi|Pakistan|Islamabad": "Asia/Karachi", "Kabul|Afghanistan": "Asia/Kabul", "Dhaka|Bangladesch": "Asia/Dhaka",
    "Bangkok|Thailand|auf Phuket|Phuket|auf Koh Samui": "Asia/Bangkok", "Hanoi|Vietnam|Saigon|Ho Chi Minh Stadt|Ho-Chi-Minh-Stadt": "Asia/Ho_Chi_Minh",
    "Phnom Penh|Kambodscha": "Asia/Phnom_Penh", "Kuala Lumpur|Malaysia": "Asia/Kuala_Lumpur", "Singapur": "Asia/Singapore", "Jakarta|auf Java": "Asia/Jakarta",
    "auf Bali|Bali": "Asia/Makassar", "Manila|auf den Philippinen": "Asia/Manila", "Peking|China|Shanghai|Schanghai|Shenzhen": "Asia/Shanghai", "Hongkong": "Asia/Hong_Kong",
    "Taipeh|Taiwan": "Asia/Taipei", "Seoul|Südkorea|Korea": "Asia/Seoul", "Tokio|Tokyo|Japan|Osaka|Kyoto": "Asia/Tokyo", "Taschkent|Usbekistan": "Asia/Tashkent",
    "Tiflis|Georgien": "Asia/Tbilisi", "Eriwan|Armenien": "Asia/Yerevan", "Baku|Aserbaidschan": "Asia/Baku", "Ulan Bator|in der Mongolei": "Asia/Ulaanbaatar",
    # Oceania
    "Sydney|Melbourne|Canberra": "Australia/Sydney", "Brisbane": "Australia/Brisbane", "Perth": "Australia/Perth", "Adelaide": "Australia/Adelaide", "Darwin": "Australia/Darwin",
    "Auckland|Neuseeland|Wellington": "Pacific/Auckland", "auf Fidschi|auf den Fidschis": "Pacific/Fiji", "auf Tahiti": "Pacific/Tahiti", "auf Samoa": "Pacific/Apia",
    # America
    "New York|New York City|Washington|Boston|Miami|Philadelphia|Florida|Orlando|Atlanta": "America/New_York", "Detroit": "America/Detroit",
    "Chicago|Dallas|Houston|New Orleans|Texas|Austin": "America/Chicago", "Denver|Colorado": "America/Denver", "Phoenix|Arizona": "America/Phoenix",
    "Los Angeles|San Francisco|Las Vegas|Kalifornien|Seattle|San Diego|Hollywood|im Silicon Valley": "America/Los_Angeles", "Anchorage|Alaska": "America/Anchorage",
    "auf Hawaii|Hawaii|Honolulu": "Pacific/Honolulu", "Toronto|Montreal|Ottawa": "America/Toronto", "Vancouver": "America/Vancouver", "Calgary": "America/Edmonton",
    "Mexiko Stadt|Mexiko-Stadt|Mexico City": "America/Mexico_City", "Cancun|Cancún": "America/Cancun", "Havanna|auf Kuba|Kuba": "America/Havana",
    "in der Dominikanischen Republik|Punta Cana": "America/Santo_Domingo", "auf Jamaika|Jamaika": "America/Jamaica", "Panama": "America/Panama", "Costa Rica": "America/Costa_Rica",
    "Bogota|Bogotá|Kolumbien": "America/Bogota", "Lima|Peru": "America/Lima", "Quito": "America/Guayaquil", "Caracas|Venezuela": "America/Caracas", "La Paz|Bolivien": "America/La_Paz",
    "Rio de Janeiro|Rio|Sao Paulo|São Paulo|Brasilia": "America/Sao_Paulo", "Buenos Aires|Argentinien": "America/Argentina/Buenos_Aires", "Santiago de Chile": "America/Santiago",
    "Montevideo|Uruguay": "America/Montevideo",
}
# Countries with more than one time: two well known places stand for them.
_WIDE = {
    "in den usa": ("In den USA gelten mehrere Zeiten", "new york", "los angeles"), "in amerika": ("In den USA gelten mehrere Zeiten", "new york", "los angeles"),
    "in den vereinigten staaten": ("In den USA gelten mehrere Zeiten", "new york", "los angeles"), "in kanada": ("In Kanada gelten mehrere Zeiten", "toronto", "vancouver"),
    "in australien": ("In Australien gelten mehrere Zeiten", "sydney", "perth"), "in brasilien": None, "in russland": None, "in indonesien": ("In Indonesien gelten mehrere Zeiten", "jakarta", "bali"),
    "in mexiko": ("In Mexiko gelten mehrere Zeiten", "mexiko stadt", "cancun"),
}


def _index() -> dict[str, tuple[str, str]]:
    """ "in new york" -> ("in New York", zone). The bare name works too, for "Uhrzeit New York"."""
    found: dict[str, tuple[str, str]] = {}
    for names, zone in _PLACES.items():
        for name in names.split("|"):
            phrase = name if re.match(r"(?:auf|in|im) ", name) else f"in {name}"
            bare = re.sub(r"^(?:auf|in|im)(?: den| der)? ", "", phrase)
            for spoken in (phrase, bare, *(f"{lead} {bare}" for lead in ("in", "auf"))):
                found.setdefault(spoken.lower(), (phrase, zone))
    return found


_WHERE = _index()
_PLACE = r"(?P<where>(?:in |auf |im )[a-zäöüßéáãú\- ]{2,40}?)"
_ASK = tuple(re.compile(p) for p in (
    rf"(?:wie spät|wie ?viel uhr|welche uhrzeit)(?: ist es| haben (?:wir es|die es|sie es|die|sie)| haben wir| ist| hat man)?(?: in diesem moment| so)? {_PLACE}",
    rf"(?:wie spät|wie ?viel uhr|welche uhrzeit) es {_PLACE} ist",
    rf"(?:was ist|wie ist) die (?:uhrzeit|zeit|ortszeit) {_PLACE}|(?:die )?(?:uhrzeit|ortszeit) (?P<where2>[a-zäöüßéáãú\- ]{{3,40}})",
    rf"(?:und )?wie spät {_PLACE}",
    rf"(?:ist es|schlafen (?:sie|die)) {_PLACE} (?:schon |noch )?(?P<state>nacht|tag|dunkel|hell|morgen)",
))
_THEN = re.compile(rf"(?:wie spät|wie ?viel uhr) ist es {_PLACE} wenn es (?:hier|bei uns|in deutschland) (?P<h>\d{{1,2}})(?::(?P<m>\d\d))? uhr(?: (?P<m2>\d\d?))? ist")
_GAP = re.compile(rf"(?:(?:wie viele stunden|wie groß|wie viel|welche[rn]?) (?:ist |beträgt )?(?:der |die )?zeit(?:unterschied|verschiebung|differenz)(?: ist| haben wir| gibt es| beträgt)?|wie viele stunden zeitunterschied (?:sind es|haben wir|gibt es)|zeitunterschied) (?:zu |nach |mit |zwischen (?:hier|uns|deutschland) und )?(?:den |der )?(?P<bare>[a-zäöüß\- ]{{3,40}})")
_FOLLOW = re.compile(rf"(?:und |und wie spät ist es )(?P<where>(?:in |auf |im )[a-zäöüßéáãú\- ]{{2,40}})")


def find(spoken: str) -> tuple[str, str] | None:
    return _WHERE.get(re.sub(r"^(?:in der stadt|in) (?=in |auf )", "", spoken.strip()))


def _there(where: tuple[str, str], now: datetime) -> str:
    """ "in Tokio ist es 3 Uhr 15, dort ist schon Donnerstag"."""
    phrase, zone = where
    at = now.astimezone(ZoneInfo(zone))
    days = (at.date() - now.date()).days
    other = "" if not days else f", dort ist {'schon' if days > 0 else 'noch'} {DAYS[at.weekday()]}"
    return f"{phrase} ist es {clock_text(at)}{other}"


def _wide(spoken: str, now: datetime) -> str | None:
    found = _WIDE.get(spoken.strip())
    if not found:
        return None
    lead, first, second = found
    return f"{lead}. {upper(_there(_WHERE[first], now))}, {_there(_WHERE[second], now)}."


def answer(text: str, now: datetime, *, goes_on: bool = False) -> str | None:
    """goes_on: the last question was about the time somewhere, so "und in Tokio" is one too."""
    if match := _THEN.fullmatch(text):
        where, hour, minute = find(match["where"]), int(match["h"]), int(match["m"] or match["m2"] or 0)
        if where is None or hour > 24 or minute > 59:
            return None
        here = now.replace(hour=hour % 24, minute=minute, second=0, microsecond=0)
        at = here.astimezone(ZoneInfo(where[1]))
        days = (at.date() - here.date()).days
        other = "" if not days else " am nächsten Tag" if days > 0 else " am Tag davor"
        return f"Dann ist es {where[0]} {clock_text(at)}{other}."
    if match := _GAP.fullmatch(text):
        where = find(match["bare"])
        if where is None:
            return None
        gap = now.astimezone(ZoneInfo(where[1])).utcoffset() - now.utcoffset()
        minutes = int(gap / timedelta(minutes=1))
        if not minutes:
            return f"Keiner. {upper(where[0])} ist es genauso spät wie hier."
        hours, rest = divmod(abs(minutes), 60)
        span = " und ".join(filter(None, [count(hours, "eine Stunde", "Stunden") if hours else "", count(rest, "eine Minute", "Minuten") if rest else ""]))
        return f"{upper(where[0])} ist es {span} {'später' if minutes > 0 else 'früher'} als hier."
    match = next((m for p in _ASK if (m := p.fullmatch(text))), None) or (_FOLLOW.fullmatch(text) if goes_on else None)
    if match is None:
        return None
    groups = match.groupdict()
    spoken = groups.get("where") or groups.get("where2") or ""
    if wide := _wide(spoken, now):
        return wide
    where = find(spoken)
    if where is None:
        return None
    return f"{upper(_there(where, now))}."
