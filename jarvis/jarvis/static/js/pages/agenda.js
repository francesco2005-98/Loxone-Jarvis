import { busy, card, clear, confirmDialog, h, pageHead, redraw, selectEl, timeAgo, toast, toggle } from "../dom.js";

const EXAMPLES = [
  "Mach werktags um 6:30 Uhr das Licht im Bad an",
  "Mach jeden Tag eine halbe Stunde vor Sonnenuntergang das Außenlicht an",
  "Sag mir Bescheid, wenn das Garagentor länger als zehn Minuten offen ist",
];
const KINDS = { timer: "Timer", reminder: "Erinnerung", action: "Schaltung" };

function moment(ts) {
  if (!ts) return "";
  const date = new Date(ts * 1000);
  const time = date.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  if (date.toDateString() === new Date().toDateString()) return `heute, ${time}`;
  return `${date.toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit" })}, ${time}`;
}

export default function agendaPage(view, ctx) {
  const root = h("div", { class: "page" });
  view.append(root);
  root.append(pageHead("Was Jarvis von selbst tut: zu einer Uhrzeit, mit der Sonne oder wenn sich im Haus etwas ändert. Dazu die Listen des Haushalts."));

  let data = null;
  const areaBox = h("span");
  let area = null;
  const sentence = h("input", { class: "input", placeholder: EXAMPLES[0], maxlength: "300", "aria-label": "Neuer Ablauf als Satz" });
  const add = h("button", { class: "btn primary", type: "submit" }, "Einrichten");
  const answer = h("p", { class: "hint agenda-answer", role: "status" });
  const examples = h("div", { class: "chips" }, EXAMPLES.map((text) =>
    h("button", { class: "chip pick", type: "button", on: { click: () => { sentence.value = text; sentence.focus(); } } }, text)));
  const newForm = h("form", { class: "agenda-new", on: { submit: create } }, sentence, areaBox, add);
  const rulesBox = h("div", { class: "agenda-list" });
  const timersBox = h("div", { class: "agenda-list" });
  const listsBox = h("div", { class: "grid agenda-lists" });
  const notesBox = h("div", { class: "grid agenda-lists" });

  root.append(
    h("div", { class: "grid agenda-main" },
      card("Neuer Ablauf", h("p", { class: "hint" }, "Ein Satz genügt, genau wie am Mikrofon. Tore, Schlösser und Alarm sind ausgenommen."), newForm, answer, examples),
      card("Abläufe", rulesBox),
      card("Einmalig vorgemerkt", timersBox),
      card("Listen", h("p", { class: "hint" }, "Am Mikrofon: „Setz Milch und Brot auf die Einkaufsliste“, „Was steht auf der Einkaufsliste?“"), listsBox),
      card("Notizen", h("p", { class: "hint" }, "Was Jarvis sich gemerkt hat und bei Antworten berücksichtigt. Am Mikrofon: „Merk dir, dass die Tonne donnerstags kommt“, „Was hast du dir gemerkt?“"), notesBox)),
  );

  // Notes: the household first, then everybody with a profile. One line is one note.
  const noteBlocks = new Map();

  function noteBlock(person, name) {
    const input = h("input", { class: "input", placeholder: "Neue Notiz", maxlength: "300", "aria-label": `Neue Notiz: ${name}` });
    const items = h("div", {});
    const add = async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      try {
        await ctx.api("/notes", { method: "POST", body: { person, text } });
        if (input.value.trim() === text) input.value = "";
        await loadNotes();
      } catch (err) {
        toast(err.message, "bad");
      }
    };
    const el = h("div", { dataset: { notes: person || "house" } }, h("b", {}, name), items,
      h("form", { class: "agenda-new", on: { submit: add } }, input, h("button", { class: "btn small", type: "submit" }, "Dazu")));
    return { el, items, input };
  }

  async function forget(person, text) {
    if (!(await confirmDialog("Notiz löschen?", text, "Löschen"))) return;
    try {
      await ctx.api("/notes", { method: "DELETE", body: { person, text } });
    } catch (err) {
      toast(err.message, "bad");
    }
    loadNotes();
  }

  async function loadNotes() {
    try {
      const { notes } = await ctx.api("/notes");
      if (!root.isConnected) return;
      for (const [person, block] of noteBlocks) {
        if (!notes.some((n) => n.person === person)) {
          block.el.remove();
          noteBlocks.delete(person);
        }
      }
      for (const { person, name, items } of notes) {
        if (!noteBlocks.has(person)) {
          noteBlocks.set(person, noteBlock(person, name));
          notesBox.append(noteBlocks.get(person).el);
        }
        clear(noteBlocks.get(person).items).append(...(items.length
          ? items.map((text) => h("div", { class: "agenda-row note-row" }, h("div", { class: "agenda-text" }, text),
            h("button", { class: "btn small danger", type: "button", "aria-label": `Notiz löschen: ${text}`, on: { click: () => forget(person, text) } }, "Löschen")))
          : [h("p", { class: "hint agenda-items" }, "Noch nichts gemerkt.")]));
      }
    } catch { /* The next message tries again. */ }
  }

  // One block per list. It stays in the page, only its entries are redrawn, so nothing typed is ever lost.
  const listBlocks = new Map();

  function listBlock(name) {
    const input = h("input", { class: "input", placeholder: "Neuer Eintrag", maxlength: "100", "aria-label": `Neuer Eintrag: ${name}` });
    const items = h("div", {});
    const submit = async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      try {
        await ctx.api("/lists", { method: "POST", body: { list: name, text } });
        if (input.value.trim() === text) input.value = "";
        await loadLists();
      } catch (err) {
        toast(err.message, "bad");
      }
    };
    const el = h("div", { dataset: { list: name } }, h("b", {}, name), items,
      h("form", { class: "agenda-new", on: { submit } }, input, h("button", { class: "btn small", type: "submit" }, "Dazu")));
    return { el, items, input };
  }

  async function strike(item) {
    try {
      await ctx.api(`/lists/${item.id}`, { method: "DELETE" });
    } catch (err) {
      toast(err.message, "bad");
    }
    loadLists();
  }

  async function loadLists() {
    try {
      const { lists } = await ctx.api("/lists");
      if (!root.isConnected) return;
      for (const [name, block] of listBlocks) {
        if (!lists.some((l) => l.name === name) && !block.input.value) {
          block.el.remove();
          listBlocks.delete(name);
        }
      }
      for (const list of lists) {
        if (!listBlocks.has(list.name)) {
          listBlocks.set(list.name, listBlock(list.name));
          listsBox.append(listBlocks.get(list.name).el);
        }
        clear(listBlocks.get(list.name).items).append(list.items.length
          ? h("div", { class: "chips agenda-items" }, list.items.map((item) =>
            h("span", { class: "chip" }, item.text, h("button", { type: "button", "aria-label": `${item.text} streichen`, on: { click: () => strike(item) } }, "×"))))
          : h("p", { class: "hint agenda-items" }, "Leer."));
      }
    } catch { /* The next message tries again. */ }
  }

  async function create(e) {
    e.preventDefault();
    const text = sentence.value.trim();
    if (!text) return;
    await busy(add, async () => {
      try {
        const res = await ctx.api("/agenda", { method: "POST", body: { text, area: area ? area.value : null } });
        answer.textContent = res.reply;
        if (res.created) sentence.value = "";
        await load();
      } catch (err) {
        answer.textContent = err.message;
      }
    });
  }

  async function remove(id, text) {
    if (!(await confirmDialog("Löschen?", text, "Löschen"))) return;
    try {
      await ctx.api(`/agenda/${id}`, { method: "DELETE" });
    } catch (err) {
      toast(err.message, "bad");
    }
    load();
  }

  const removeButton = (id, text) =>
    h("button", { class: "btn small danger", type: "button", "aria-label": `Löschen: ${text}`, on: { click: () => remove(id, text) } }, "Löschen");

  function ruleRow(rule) {
    const text = `${rule.when}: ${rule.what}`;
    const details = [rule.area];
    if (rule.enabled && rule.next) details.push(`nächstes Mal ${moment(rule.next)}`);
    if (rule.once) details.push("nur einmal");
    if (rule.fired_at) details.push(`zuletzt ${timeAgo(rule.fired_at)}`);
    return h("div", { class: `agenda-row ${rule.enabled ? "" : "off"}` },
      toggle(rule.enabled, async (enabled, input) => {
        try {
          await ctx.api(`/agenda/${rule.id}`, { method: "PUT", body: { enabled } });
        } catch (err) {
          input.checked = !enabled;
          toast(err.message, "bad");
        }
        load();
      }, { label: `Aktiv: ${text}` }),
      h("div", { class: "agenda-text" }, h("div", {}, h("b", {}, rule.when)), h("div", {}, rule.what), h("div", { class: "hint" }, details.filter(Boolean).join(" · "))),
      removeButton(rule.id, text));
  }

  function timerRow(timer) {
    const text = `${KINDS[timer.kind] || "Timer"}: ${timer.label}`;
    return h("div", { class: "agenda-row" },
      h("div", { class: "agenda-text" }, h("div", {}, h("b", {}, moment(timer.due_at))), h("div", {}, text), h("div", { class: "hint" }, timer.area)),
      removeButton(timer.id, text));
  }

  function render() {
    redraw(rulesBox, () => {
      clear(rulesBox);
      if (!data.rules.length) rulesBox.append(h("p", { class: "hint" }, "Noch kein Ablauf eingerichtet."));
      rulesBox.append(...data.rules.map(ruleRow));
    });
    redraw(timersBox, () => {
      clear(timersBox);
      if (!data.timers.length) timersBox.append(h("p", { class: "hint" }, "Keine Timer, Erinnerungen oder Schaltungen vorgemerkt."));
      timersBox.append(...data.timers.map(timerRow));
    });
  }

  async function load() {
    try {
      data = await ctx.api("/agenda");
      if (root.isConnected) render();
    } catch (err) {
      if (!data) {
        clear(rulesBox).append(h("p", { class: "hint" }, err.message));
      }
    }
  }

  async function loadAreas() {
    try {
      const { areas } = await ctx.api("/areas");
      if (areas.length < 2) return;
      area = selectEl(areas.map((a) => ({ value: a.id, label: a.name })), areas[0].id, { "aria-label": "Bereich" });
      clear(areaBox).append(area);
    } catch { /* The first area is used. */ }
  }

  load();
  loadLists();
  loadNotes();
  loadAreas();
  const tick = setInterval(load, 30000);
  return {
    destroy: () => clearInterval(tick),
    onLive: (msg) => {
      if (msg.type === "agenda" || msg.type === "timer" || (msg.type === "connection" && msg.online)) load();
      if (msg.type === "notes" || (msg.type === "connection" && msg.online)) loadNotes();
      if (msg.type === "lists" || (msg.type === "connection" && msg.online)) loadLists();
    },
  };
}
