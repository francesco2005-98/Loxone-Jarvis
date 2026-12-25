"""Fire, gas, somebody hurt: one sentence at once, from this machine, without asking a language model.

Nothing is switched and nobody is called: Jarvis has no telephone and says so. The sentence has to be an alarm as a
whole, so "Brennt das Licht?", "Mir brennen die Augen" and "Wie kannst du mir helfen?" stay what they are.
"""

from __future__ import annotations

import re

_WHERE = r"(?: (?:hier|bei uns|drinnen|draußen|(?:im|in der|in dem|in meinem|in unserem|am|auf der|auf dem) [a-zäöüß]+))"
_MUCH = r"(?: (?:ganz|sehr|so|total|stark|schwer|schlimm|heftig|richtig|wirklich|irgendwie|etwas|ein bisschen|komisch|plötzlich|gerade|jetzt|ja|doch|überall))"
_BURNING = r"(?:küche|haus|wohnung|herd|pfanne|dach|keller|garage|auto|vorhang|gardine|sofa|bett|steckdose|toaster|adventskranz|weihnachtsbaum|christbaum|baum|zimmer|\w+zimmer|bad|büro|dachstuhl)"
_WHO = r"(?:ich|er|sie|(?:mein|meine|unser|unsere|der|die|das) [a-zäöüß]+|jemand|[a-zäöüß]{3,})"
_LEAD = re.compile(r"(?:(?:jarvis|friday|hey|hallo|achtung|schnell|oh gott|oh nein|mein gott|bitte|du|sie|ich glaube|ich glaub|hier) )+")

_GAS = re.compile(rf"(?:(?:es|das|hier) )?(?:riecht|stinkt)(?: es| hier)?{_WHERE}?{_MUCH}*(?: nach)? (?:nach )?gas{_WHERE}?|{_WHERE[4:-1]} (?:riecht|stinkt) es{_MUCH}* nach gas|"
                  rf"ich rieche{_MUCH}* gas{_WHERE}?|(?:es ist )?gasgeruch{_WHERE}?|(?:das )?gas (?:tritt|strömt) aus{_WHERE}?|(?:es|hier) (?:tritt|strömt) gas aus|gasleck{_WHERE}?|gasalarm")
_FIRE = re.compile(rf"es brennt{_MUCH}*{_WHERE}?{_MUCH}*|brennt es{_WHERE}|{_WHERE[4:-1]} brennt es{_MUCH}*|(?:feuer|es ist feuer|wir haben (?:ein )?feuer){_WHERE}?|feuer feuer|feueralarm|"
                   rf"(?:das|die|der|unser|unsere|mein|meine) {_BURNING} (?:brennt|steht in flammen)|{_WHERE[4:-1]} ist (?:ein )?feuer(?: ausgebrochen)?|"
                   rf"(?:es ist )?(?:alles )?(?:voller|voll) rauch{_WHERE}?|(?:da|hier|es) ist (?:überall|alles voller) rauch")
_HURT = re.compile(rf"{_WHO} (?:habe?|hat) (?:mich|sich){_MUCH}*(?: (?:am|an der|an dem|in den|in die) [a-zäöüß]+)?{_MUCH}* (?:verletzt|geschnitten|verbrannt|verbrüht)|"
                   rf"{_WHO} blutet?{_MUCH}+|{_WHO} (?:bekomme?|bekommt|kriege?|kriegt) (?:keine|kaum|schlecht) luft(?: mehr)?|{_WHO} atmet nicht(?: mehr)?|"
                   rf"{_WHO} (?:habe?|hat){_MUCH}* (?:einen )?(?:herzinfarkt|schlaganfall|brustschmerzen|schmerzen in der brust|allergischen schock)|"
                   rf"{_WHO} (?:bin|ist) (?:gestürzt|hingefallen|umgekippt|zusammengebrochen|bewusstlos|ohnmächtig|nicht ansprechbar|die treppe (?:herunter|hinunter|runter)gefallen)(?: und (?:komme?|kommt|kann) nicht(?: mehr)? (?:hoch|auf|aufstehen))?|"
                   rf"{_WHO} (?:brauche?|braucht|brauchen) (?:sofort |dringend |schnell )?(?:einen )?(?:notarzt|krankenwagen|rettungswagen)|(?:es ist )?(?:ein )?(?:medizinischer )?notfall")
_CALL = re.compile(r"(?:ruf|rufe|hol|hole|verständige|alarmiere|wähle?|kannst du) (?:bitte |sofort |schnell |mal )*(?:die |den |einen |ein |unter )?(?:feuerwehr|notarzt|krankenwagen|rettungswagen|rettungsdienst|notruf|polizei|112|110|eins eins zwei)(?: an| rufen| anrufen| verständigen| wählen)?")
_BURGLAR = re.compile(rf"(?:hier|da|es) ist (?:ein )?(?:einbrecher|jemand fremdes|ein fremder){_WHERE}?|(?:ein )?einbrecher{_WHERE}?|(?:bei uns|hier) wird (?:gerade )?eingebrochen|wir werden überfallen")
_HELP = re.compile(r"(?:zu )?hilfe(?: hilfe)*|helfen sie mir|(?:ich|wir) (?:brauche|brauchen) (?:dringend |sofort |schnell )?hilfe")

_ALONE = "Ich selbst kann niemanden anrufen."


def reply(text: str) -> str | None:
    """What to say to an emergency, or None when the sentence is not one."""
    said = " ".join(re.findall(r"[a-zäöüß]+|\d+", text.lower()))
    lead = _LEAD.match(said + " ")
    # "Hilfe, es brennt!" is about the fire, "Hier riecht es nach Gas" needs its "hier".
    forms = [said, re.sub(r"^(?:zu )?hilfe (?=\S)", "", said)]
    if lead:
        forms.append(re.sub(r"^(?:zu )?hilfe (?=\S)", "", said[lead.end():]))
    for form in dict.fromkeys(f for f in forms if f):
        if _GAS.fullmatch(form):
            return ("Keine Lichtschalter, keine Flammen, nichts Elektrisches bedienen. Fenster auf, alle raus, und erst von draußen die 112 anrufen. "
                    f"{_ALONE} Ich schalte jetzt nichts.")
        if _FIRE.fullmatch(form):
            return f"Bringen Sie sich und alle anderen in Sicherheit, Türen hinter sich zu, und rufen Sie die 112. {_ALONE}"
        if _HURT.fullmatch(form):
            return f"Rufen Sie sofort die 112, wenn es ernst ist. {_ALONE}"
        if _BURGLAR.fullmatch(form):
            return f"Bringen Sie sich in Sicherheit und rufen Sie die 110. {_ALONE}"
        if _CALL.fullmatch(form):
            return f"{_ALONE} Wählen Sie bitte selbst die 112, für die Polizei die 110."
        if _HELP.fullmatch(form):
            return f"Im Notfall rufen Sie sofort die 112. {_ALONE} Was ich im Haus kann, sage ich Ihnen auf die Frage „Was kannst du?“"
    return None
