"""Generate and score a room's 50-command pilot without sending any device command."""

import argparse
import csv
import math
import statistics
from pathlib import Path


CASES = {
    "Licht": ["Licht an", "Mach das Licht hier aus", "Bitte das Hauptlicht einschalten",
              "Indirekte Beleuchtung aus", "Würdest du bitte das Hauptlicht abschalten"] * 3,
    "Wert/Position": ["Licht auf dreißig Prozent", "Dimme auf sechzig Prozent",
                      "Rollo auf fünfzig Prozent", "Licht auf zehn Prozent", "Rollo ganz öffnen"] * 2,
    "Sensor": ["Wie warm ist es hier?", "Ist das Licht an?", "Wie steht das Rollo?",
               "Welchen Wert hat {Sensor}?", "Ist {Fenster} offen?"] * 2,
    "Folgeauftrag": ["Licht im {Raum A} an", "Und im {Raum B} auch?", "Licht dort aus",
                     "Licht im {Raum A} aus", "Und im {Raum B} auch?"] * 2,
    "Rückfrage": ["Schalte {mehrdeutiger Name} ein", "Schalte {unbekannter Raum} ein",
                  "Schalte {mehrdeutiger Name} aus", "Schalte {gesperrtes Gerät} an",
                  "Schalte {mehrdeutiger Name} ein"],
}
COLUMNS = ["nr", "klasse", "satz", "raum", "quelle", "stimme", "abstand_m", "geraeusch", "soll",
           "soll_geraet", "ist_geraet", "vorher", "nachher", "transkript", "trace_id", "ansage",
           "letztes_wort_bis_zustand_ms", "licht_latenzfall", "treffer", "fehlziel", "doppelt"]


def template(path):
    with path.open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, COLUMNS)
        writer.writeheader()
        n = 0
        for group, phrases in CASES.items():
            for phrase in phrases:
                n += 1
                writer.writerow({"nr": n, "klasse": group, "satz": phrase})


def score(path):
    with path.open(encoding="utf-8-sig", newline="") as src:
        rows = list(csv.DictReader(src))
    if len(rows) != 50 or {r["nr"] for r in rows} != {str(i) for i in range(1, 51)}:
        raise ValueError("Für die Raumabnahme genau die Versuche 1 bis 50 eintragen.")
    times = []
    hits = 0
    for row in rows:
        if not row["soll"].strip() or any(row[k] not in {"0", "1"} for k in ("treffer", "fehlziel", "doppelt", "licht_latenzfall")):
            raise ValueError(f'Versuch {row["nr"]}: Soll und alle vier 0/1-Felder ausfüllen.')
        success = row["treffer"] == "1" and row["fehlziel"] == row["doppelt"] == "0"
        hits += success
        if success and row["licht_latenzfall"] == "1":
            duration = float(row["letztes_wort_bis_zustand_ms"].replace(",", "."))
            if not math.isfinite(duration) or duration < 0:
                raise ValueError("Gemessene Dauer muss endlich und positiv oder null sein.")
            times.append(duration)
    print(f"{hits}/50 Treffer; {50-hits} fehlgeschlagen.")
    if times:
        times.sort()
        print(f"Licht mit Zustandsmeldung (n={len(times)}): P50 {statistics.median(times):.0f} ms, "
              f"P95 {times[math.ceil(.95*len(times))-1]:.0f} ms.")
    print("Fehlziele:", sum(r["fehlziel"] == "1" for r in rows), "Doppelausführungen:", sum(r["doppelt"] == "1" for r in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("vorlage", "auswerten"))
    parser.add_argument("datei", type=Path)
    args = parser.parse_args()
    (template if args.operation == "vorlage" else score)(args.datei)
