// Misheard sentences as sound: switch, list, "what was really said" and the check on real voices.
import { busy, card, clear, confirmDialog, h, modal, timeAgo, toast, toggle } from "./dom.js";

export function recordingsCard(ctx, changed) {
  let state = { on: false, saved: [], recent: [], check: { running: false } };
  let poll = null;
  let sound = null; // { id, url } of the one that is open for listening.
  let gone = false;
  const drafts = new Map(); // Typed but not saved yet; a redraw must not swallow it.

  const onOff = toggle(false, async (on) => {
    try {
      await ctx.api("/settings", { method: "PUT", body: { values: { "voice.keep_recordings": on } } });
      toast(on ? "Missverstandene Sätze werden ab jetzt aufgehoben." : "Es wird nichts mehr aufgenommen.");
    } catch (e) {
      toast(e.message, "bad");
    }
    await load();
  }, { label: "Missverstandene Sätze aufheben" });
  const info = h("p", { class: "hint" });
  const result = h("p", { class: "rec-result" });
  const list = h("div", { class: "rec-list" });
  const checkBtn = h("button", { class: "btn small primary", type: "button" }, "Erkennung prüfen");
  const exportBtn = h("button", { class: "btn small", type: "button" }, "Exportieren");
  const clearBtn = h("button", { class: "btn small danger", type: "button" }, "Alle löschen");
  const buttons = h("div", { class: "row wrap" }, checkBtn, exportBtn, clearBtn);
  const el = h("div", { class: "grid logs-main" }, card("Missverstandene Sätze",
    h("div", { class: "row between" }, h("span", {}, "Aufnahmen auf diesem Server aufheben"), onOff), info, buttons, result, list));

  const save = async (id, expected) => {
    state = await ctx.api(`/recordings/${id}`, { method: "PUT", body: { expected } });
    drafts.delete(id);
    render();
    changed();
  };

  function stop() {
    if (sound) URL.revokeObjectURL(sound.url);
    sound = null;
  }

  async function listen(id) {
    const blob = await (await ctx.api(`/recordings/${id}/audio`, { raw: true })).blob();
    stop();
    if (gone) return;
    sound = { id, url: URL.createObjectURL(blob), fresh: true };
    render();
  }

  function row(item) {
    const guard = (button, fn) => button.addEventListener("click", () => busy(button, async () => {
      try {
        await fn();
      } catch (e) {
        toast(e.message, "bad");
      }
    }));
    const play = h("button", { class: "btn small", type: "button" }, "Anhören");
    guard(play, () => listen(item.id));
    const input = h("input", { class: "input", type: "text", maxlength: "200", value: drafts.get(item.id) ?? item.expected, placeholder: "Was wurde wirklich gesagt?", "aria-label": "Was wurde wirklich gesagt?", dataset: { id: item.id } });
    input.addEventListener("input", () => drafts.set(item.id, input.value));
    const store = h("button", { class: "btn small", type: "submit" }, "Speichern");
    const remove = h("button", { class: "btn small danger", type: "button" }, "Löschen");
    guard(remove, async () => {
      state = await ctx.api(`/recordings/${item.id}`, { method: "DELETE" });
      drafts.delete(item.id);
      if (sound && sound.id === item.id) stop();
      render();
      changed();
    });
    const line = h("form", { class: "rec-line" }, input, store, play, remove);
    line.addEventListener("submit", (e) => {
      e.preventDefault();
      busy(store, () => save(item.id, input.value).then(() => toast("Gespeichert."), (err) => toast(err.message, "bad")));
    });
    let verdict = null;
    if (item.right === true) verdict = h("span", { class: "rec-ok" }, "Heute richtig erkannt");
    else if (item.right === false) verdict = h("span", { class: "rec-bad" }, item.now ? `Heute erkannt: „${item.now}“` : "Heute kein Satz erkannt");
    const player = sound && sound.id === item.id ? h("audio", { controls: true, src: sound.url }) : null;
    if (player && sound.fresh) {
      sound.fresh = false;
      player.autoplay = true;
    }
    return h("div", { class: "rec-row" },
      h("div", { class: "rec-heard" }, item.heard ? `„${item.heard}“` : "Kein Text erkannt",
        h("small", {}, [timeAgo(item.ts), item.area, item.source, item.reason].filter(Boolean).join(" · "))),
      verdict, line, player);
  }

  function render() {
    onOff.querySelector("input").checked = state.on;
    info.textContent = `${state.on ? "An." : "Aus, es wird nichts aufgenommen."} Aufgehoben wird ein Satz, wenn Jarvis ihn nicht versteht, wenn er gleich danach zurückgenommen wird oder wenn er oben im Verlauf als falsch verstanden gemeldet wird. Die Aufnahmen bleiben auf diesem Server, höchstens ${state.max || 200} Stück und ${state.days || 30} Tage. Bitte sagen Sie allen im Haus Bescheid, bevor Sie das einschalten.`;
    const checked = state.saved.filter((i) => typeof i.right === "boolean");
    const right = checked.filter((i) => i.right).length;
    const check = state.check || {};
    if (check.running) result.textContent = `Prüfung läuft: ${check.done} von ${check.total}. Sie wartet, solange jemand mit Jarvis spricht.`;
    else if (check.error) result.textContent = `Die Prüfung ist abgebrochen: ${check.error}`;
    else if (checked.length) result.textContent = `${right} von ${checked.length} geprüften Sätzen (${Math.round((right / checked.length) * 100)} %) erkennt Jarvis heute richtig. Das sind nur Sätze, die vorher Probleme machten, nicht die Trefferquote im Alltag.`;
    else result.textContent = "";
    buttons.hidden = !state.saved.length;
    checkBtn.disabled = Boolean(check.running) || !state.saved.some((i) => i.expected);
    checkBtn.title = checkBtn.disabled && !check.running ? "Erst bei mindestens einer Aufnahme eintragen, was wirklich gesagt wurde" : "";
    const focused = list.contains(document.activeElement) && document.activeElement.dataset.id ? document.activeElement : null;
    const at = focused && { id: focused.dataset.id, from: focused.selectionStart, to: focused.selectionEnd };
    clear(list);
    for (const item of state.saved) list.append(row(item));
    if (at) {
      const input = list.querySelector(`input[data-id="${at.id}"]`);
      if (input) {
        input.focus();
        input.setSelectionRange(at.from, at.to);
      }
    }
  }

  async function load() {
    try {
      const fresh = await ctx.api("/recordings");
      if (gone) return;
      state = fresh;
      render();
      changed();
      clearTimeout(poll);
      if (state.check.running) poll = setTimeout(load, 2000);
    } catch (e) {
      toast(e.message, "bad");
    }
  }

  checkBtn.addEventListener("click", () => busy(checkBtn, async () => {
    try {
      await ctx.api("/recordings/check", { method: "POST" });
    } catch (e) {
      toast(e.message, "bad");
    }
    await load();
  }).then(render));
  exportBtn.addEventListener("click", () => busy(exportBtn, async () => {
    try {
      const url = URL.createObjectURL(await (await ctx.api("/recordings/export.zip", { raw: true })).blob());
      h("a", { href: url, download: "jarvis-aufnahmen.zip" }).click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (e) {
      toast(e.message, "bad");
    }
  }));
  clearBtn.addEventListener("click", async () => {
    if (!(await confirmDialog("Aufnahmen löschen", "Alle aufgehobenen Aufnahmen werden endgültig gelöscht.", "Löschen"))) return;
    try {
      await ctx.api("/recordings", { method: "DELETE" });
      drafts.clear();
      stop();
    } catch (e) {
      toast(e.message, "bad");
    }
    await load();
  });

  // The button under one line of the history.
  function mark(entry) {
    const id = entry.recording;
    if (!id) return null;
    if (state.saved.some((i) => i.id === id)) return h("p", { class: "hint" }, "Die Aufnahme dieses Satzes liegt unten bei „Missverstandene Sätze“.");
    if (!state.recent.includes(id)) return null;
    const button = h("button", { class: "btn small", type: "button" }, "Falsch verstanden");
    button.addEventListener("click", () => {
      const input = h("input", { class: "input", type: "text", maxlength: "200", value: entry.text || "", "aria-label": "Was wurde wirklich gesagt?" });
      modal({
        title: "Falsch verstanden",
        body: h("div", {}, h("p", { class: "hint" }, "Was wurde wirklich gesagt? Die Aufnahme wird damit auf dem Server aufgehoben."), input),
        actions: [{ label: "Aufheben", kind: "primary", onClick: (close) => save(id, input.value).then(() => { close(); toast("Aufnahme aufgehoben."); }, (e) => toast(e.message, "bad")) }],
      });
    });
    return button;
  }

  load();
  return {
    el, load, mark,
    destroy() {
      gone = true;
      clearTimeout(poll);
      stop();
    },
  };
}
