# Arbeitsweise in diesem Repository

- Fertige Änderungen nach erfolgreichen Tests (`cd jarvis && python -m pytest -q`) ohne Rückfrage auf `main` pushen.
  Coolify baut von `main`. Kleine, nachvollziehbare Commits.
- Nie Schaltbefehle an den echten Miniserver senden. Tests und Auswertungen laufen gegen den simulierten
  Miniserver (`jarvis/benchmarks/eval_house.py`, Fixtures in `jarvis/tests/`).
- Antworten an den Nutzer auf Deutsch.
- Änderungen an der Spracherkennung und am Routing mit `python -m benchmarks.routing_eval` (aus `jarvis/`) prüfen,
  für beide Testsätze (`tests/routing_cases.tsv`, `tests/routing_holdout.tsv`). Ziel: mindestens 90 % lokal,
  keine Fehlschaltung, unter 2 % Fehlrouting offener Fragen.
