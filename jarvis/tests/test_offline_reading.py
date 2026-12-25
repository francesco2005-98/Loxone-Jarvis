"""How long the Miniserver has been away, in words one would use."""

import time

import pytest

from jarvis.loxone.client import MiniserverClient


@pytest.mark.parametrize("seconds,said", [(1, "Seit einer Sekunde"), (42, "Seit 42 Sekunden"), (61, "Seit einer Minute"), (600, "Seit 10 Minuten"),
                                          (3700, "Seit einer Stunde"), (7300, "Seit 2 Stunden"), (90000, "Seit einem Tag")])
def test_the_time_without_a_connection_is_said_in_fitting_units(seconds, said):
    client = MiniserverClient.__new__(MiniserverClient)
    client.status, client._ws, client.disconnected_at = "getrennt", None, time.time() - seconds - 0.2
    assert said + " ohne Verbindung" in client.qualify_reading("21 Grad.", "de")
