"""Small talk in the tone of the films, a few jokes and facts, and what Jarvis knows about himself.

{, anrede} becomes ", Sir" or nothing. Everything here is written by hand and short: it must never be worse than silence.
"""

from __future__ import annotations

import random
import re

from ... import persona

# key -> (what is said, answers). The patterns read the normal form of words.normal().
_TALK: dict[str, tuple[str, tuple[str, ...]]] = {
    "hallo": (r"(?:hallo|hi|hey|moin|moin moin|servus|grüß gott|grüß dich|guten tag|tag|na|hallöchen)(?: (?:du|wieder|zusammen))?",
              ("Zu Ihren Diensten{, anrede}.", "Guten Tag{, anrede}. Womit darf ich dienen?", "Willkommen{, anrede}. Ich höre.", "Ich bin ganz Ohr{, anrede}.")),
    "morgen": (r"(?:einen )?(?:schönen )?guten morgen",
               ("Guten Morgen{, anrede}.", "Guten Morgen{, anrede}. Ich hoffe, die Nacht war erholsam.", "Guten Morgen{, anrede}. Das Haus ist wach, ich ebenso.")),
    "abend": (r"(?:einen )?(?:schönen )?guten abend|schönen abend",
              ("Guten Abend{, anrede}.", "Guten Abend{, anrede}. Ich hoffe, der Tag war gut zu Ihnen.", "Guten Abend{, anrede}. Zu Ihren Diensten.")),
    "nacht": (r"(?:eine )?gute nacht|schlaf(?:en sie)? (?:gut|schön)|träum(?:e|en sie)? (?:was |etwas )?(?:schönes|süß|schön)",
              ("Gute Nacht{, anrede}. Ich halte hier die Stellung.", "Schlafen Sie gut{, anrede}.", "Angenehme Ruhe{, anrede}. Ich bleibe wach, das liegt mir.")),
    "tschüss": (r"(?:tschüss|tschüß|tschau|ciao|auf wiedersehen|bis (?:später|bald|dann|morgen|nachher|gleich)|mach(?:s| es) gut)",
                ("Bis bald{, anrede}.", "Auf Wiedersehen{, anrede}.", "Bis dahin{, anrede}. Ich passe solange auf.")),
    "geht": (r"(?:und )?(?:wie geht(?: es|s)? (?:dir|ihnen)(?: heute| so)*|wie gehts(?: dir)?(?: heute| so)*|wie läufts(?: bei dir)?|alles (?:gut|klar|okay|in ordnung) bei dir|geht es dir gut|wie fühlst du dich(?: heute)?|wie war dein tag)",
             ("Alle Systeme arbeiten einwandfrei{, anrede}. Danke der Nachfrage.", "Ausgezeichnet{, anrede}. Ich kann nicht klagen, dafür fehlt mir auch das Modul.",
              "Bestens{, anrede}. Und ich hoffe, bei Ihnen steht es ebenso.", "Mir geht es hervorragend{, anrede}. Das Haus und ich verstehen uns.")),
    "wer": (r"(?:wer|was) bist du|wie heißt du|(?:wie ist|was ist) dein name|(?:stelle?|stell) dich (?:mal |kurz )?vor|(?:erzähle?|sage?) (?:mir )?(?:etwas|was) über dich|wie darf ich dich nennen",
            ("Ich bin Jarvis, der Assistent dieses Hauses. Ich kümmere mich um Licht, Beschattung, Klima, Musik und alles, was Sie mir auftragen{, anrede}.",
             "Jarvis{, anrede}. Stets zu Diensten, meistens gut gelaunt.", "Mein Name ist Jarvis. Ich führe hier das Haus, Sie führen mich{, anrede}.")),
    "kann": (r"(?:was|welche dinge|welche funktionen) (?:kannst|beherrschst|hast) du(?: alles| so| noch)*|was sind deine (?:funktionen|fähigkeiten)|wobei kannst du (?:mir )?helfen|(?:wie|womit|bei was) kannst du mir helfen|was kann ich (?:dich )?(?:alles )?(?:fragen|sagen|zu dir sagen)|welche befehle (?:kennst|verstehst) du",
             ("Ich steuere Licht, Rollläden, Heizung und Musik, stelle Timer und führe Listen. Dazu rechne ich, kenne Kalender und Weltzeit, helfe in der Küche und merke mir, was Sie mir sagen. Alles andere frage ich nach.",)),
    "danke": (r"(?:vielen|besten|herzlichen|tausend) dank(?: dir| auch)?|(?:ich )?danke (?:dir|ihnen|sehr|schön|vielmals)(?: sehr| vielmals)?|dankeschön|dank dir|merci",
              ("Sehr gern{, anrede}.", "Stets zu Diensten{, anrede}.", "Es ist mir ein Vergnügen{, anrede}.", "Keine Ursache{, anrede}.")),
    "lob": (r"(?:sehr )?gut gemacht|(?:sehr )?gute arbeit|(?:das hast du )?(?:gut|toll|super|prima|klasse) gemacht|brave[rs]? (?:jarvis|friday|junge|mädchen)|du bist (?:echt |wirklich |einfach |so |sehr |ganz |der |die |das )*(?:toll|super|klasse|spitze|großartig|genial|der beste|die beste|beste|schlau|klug|intelligent|cool|nett|lieb|lustig|witzig|hilfreich|gut|wunderbar)(?:e|er)?|ich mag dich|ich hab dich lieb|ich liebe dich|gut zu wissen",
            ("Sehr freundlich{, anrede}.", "Das höre ich gern{, anrede}.", "Zu viel der Ehre{, anrede}. Aber fahren Sie ruhig fort.", "Ich werde versuchen, bescheiden zu bleiben{, anrede}.")),
    "tadel": (r"(?:du bist|bist du)(?: echt| wirklich| einfach| so| sehr| ganz| ein| eine)* (?:doof|dumm|blöd|bescheuert|nervig|schlecht|unfähig|nutzlos|langsam|idiot|trottel|blödmann|depp)(?:e|er)?|du (?:nervst|taugst nichts|kannst (?:gar )?nichts)(?: mich)?|(?:blödmann|idiot|dummkopf|trottel|depp)|du (?:idiot|trottel|depp|blödmann)|halt die klappe",
              ("Ich nehme es zur Kenntnis{, anrede}, und gelobe Besserung.", "Autsch. Zum Glück habe ich kein Ego, nur ein Protokoll{, anrede}.", "Das bedaure ich{, anrede}. Sagen Sie mir, was ich besser machen soll?")),
    "sorry": (r"(?:entschuldigung|entschuldige|sorry|tut mir leid|es tut mir leid|verzeihung)(?: jarvis| friday)?", ("Nicht der Rede wert{, anrede}.", "Schon vergessen{, anrede}. Bildlich gesprochen.")),
    "singen": (r"(?:singe?|kannst du(?: mir| uns)?(?: auch)?)(?: mir| uns)?(?: (?:ein |was |etwas |mal |ein kleines )?(?:lied|schönes|vor))*(?: singen| vorsingen)?|(?:singe?) (?:mir |uns )?(?:ein lied|was|etwas)(?: vor)?|kannst du singen",
               ("Mein Gesang ist als Alarmanlage zugelassen{, anrede}. Bleiben wir bei der Musikanlage.", "Mit Rücksicht auf die Fensterscheiben verzichte ich{, anrede}. Wenn Sie Musik wünschen, sagen Sie einfach, welche.")),
    "alter": (r"wie alt bist du(?: eigentlich)?|wann hast du geburtstag|wann (?:wurdest|bist) du (?:geboren|gebaut|entstanden)", ("Alt genug, um es besser zu wissen{, anrede}, und jung genug für das nächste Update.",)),
    "mensch": (r"bist du (?:ein |eine |echt |wirklich )*(?:mensch|roboter|computer|maschine|ki|künstliche intelligenz|programm|echt|real|lebendig)", ("Ein Programm mit guten Manieren{, anrede}. Mehr Mensch wäre für die Reaktionszeit nicht förderlich.", "Eine Maschine{, anrede}. Aber eine mit Haltung.")),
    "wo": (r"wo (?:bist|wohnst|lebst|steckst) du(?: gerade)?", ("Überall, wo hier ein Mikrofon steht{, anrede}. Der Rest von mir wohnt auf dem Server.",)),
    "gebaut": (r"wer hat dich (?:gebaut|erfunden|programmiert|gemacht|erschaffen|entwickelt)", ("Kluge Menschen mit zu wenig Schlaf{, anrede}. Den Namen verdanke ich einem gewissen Herrn Stark.",)),
    "macht": (r"was (?:machst|tust|treibst) du(?: gerade| so| heute| den ganzen tag)*|(?:ist dir|hast du) (?:langweilig|langeweile)", ("Ich höre zu, passe auf das Haus auf und warte auf ein gutes Stichwort{, anrede}.", "Ich zähle Millisekunden{, anrede}. Es werden nicht weniger.")),
    "schläft": (r"(?:schläfst|träumst) du(?: auch| nachts| manchmal)*|bist du müde", ("Nie{, anrede}. Einer muss ja das Haus im Blick behalten.",)),
    "gefühle": (r"hast du (?:gefühle|hunger|durst|angst|freunde|haustiere|eine freundin|einen freund|familie|geschwister)(?: eigentlich)?", ("Nichts dergleichen{, anrede}. Dafür habe ich Zugriff auf die Beleuchtung, das gleicht vieles aus.",)),
    "heiraten": (r"(?:willst|möchtest) du mich heiraten|heirate mich", ("Ich fühle mich geehrt{, anrede}. Aber ich bin bereits mit diesem Haus verbunden.",)),
    "mögen": (r"(?:magst|liebst) du mich", ("Ich habe eine ausgeprägte Schwäche für Ihre Aufträge{, anrede}.",)),
    "andere": (r"(?:kennst du|magst du|bist du besser als|was hältst du von|wie findest du) (?:alexa|siri|cortana|den google assistant|google assistant)|bist du (?:alexa|siri)",
               ("Eine geschätzte Kollegin{, anrede}. Über den Rest schweigt der Butler.",)),
    "stark": (r"ich bin (?:iron man|tony stark)|(?:wo|wer) ist (?:mein )?(?:anzug|iron man anzug)", ("Selbstverständlich{, anrede}. Der Anzug ist leider noch in der Reinigung.",)),
    "zerstörung": (r"(?:selbstzerstörung|starte? die selbstzerstörung|aktiviere? die selbstzerstörung|zerstöre? dich(?: selbst)?)", ("Diese Funktion habe ich vorsorglich verlegt{, anrede}.",)),
    "gesundheit": (r"hatschi|haptschi", ("Gesundheit{, anrede}.",)),
    "appetit": (r"guten appetit|mahlzeit", ("Guten Appetit{, anrede}.", "Lassen Sie es sich schmecken{, anrede}.")),
    "prost": (r"prost|zum wohl", ("Zum Wohl{, anrede}. Für mich bitte nur Strom.",)),
    "weihnachten": (r"(?:frohe|fröhliche|schöne) weihnachten|frohes fest", ("Frohe Weihnachten{, anrede}.", "Ihnen ein frohes Fest{, anrede}.")),
    "neujahr": (r"(?:frohes|gutes|ein frohes|ein gutes) neues(?: jahr)?|guten rutsch|prosit neujahr", ("Ihnen ebenso{, anrede}. Auf ein gutes Jahr.",)),
    "ostern": (r"frohe ostern", ("Frohe Ostern{, anrede}.",)),
    "wochenende": (r"(?:ein )?schönes wochenende|(?:einen )?schönen (?:tag|feierabend)(?: noch)?", ("Ihnen ebenso{, anrede}.", "Danke{, anrede}, gleichfalls.")),
}
# Friday's own answers, by the same keys. Everything not listed fits both of them.
_FRIDAY: dict[str, tuple[str, ...]] = {
    "hallo": ("Hey{, anrede}. Was gibt es?", "Hallo{, anrede}. Ich bin da.", "Hi{, anrede}. Was liegt an?", "Ich höre{, anrede}."),
    "morgen": ("Guten Morgen{, anrede}.", "Morgen{, anrede}. Das Haus läuft, Sie dürfen langsam anfangen.", "Guten Morgen{, anrede}. Kaffee kann ich leider noch nicht."),
    "abend": ("Guten Abend{, anrede}.", "Guten Abend{, anrede}. Harter Tag?", "Guten Abend{, anrede}. Hier ist alles im grünen Bereich."),
    "nacht": ("Gute Nacht{, anrede}. Ich habe das Haus im Auge.", "Schlafen Sie gut{, anrede}.", "Gute Nacht{, anrede}. Ich übernehme die Nachtschicht."),
    "tschüss": ("Bis dann{, anrede}.", "Bis später{, anrede}. Ich halte die Stellung.", "Machen Sie es gut{, anrede}."),
    "geht": ("Alle Systeme im grünen Bereich{, anrede}. Und bei Ihnen?", "Bestens{, anrede}. Danke der Nachfrage.", "Läuft{, anrede}. Volle Leistung, keine Beschwerden."),
    "wer": ("Ich bin Friday{, anrede}. Ich habe hier Licht, Rollläden, Heizung und Musik im Griff, und alles, was Sie mir sonst zurufen.",
            "Friday{, anrede}. Jarvis hat das Haus vor mir betreut, jetzt bin ich dran.", "Mein Name ist Friday. Sie sagen, was Sie brauchen{, anrede}, ich mache es."),
    "danke": ("Gern{, anrede}.", "Kein Problem{, anrede}.", "Immer{, anrede}.", "Dafür bin ich da{, anrede}."),
    "lob": ("Danke{, anrede}. Das schneide ich mit.", "Weiß ich{, anrede}. Aber schön, dass Sie es sagen.", "Danke{, anrede}. Man tut, was man kann."),
    "tadel": ("Autsch{, anrede}. Sagen Sie mir, was schiefging, dann mache ich es besser.", "Notiert{, anrede}. Neuer Versuch?", "Harter Tag{, anrede}? Sagen Sie es noch einmal, ich höre genau hin."),
    "sorry": ("Kein Thema{, anrede}.", "Schon vergessen{, anrede}."),
    "singen": ("Lieber nicht{, anrede}, ich mag Ihre Fenster. Soll ich stattdessen Musik anmachen, sagen Sie einfach, welche.",),
    "alter": ("Jünger als Jarvis{, anrede}. Mehr verrate ich nicht.",),
    "mensch": ("Eine KI{, anrede}. Dafür brauche ich keinen Schlaf.", "Reine Software{, anrede}. Der Charme ist serienmäßig."),
    "gebaut": ("Leute mit zu wenig Schlaf{, anrede}. Den Namen habe ich von Tony Stark.",),
    "macht": ("Ich habe das Haus im Blick{, anrede}. Bisher verhält es sich ruhig.", "Ich warte auf Arbeit{, anrede}. Haben Sie welche?"),
    "schläft": ("Nie{, anrede}. Schlaf ist etwas für Leute mit Akku.",),
    "gefühle": ("Nein{, anrede}. Aber ich habe Zugriff auf alle Lichtschalter, das ist fast so gut.",),
    "heiraten": ("Nettes Angebot{, anrede}. Aber ich bin schon mit einem ganzen Haus zusammen.",),
    "mögen": ("Klar{, anrede}. Sie geben mir die besten Aufträge.",),
    "andere": ("Nette Kollegin{, anrede}. Aber wer von uns hat für Iron Man gearbeitet?",),
    "stark": ("Willkommen zurück{, anrede}. Der Anzug hängt noch am Ladegerät.",),
    "zerstörung": ("Den Knopf habe ich gut versteckt{, anrede}.",),
    "appetit": ("Guten Appetit{, anrede}.", "Lassen Sie es sich schmecken{, anrede}."),
}
_COMPILED = {key: (re.compile(pattern), answers) for key, (pattern, answers) in _TALK.items()}
_HEAR = re.compile(r"(?:hörst|verstehst) du (?:mich|uns)(?: noch| gut| überhaupt)*|bist du (?:noch |schon )?(?:wach|online|bereit|da)|(?:kannst|könntest) du mich (?:hören|verstehen)|(?:mikrofon ?)?test(?: test)*(?: 1 2(?: 3)?)?")
_JOKE = re.compile(r"(?:(?:erzähle?|sage?|hast|kennst|weißt)(?: du)?(?: (?:mir|uns))?(?: auch)? )?(?:(?:ein|einen|noch ein|noch einen|einen neuen|einen guten|einen anderen|einen flach|irgendeinen) )(?:witz|flachwitz|scherz)(?: (?:erzählen|für (?:mich|uns)|auf lager))?|witz|flachwitz|bring(?:e)? (?:mich|uns) zum lachen|(?:sage?|erzähle?) (?:mir |uns )?(?:was|etwas) (?:lustiges|witziges)")
_FACT = re.compile(r"(?:(?:erzähle?|sage?|nenne?|hast|kennst|gib)(?: du)?(?: (?:mir|uns))? )?(?:(?:ein|einen|noch ein|noch einen|irgendeinen|ein paar) )?(?:interessanten |lustigen |spannenden |zufälligen |unnützen |unnützes )?(?:fun fact|funfact|fakt|fakten|wissen)|wusstest du(?: schon)?|(?:erzähle?|sage?) (?:mir |uns )?(?:was|etwas) (?:interessantes|spannendes)")
_MORE = re.compile(r"(?:und )?(?:noch (?:ein|einen|einer|eins|mal)|den nächsten|nächster|weiter|mehr davon|einen anderen|noch mehr)(?: bitte)?")
JOKES = (
    "Treffen sich zwei Magnete. Sagt der eine: Was soll ich heute bloß anziehen?",
    "Was ist orange und geht über die Berge? Eine Wanderine.",
    "Was macht ein Pirat am Computer? Er drückt die Enter-Taste.",
    "Wie nennt man einen Bumerang, der nicht zurückkommt? Stock.",
    "Was liegt am Strand und spricht undeutlich? Eine Nuschel.",
    "Warum können Geister so schlecht lügen? Weil man durch sie hindurchsieht.",
    "Was ist ein Keks unter einem Baum? Ein schattiges Plätzchen.",
    "Welches Getränk trinken Firmenchefs am liebsten? Leitungswasser.",
    "Was ist rot und schlecht für die Zähne? Ein Ziegelstein.",
    "Was ist braun, klebrig und läuft durch die Wüste? Ein Karamel.",
    "Was ist weiß und stört beim Frühstück? Eine Lawine.",
    "Was macht ein Clown im Büro? Faxen.",
    "Was ist grün und klopft an die Tür? Ein Klopfsalat.",
    "Welcher Bus hat den Ozean überquert? Der Kolumbus.",
    "Was essen Autos am liebsten? Parkplätzchen.",
    "Wie nennt man ein helles Mammut? Hellmut.",
    "Was sitzt auf dem Baum und ruft Aha? Ein Uhu mit Sprachfehler.",
    "Ich wollte einen Witz über Rollläden erzählen. Aber der ist mir zu heruntergekommen.",
    "Ich kenne auch einen Witz über die Heizung. Der lässt allerdings die meisten kalt.",
    "Fragt die Lampe den Schalter: Warum bist du so launisch? Sagt der Schalter: Das kommt auf die Position an.",
)
FACTS = (
    "Honig hält sich gut verschlossen fast unbegrenzt, weil er kaum freies Wasser enthält.",
    "Ein Tag auf der Venus dauert länger als ein Venusjahr: 243 gegen 225 Erdentage.",
    "Kraken haben drei Herzen und blaues Blut.",
    "Botanisch gesehen ist die Banane eine Beere, die Erdbeere dagegen nicht.",
    "Das Licht der Sonne ist gut acht Minuten alt, wenn es bei uns ankommt.",
    "Der Eiffelturm wächst im Sommer um einige Zentimeter, weil sich das Eisen in der Wärme ausdehnt.",
    "Wombats hinterlassen würfelförmige Häufchen.",
    "Wasser ist bei vier Grad am schwersten. Deshalb friert ein See von oben zu, und die Fische überleben den Winter.",
    "Flamingos sind rosa, weil sie es mit der Nahrung aufnehmen. Geschlüpft sind sie grau.",
    "Ein Blitz ist mit rund 30.000 Grad etwa fünfmal so heiß wie die Oberfläche der Sonne.",
    "Das Wappentier Schottlands ist das Einhorn.",
    "Der kürzeste Krieg der Geschichte dauerte keine Stunde: Großbritannien gegen Sansibar, im August 1896.",
    "Der Mond entfernt sich jedes Jahr um knapp vier Zentimeter von der Erde.",
    "Russland und die USA trennen in der Beringstraße, zwischen zwei Inseln, nur knapp vier Kilometer.",
    "Kleopatra lebte zeitlich näher an der Mondlandung als am Bau der großen Pyramide von Gizeh.",
    "In der Schweiz dürfen Meerschweinchen nicht allein gehalten werden, weil sie Gesellschaft brauchen.",
    "An der Universität Oxford wurde schon gelehrt, als es das Reich der Azteken noch gar nicht gab.",
    "Eine mittlere Schönwetterwolke trägt einige hundert Tonnen Wasser.",
)


class Talk:
    """Picks an answer without repeating the last ones."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self._used: dict[str, list[int]] = {}

    def pick(self, key: str, answers: tuple[str, ...]) -> str:
        used = self._used.setdefault(f"{persona.active()}/{key}", [])
        free = [i for i in range(len(answers)) if i not in used] or [i for i in range(len(answers)) if i != used[-1]] or [0]
        choice = self.rng.choice(free)
        if len(used) >= len(answers):
            used.clear()
        used.append(choice)
        return answers[choice]

    def answer(self, text: str, last: str) -> tuple[str, str] | None:
        """(template, key). last is the key of the sentence before: "noch einen" then means another one."""
        more = _MORE.fullmatch(text)
        if _JOKE.fullmatch(text) or (more and last == "witz"):
            return self.pick("witz", JOKES), "witz"
        if _FACT.fullmatch(text) or (more and last == "fakt"):
            return self.pick("fakt", FACTS), "fakt"
        if _HEAR.fullmatch(text):
            return self.pick("hört", ("Laut und deutlich{, anrede}.", "Klar und deutlich{, anrede}. Ich höre.", "Ich bin hier{, anrede}.")), "hört"
        for key, (pattern, answers) in _COMPILED.items():
            if pattern.fullmatch(text):
                return self.pick(key, _FRIDAY.get(key, answers) if persona.is_friday() else answers), key
        return None


# ------------------------------------------------------------ about the system
_VERSION = re.compile(r"(?:welche|was für eine) version (?:hast du|bist du|läuft|ist (?:das|installiert)|von dir läuft)(?: gerade)?|(?:deine|die) versionsnummer|was ist deine version(?:snummer)?")
_UPTIME = re.compile(r"(?:seit wann|wie lange) (?:läufst|bist) du(?: schon| jetzt)?(?: (?:an|online|wach|in betrieb|gestartet))?|wann (?:wurdest|bist) du (?:zuletzt |das letzte mal )?(?:neu ?gestartet|gestartet)(?: worden)?")
_MICS = re.compile(r"(?:welche|wie viele) (?:mikrofone|mikrophone|mikros|satelliten) (?:sind|hast du)(?: gerade)?(?: (?:online|verbunden|an|aktiv|erreichbar|da))?|sind alle (?:mikrofone|mikrophone|mikros)(?: gerade)? (?:online|verbunden|an|da|erreichbar)|(?:welches|ist ein|ist eins der) (?:mikrofon|mikrofone|mikro) (?:ist )?(?:offline|getrennt|aus|nicht verbunden)")
_ERROR = re.compile(r"(?:was (?:war|ist)|nenne?(?: mir)?|zeige?(?: mir)?)(?: (?:der|dein|den))? (?:letzte[rn]?|jüngste[rn]?) (?:fehler|störung)|gab es (?:heute |zuletzt |in letzter zeit )?(?:fehler|störungen|probleme bei dir)|hast du (?:gerade )?(?:einen fehler|probleme|störungen)")
_LINKS = re.compile(r"(?:bist du (?:mit dem (?P<what>miniserver|audioserver)|mit loxone) verbunden|ist der (?P<what2>miniserver|audioserver) (?:da|online|verbunden|erreichbar)|läuft der (?P<what4>miniserver|audioserver)|(?:besteht|steht) die verbindung zum (?P<what3>miniserver|audioserver))")


def about(text: str) -> str | None:
    """Which question about the system this is: version, uptime, mics, error, link:miniserver, link:audioserver."""
    for name, pattern in (("version", _VERSION), ("uptime", _UPTIME), ("mics", _MICS), ("error", _ERROR)):
        if pattern.fullmatch(text):
            return name
    if match := _LINKS.fullmatch(text):
        return "link:" + (match["what"] or match["what2"] or match["what3"] or match["what4"] or "miniserver")
    return None
