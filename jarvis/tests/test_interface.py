"""Parts of the interface that run without a browser. Needs node, which the CI machine has."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "jarvis" / "static"


def node(script: str) -> str:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    done = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def module(name: str) -> str:
    """The source as a data URL: node would take the .js files for CommonJS."""
    return f"await import('data:text/javascript,' + encodeURIComponent((await import('node:fs')).readFileSync({str(STATIC / 'js' / name)!r}, 'utf8')))"


def test_a_double_click_sends_one_request():
    said = node(f"""
      let sent = 0;
      globalThis.fetch = async () => {{ sent++; await new Promise(r => setTimeout(r, 20)); return {{ ok: true, status: 200, json: async () => ({{ n: sent }}) }}; }};
      const {{ api }} = {module('api.js')};
      const post = (name) => api('/areas', {{ method: 'POST', body: {{ name }} }});
      const [a, b] = await Promise.all([post('Bad'), post('Bad'), post('Flur')]);
      const twice = sent;
      await post('Bad');
      console.log(a.n === b.n, twice, sent);
    """)
    assert said == "true 2 3"


def test_numbers_are_german():
    said = node(f"""
      globalThis.window = {{ matchMedia: () => ({{ matches: true }}) }};
      const {{ number, countUp }} = {module('dom.js')};
      const el = {{ dataset: {{}} }};
      countUp(el, 12345);
      console.log(number(1.05, 2), el.textContent);
    """)
    assert said == "1,05 12.345"


def test_every_page_has_a_button_and_a_file():
    app = (STATIC / "js" / "app.js").read_text("utf-8")
    order = re.findall(r'"(\w+)"', re.search(r"const ORDER = \[(.*?)\]", app).group(1))
    buttons = re.findall(r'data-page="(\w+)"', (STATIC / "index.html").read_text("utf-8"))
    pages = re.findall(r'^  (\w+): \{ module: \w+, hash: "\w+", footer: "(\d\d) /', app, re.M)
    assert buttons == order == [name for name, _ in pages]
    assert [int(n) for _, n in pages] == list(range(1, len(pages) + 1))
    for file in re.findall(r'from "\./(pages/\w+\.js)"', app):
        assert (STATIC / "js" / file).exists()
