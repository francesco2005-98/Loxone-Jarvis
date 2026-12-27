import { busy, card, clear, confirmDialog, h, pageHead, said, toast } from "../dom.js";

// One colour per step, the same in the bar, the legend and the details.
const COLORS = {
  pause: "#6f6c66",
  stt: "#5fa8d3",
  gemini: "var(--gold)",
  local: "#b9d36a",
  tts: "#c58af9",
  upload: "#e59a4f",
  server: "#e5634f",
};
const FILTERS = [
  { id: "all", label: "Alle" },
  { id: "slow", label: "Langsam" },
  { id: "gemini", label: "Über Gemini" },
  { id: "local", label: "Lokal" },
  { id: "drop", label: "Ohne Ergebnis" },
];
const HINTS = {
  pause: "Jarvis wartet diese Zeit auf Stille, bevor ein Satz als beendet gilt. Einstellbar auf der KI-Seite unter „Satzende nach“.",
  stt: "Die lokale Spracherkennung. Lange Zeiten deuten auf einen ausgelasteten Server oder ein größeres Erkennungsmodell hin.",
  gemini: "Wartezeit auf Google bis zum ersten sprechbaren Satz. Websuche, mehrere Anfragen und höheres Nachdenken verlängern sie.",
  local: "Zuordnen von Raum, Gerät und Stimme sowie das Senden an den Miniserver.",
  tts: "Piper erzeugt die Stimme. Schon einmal gesprochene Sätze kommen aus dem Zwischenspeicher.",
  upload: "Die Sprachdatei wird zum Audioserver übertragen.",
  server: "Vom Auftrag an den Audioserver bis zum gemeldeten Wiedergabestart.",
};

function seconds(ms) {
  if (ms === null || ms === undefined) return "–";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} s`;
}

function clockTime(ts) {
  const date = new Date(ts * 1000);
  const time = date.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return date.toDateString() === new Date().toDateString() ? time : `${date.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" })} ${time}`;
}

export default function logsPage(view, ctx) {
  const root = h("div", { class: "page" });
  view.append(root);

  let entries = [];
  let summary = null;
  let trouble = [];
  let filter = "all";
  let labels = {};
  let order = Object.keys(COLORS);
  const open = new Set();
  let reload = null;

  const clearBtn = h("button", { class: "btn small danger", type: "button" }, "Leeren");
  const refreshBtn = h("button", { class: "btn small", type: "button" }, "Aktualisieren");
  root.append(pageHead("Wo die Zeit bleibt. Jeder Sprachbefehl mit seinen Schritten.", h("div", { class: "row" }, refreshBtn, clearBtn)));

  const stat = (label) => {
    const value = h("span", { class: "huge" }, "–");
    const unit = h("span", { class: "unit" });
    return { el: card(null, h("div", { class: "label" }, label), h("div", { class: "value" }, value, unit)), value, unit };
  };
  const stMedian = stat("Typische Antwortzeit");
  const stP90 = stat("9 von 10 schneller als");
  const stSlow = stat("Langsame Befehle");
  const stGemini = stat("Über Gemini");
  for (const s of [stMedian, stP90, stSlow, stGemini]) s.el.classList.add("stat");
  root.append(h("div", { class: "grid stats logs-stats" }, stMedian.el, stP90.el, stSlow.el, stGemini.el));

  const chips = h("div", { class: "chips" });
  const legend = h("div", { class: "logs-legend" });
  const cause = h("p", { class: "hint logs-cause" });
  const list = h("div", { class: "logs-list" });
  const foot = h("p", { class: "hint" });
  root.append(h("div", { class: "grid logs-main" }, card("Verlauf", h("div", { class: "row wrap between" }, chips, legend), cause, list, foot)));

  // Sentences that keep failing. The list is only worth its place when there is something on it.
  const failing = h("div", { class: "logs-list" });
  const copyBtn = h("button", { class: "btn small", type: "button" }, "Liste kopieren");
  const failingCard = card("Woran es hakt",
    h("p", { class: "hint" }, "Sätze, die gleich noch einmal gesagt werden mussten, und Hausbefehle, die den langsamen Weg über Gemini nahmen. „Prüfen“ zeigt, ob Jarvis den Satz inzwischen selbst versteht, ohne etwas zu schalten."),
    failing, h("div", { class: "row" }, copyBtn));
  const failingBox = h("div", { class: "grid logs-main", hidden: true }, failingCard);
  root.querySelector(".logs-main").before(failingBox); // Above the history, which can be hundreds of lines long.
  const WHY = { again: "Musste wiederholt werden", detour: "Ging über Gemini" };

  function renderTrouble() {
    failingBox.hidden = !trouble.length;
    clear(failing);
    for (const item of trouble) {
      const result = h("p", { class: "hint", role: "status" });
      const check = h("button", { class: "btn small", type: "button" }, "Prüfen");
      check.addEventListener("click", () => busy(check, async () => {
        try {
          const r = await ctx.api("/understand", { method: "POST", body: { text: item.text, area: item.area_id || null } });
          result.textContent = r.path === "lokal"
            ? `Geht jetzt sofort im Haus: „${r.reply}“${r.devices.length ? ` (${r.devices.join(", ")})` : ""}`
            : r.path === "gemini" ? "Geht weiterhin an Gemini." : "Diesen Satz würde Jarvis nicht auf sich beziehen.";
        } catch (e) {
          result.textContent = e.message;
        }
      }));
      const detail = item.why === "again" ? `Danach: „${item.then}“` : `Ausgeführt: ${item.actions.join(", ")}`;
      failing.append(h("div", { class: "logs-row" },
        h("div", { class: "row wrap between" },
          h("div", { class: "logs-head static" },
            h("span", { class: "what" }, h("span", { class: "said" }, said(`„${item.text}“`)), h("span", { class: "reply" }, said(detail)))),
          h("span", { class: "chip" }, `${WHY[item.why]} · ${item.count}×`), check),
        result));
    }
  }

  copyBtn.addEventListener("click", async () => {
    const text = trouble.map((t) => `${t.count}x ${WHY[t.why]}: „${t.text}“${t.why === "again" ? ` → „${t.then}“` : ` → ${t.actions.join(", ")}`}`).join("\n");
    try {
      await navigator.clipboard.writeText(text);
      toast("Liste kopiert");
    } catch {
      toast("Kopieren geht nur über die gesicherte Verbindung (https).", "bad");
    }
  });

  function renderChips() {
    clear(chips);
    for (const item of FILTERS) {
      chips.append(
        h("span", {
          class: `chip pick ${filter === item.id ? "on" : ""}`, role: "button", tabindex: "0",
          on: {
            click: () => { filter = item.id; render(); },
            keydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); filter = item.id; render(); } },
          },
        }, item.label),
      );
    }
  }

  function renderLegend() {
    clear(legend);
    for (const key of order) {
      legend.append(h("span", { class: "logs-key", title: HINTS[key] || "" }, h("i", { style: { background: COLORS[key] || "#888" } }), labels[key] || key));
    }
  }

  function renderSummary() {
    if (!summary) return;
    const slowMs = summary.slow_ms || 3000;
    stMedian.value.textContent = summary.count ? seconds(summary.median_ms).replace(/ (ms|s)$/, "") : "–";
    stMedian.unit.textContent = summary.count ? (summary.median_ms < 1000 ? "ms" : "Sekunden") : "";
    stP90.value.textContent = summary.count ? seconds(summary.p90_ms).replace(/ (ms|s)$/, "") : "–";
    stP90.unit.textContent = summary.count ? (summary.p90_ms < 1000 ? "ms" : "Sekunden") : "";
    stSlow.value.textContent = summary.count ? String(summary.slow) : "–";
    stSlow.unit.textContent = summary.count ? `von ${summary.count}, ab ${slowMs / 1000} s` : "";
    stGemini.value.textContent = summary.count ? String(Math.round((summary.gemini / summary.count) * 100)) : "–";
    stGemini.unit.textContent = summary.count ? "Prozent" : "";
    const reasons = Object.entries(summary.slow_because || {}).sort((a, b) => b[1] - a[1]);
    const slowText = reasons.length
      ? `Bei langsamen Befehlen dauert am häufigsten am längsten: ${reasons.slice(0, 3).map(([key, n]) => `${labels[key] || key} (${n}×)`).join(", ")}.`
      : summary.count ? "Kein Befehl hat bisher länger als die Schwelle gebraucht." : "";
    // Wake-ups that led to nothing in the last day, with the most frequent reason.
    const since = Date.now() / 1000 - 86400;
    const lost = entries.filter((e) => e.kind === "drop" && e.ts >= since);
    const why = {};
    for (const e of lost) {
      const reason = (e.notes || [])[0] || "ohne Angabe";
      why[reason] = (why[reason] || 0) + 1;
    }
    const top = Object.entries(why).sort((a, b) => b[1] - a[1])[0];
    const lostText = lost.length ? `${lost.length} Auslösungen ohne Ergebnis in den letzten 24 Stunden, am häufigsten: ${top[0]} (${top[1]}×).` : "";
    cause.textContent = [slowText, lostText].filter(Boolean).join(" ");
    const kb = Math.max(1, Math.round((summary.bytes || 0) / 1024));
    foot.textContent = `${summary.rows} von höchstens ${summary.max_rows} Einträgen gespeichert, rund ${kb} kB. Älteres als ${summary.retention_days} Tage wird gelöscht. Gemessen wird vom Ende des Satzes bis zum ersten Ton der Antwort.`;
  }

  function matches(entry) {
    if (filter === "all") return true;
    if (filter === "drop") return entry.kind === "drop";
    if (entry.kind === "drop") return false;
    if (filter === "slow") return entry.total_ms >= ((summary && summary.slow_ms) || 3000);
    if (filter === "gemini") return entry.path !== "local";
    return entry.path === "local";
  }

  function bar(entry) {
    const total = Math.max(1, entry.total_ms || 0);
    const el = h("div", { class: "logs-bar", role: "img", "aria-label": "Zeitaufteilung" });
    for (const key of order) {
      const ms = (entry.steps || {})[key];
      if (!ms) continue;
      el.append(h("span", { style: { width: `${Math.max(1.5, (ms / total) * 100)}%`, background: COLORS[key] || "#888" }, title: `${labels[key] || key}: ${seconds(ms)}` }));
    }
    return el;
  }

  function details(entry) {
    const total = Math.max(1, entry.total_ms || 0);
    const rows = order
      .filter((key) => (entry.steps || {})[key])
      .map((key) => {
        const ms = entry.steps[key];
        return h("div", { class: `logs-step ${entry.slowest === key ? "worst" : ""}` },
          h("i", { style: { background: COLORS[key] || "#888" } }),
          h("span", { class: "n" }, labels[key] || key),
          h("span", { class: "v" }, seconds(ms)),
          h("span", { class: "p" }, `${Math.round((ms / total) * 100)} %`),
          h("span", { class: "h" }, HINTS[key] || ""));
      });
    const notes = (entry.notes || []).map((note) => h("li", {}, note));
    return h("div", { class: "logs-details" },
      rows,
      notes.length ? h("ul", { class: "logs-notes" }, notes) : null,
      (entry.actions || []).length ? h("p", { class: "hint" }, `Ausgeführt: ${entry.actions.join(", ")}`) : null);
  }

  function row(entry) {
    const id = `${entry.ts}`;
    const slowMs = (summary && summary.slow_ms) || 3000;
    const speed = entry.kind === "drop" ? "none" : entry.total_ms >= slowMs ? "slow" : entry.total_ms >= slowMs / 2 ? "mid" : "fast";
    const paths = (summary && summary.paths) || {};
    const head = h("button", { class: "logs-head", type: "button", "aria-expanded": open.has(id) ? "true" : "false" },
      h("span", { class: "when" }, clockTime(entry.ts), h("small", {}, [entry.area, entry.source].filter(Boolean).join(" · "))),
      h("span", { class: "what" },
        h("span", { class: "said" }, entry.text ? said(`„${entry.text}“`) : entry.kind === "drop" ? "Weckwort ohne Satz" : "Kein Satz erkannt"),
        h("span", { class: "reply" }, entry.kind === "drop" ? (entry.notes || [])[0] || "" : entry.reply ? said(entry.reply) : "Keine gesprochene Antwort")),
      h("span", { class: "path" }, paths[entry.path] || entry.path),
      h("span", { class: `total ${speed}` }, entry.kind === "drop" && !entry.total_ms ? "–" : seconds(entry.total_ms)));
    const item = h("div", { class: `logs-row ${open.has(id) ? "open" : ""} ${entry.kind === "drop" ? "drop" : ""}` }, head, bar(entry));
    if (open.has(id)) item.append(details(entry));
    head.addEventListener("click", () => {
      if (open.has(id)) open.delete(id);
      else open.add(id);
      render();
    });
    return item;
  }

  function render() {
    renderChips();
    renderLegend();
    renderSummary();
    clear(list);
    const shown = entries.filter(matches).slice(0, 300);
    if (!shown.length) {
      list.append(h("p", { class: "muted small" }, entries.length ? "Kein Eintrag passt zu diesem Filter." : "Noch keine Sprachbefehle aufgezeichnet. Der nächste Satz an Jarvis erscheint hier."));
      return;
    }
    for (const entry of shown) list.append(row(entry));
  }

  async function load() {
    try {
      const data = await ctx.api("/logs?limit=1200");
      entries = data.entries;
      summary = data.summary;
      // Drawn again only when it changed, so that the result of a check stays readable.
      const changed = JSON.stringify(data.trouble || []) !== JSON.stringify(trouble);
      trouble = data.trouble || [];
      if (changed) renderTrouble();
      labels = Object.fromEntries((summary.steps || []).map((s) => [s.key, s.label]));
      order = (summary.steps || []).map((s) => s.key);
      render();
    } catch (e) {
      toast(e.message, "bad");
    }
  }

  refreshBtn.addEventListener("click", () => busy(refreshBtn, load));
  clearBtn.addEventListener("click", async () => {
    if (!(await confirmDialog("Logs leeren", "Alle aufgezeichneten Sprachbefehle und ihre Zeiten werden gelöscht.", "Leeren"))) return;
    try {
      await ctx.api("/logs", { method: "DELETE" });
      open.clear();
      await load();
    } catch (e) {
      toast(e.message, "bad");
    }
  });

  load();
  return {
    onLive(msg) {
      if (msg.type === "hello") load(); // Sentences spoken while the connection was gone.
      if (msg.type !== "voicelog") return;
      entries.unshift(msg.entry);
      render();
      // The key figures come from the server; one refresh shortly after a burst is enough.
      clearTimeout(reload);
      reload = setTimeout(load, 4000);
    },
    destroy() {
      clearTimeout(reload);
    },
  };
}
