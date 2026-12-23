import { busy, card, clear, h, pageHead, pill, selectEl } from "../dom.js";

const PATHS = {
  lokal: ["Sofort im Haus", "live"],
  gemini: ["Geht an Gemini", ""],
  still: ["Bleibt still", "dim"],
};

export default function helpPage(view, ctx) {
  const root = h("div", { class: "page" });
  view.append(root);
  root.append(pageHead("Was kann ich sagen? Beispiele zum Nachsprechen und Ausprobieren. Es gehen auch andere Formulierungen."));

  // ------------------------------------------------------------ try it out
  const sentence = h("input", { class: "input", type: "text", maxlength: "300", placeholder: "Mach das Licht aus und die Rollos runter", "aria-label": "Satz zum Ausprobieren" });
  const areaBox = h("span");
  let area = null;
  const tryBtn = h("button", { class: "btn primary", type: "submit" }, "Ausprobieren");
  const result = h("div", { class: "try-result", role: "status", "aria-live": "polite" });
  const tryCard = card("Ausprobieren",
    h("p", { class: "hint" }, "Zeigt, wie Jarvis einen Satz versteht und was er antworten würde. Dabei wird nichts geschaltet, gespeichert oder gesendet."),
    h("form", { class: "agenda-new", on: { submit: (e) => { e.preventDefault(); attempt(); } } }, sentence, areaBox, tryBtn),
    result);

  async function attempt(text = sentence.value) {
    text = text.trim();
    if (!text || tryBtn.disabled) return;
    sentence.value = text;
    await busy(tryBtn, async () => {
      clear(result).append(h("p", { class: "hint" }, "Einen Moment …"));
      try {
        show(await ctx.api("/understand", { method: "POST", body: { text, area: area ? area.value : null } }));
      } catch (err) {
        clear(result).append(h("p", { class: "error-text" }, err.message));
      }
    });
  }

  function show(r) {
    const [label, kind] = PATHS[r.path] || PATHS.still;
    const said = r.path === "gemini"
      ? (r.gemini_ready ? "Kein Hausbefehl. Diese Frage würde Gemini beantworten." : "Kein Hausbefehl. Für offene Fragen fehlt der Gemini-Schlüssel auf der KI-Seite.")
      : r.path === "still" ? "Diesen Satz würde Jarvis nicht auf sich beziehen." : `„${r.reply}“`;
    clear(result).append(
      h("div", { class: "row wrap" }, pill(label, kind), r.asks ? pill("Fragt erst nach", "dim") : null),
      h("div", { class: "utterance" }, said));
    if (r.devices.length) {
      result.append(h("div", { class: "label" }, r.devices.length === 1 ? "Würde schalten" : `Würde schalten: ${r.devices.length} Bausteine`),
        h("div", { class: "chips" }, r.devices.map((name) => h("span", { class: "chip" }, name))));
    }
    if (!r.connected) result.append(h("p", { class: "hint" }, "Der Miniserver ist gerade nicht verbunden. Gezeigt wird der letzte bekannte Stand."));
    result.append(h("p", { class: "hint" }, r.reason ? `Es wurde nichts ausgeführt. Weg: ${r.reason}.` : "Es wurde nichts ausgeführt."));
  }

  // -------------------------------------------------------------- examples
  const search = h("input", { class: "input device-search", type: "search", placeholder: "Suchen: Licht, Timer, Liste", "aria-label": "Beispiele durchsuchen" });
  const count = h("span", {}, "Beispiele");
  const topicsBox = h("div", { class: "grid help-topics" });
  let topics = null;

  function draw() {
    if (!topics) return;
    const words = search.value.toLocaleLowerCase("de").split(/\s+/).filter(Boolean);
    const hit = (topic, text) => words.every((w) => `${topic.title} ${text}`.toLocaleLowerCase("de").includes(w));
    clear(topicsBox);
    let shown = 0;
    for (const topic of topics) {
      const list = topic.sentences.filter((text) => hit(topic, text));
      if (!list.length) continue;
      shown += list.length;
      topicsBox.append(h("section", { class: "help-topic" }, h("h3", {}, topic.title), topic.hint ? h("p", { class: "hint" }, topic.hint) : null,
        h("ul", {}, list.map((text) => h("li", {}, h("button", { type: "button", title: "Ausprobieren, ohne zu schalten", on: { click: () => pick(text) } }, `„${text}“`))))));
    }
    count.textContent = words.length ? `Beispiele · ${shown} gefunden` : "Beispiele";
    if (!shown) topicsBox.append(h("p", { class: "muted" }, "Dazu gibt es kein Beispiel. Den Satz oben einfach ausprobieren."));
  }

  function pick(text) {
    attempt(text);
    tryCard.scrollIntoView({ block: "nearest" });
  }

  search.addEventListener("input", draw);
  root.append(h("div", { class: "grid agenda-main" }, tryCard,
    h("section", { class: "card" }, h("div", { class: "card-title" }, count, search), topicsBox)));

  async function load() {
    try {
      ({ topics } = await ctx.api("/examples"));
      draw();
    } catch (err) {
      if (!topics) clear(topicsBox).append(h("p", { class: "error-text" }, err.message));
    }
    if (area) return;
    try {
      const { areas } = await ctx.api("/areas");
      if (areas.length < 2) return;
      area = selectEl(areas.map((a) => ({ value: a.id, label: a.name })), areas[0].id, { "aria-label": "Bereich, in dem gesprochen wird" });
      clear(areaBox).append(area);
    } catch { /* The first area is used. */ }
  }

  load();
  return {
    onLive: (msg) => {
      if (msg.type === "connection" && msg.online) load();
    },
  };
}
