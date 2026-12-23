import { busy, card, clear, confirmDialog, countUp, form, h, number, pageHead, pill, redraw, selectEl, svg, timeAgo, toast, toggle } from "../dom.js";

const GROUPS = [
  { id: "light", label: "Licht", unit: "Kreise", count: (c) => c.light },
  { id: "climate", label: "Klima", unit: "Zonen", count: (c) => c.climate },
  { id: "shading", label: "Beschattung", unit: "Bausteine", count: (c) => c.shading },
  { id: "scenes", label: "Szenen", unit: "verfügbar", count: (c) => c.scenes },
];
const EXTRA = [
  { id: "gate", label: "Tore" },
  { id: "alarm", label: "Alarm" },
  { id: "window", label: "Fenster" },
  { id: "sensor", label: "Sensoren" },
  { id: "other", label: "Sonstiges" },
  { id: "custom", label: "Projektbausteine" },
];

function rightsText(rights) {
  if (!rights) return "–";
  const parts = [];
  if (rights & 4) parts.push("App");
  if (rights & 2) parts.push("Web");
  if (rights & 1) parts.push("Admin!");
  return `Lesen & Steuern (${parts.join(", ") || rights})`;
}

export default function loxonePage(view, ctx) {
  const root = h("div", { class: "page" });
  view.append(root);
  root.append(pageHead("Dein Miniserver. Deine Räume. Eine nahtlose Verbindung."));

  let controls = [];
  const areaForSample = h("select", { class: "select", "aria-label": "Diagnosebereich" });
  const sourceForSample = h("select", { class: "select", "aria-label": "Mikrofonquelle" },
    h("option", {value: "esp"}, "ESP-Mikrofon"), h("option", {value: "browser"}, "Browser"));
  const sampleState = h("span");
  const sampleBox = h("p");
  async function openSample() {
    const blob = await (await ctx.api("/voice/sample.wav", { raw: true })).blob();
    const url = URL.createObjectURL(blob);
    sampleBox.replaceChildren(h("audio", { controls: true, src: url }), " ", h("a", { href: url, download: "sprachdiagnose.wav" }, "Speichern"));
  }
  const sampleAction = (label, method) => h("button", {class: "btn small", type: "button", on: {click: async () => {
    try {
      const state = await ctx.api("/voice/sample", {method,
        ...(method === "POST" ? {body: {area: areaForSample.value, source: sourceForSample.value}} : {})});
      sampleState.textContent = state.expires
        ? (state.available ? "Aufnahme verfügbar bis " : "Wartet auf eine Äußerung bis ") + new Date(state.expires * 1000).toLocaleTimeString("de-DE")
        : "Keine Aufnahme aktiviert.";
    } catch (e) { toast(e.message, "bad"); }
  }}}, label);
  const diagnosis = h("details", {class: "diagnosis"}, h("summary", {}, "Sprachdiagnose"),
    h("p", {}, "Eine angesprochene Äußerung im gewählten Bereich aufnehmen. Aktivierung gilt 60 Sekunden. Maximal 15 Sekunden Audio, zehn Minuten im Arbeitsspeicher. Zugriff nur nach Anmeldung."),
    areaForSample, sourceForSample, h("div", {class: "row wrap"}, sampleAction("Einmal aufnehmen", "POST"), sampleAction("Status", "GET"),
    sampleAction("Löschen", "DELETE"), h("button", {class: "btn small", type: "button", on: {click: openSample}}, "Aufnahme anhören")), sampleState, sampleBox,
    h("p", {}, h("a", {href: "/api/voice/traces", download: "sprachdiagnose.json"}, "Letzte 512 Sprachvorgänge exportieren")),
    h("p", {}, h("a", {href: "/api/loxone/controls", download: "haus-inventar.json"}, "Bausteine und erlaubte Aktionen exportieren")));
  diagnosis.addEventListener("toggle", async () => {
    if (diagnosis.open && !areaForSample.options.length) {
      try {
        const {areas} = await ctx.api("/areas");
        for (const a of areas) areaForSample.append(h("option", {value: a.id}, a.name));
      } catch (e) { toast(e.message, "bad"); }
    }
  });
  let selected = null;
  let data = null;

  // --------------------------------------------------------------- left
  const statusPill = h("span", {}, pill("Verbinde", "dim"));
  const msName = h("div", { class: "muted" }, "Miniserver");
  const host = h("input", { class: "input", maxlength: 120, placeholder: "192.168.1.20" });
  const user = h("input", { class: "input", maxlength: 64, placeholder: "jarvis" });
  const password = h("input", { class: "input", type: "password", autocomplete: "off", placeholder: "Passwort neu setzen" });
  const pwState = h("span", { class: "hint" }, "");
  const tls = toggle(false, () => {}, { label: "TLS" });
  const connect = h("button", { class: "btn primary", type: "button" }, "Verbinden");
  const info = h("div", { class: "stack", style: { "margin-top": "16px" } });
  const left = h(
    "section",
    { class: "card" },
    h("div", { class: "card-title" }, "Miniserver / Gateway"),
    statusPill,
    h("div", { class: "huge", style: { "margin-top": "16px" } }, "Loxone"),
    msName,
    h("hr", { class: "sep" }),
    h("div", { class: "stack" }, h("div", { class: "label" }, "Adresse"), host, h("div", { class: "label" }, "Benutzer ohne Admin-Recht"), user, h("div", { class: "label" }, "Passwort"), password, pwState, h("div", { class: "row" }, tls, h("span", { class: "small muted" }, "HTTPS/WSS (Gen 2, Zertifikat wird nicht geprüft)"))),
    h("div", { class: "row", style: { "margin-top": "14px" } }, h("span", { class: "spacer" }), connect),
    info,
  );

  // --------------------------------------------------------- topology
  const topo = h("div", { class: "topology" });
  const nodes = {};
  const right = h("section", { class: "card" }, h("div", { class: "card-title" }, h("span", {}, "Live Topologie / Smart Home"), h("span", { class: "chips" }, EXTRA.map((g) => h("button", { class: "btn small", type: "button", on: { click: () => select(g.id) } }, g.label)))), topo);
  root.append(h("div", { class: "grid lox-grid" }, left, right));

  // --------------------------------------------------------- utterance
  const utter = h("div", { class: "utterance" }, "Noch kein Satz verstanden.");
  const utterResult = h("span", {}, "");
  const series = h("div", { class: "hint" }, "");
  const utterMeta = h("div", { class: "hint" }, "");
  root.append(h("div", { class: "grid", style: { "margin-top": "clamp(14px, 1.2vw, 24px)" } }, h("section", { class: "card" }, h("div", { class: "card-title" }, h("span", {}, "Voice → Intent → Action"), utterResult), utter, utterMeta, series)));

  // ------------------------------------------------------------ devices
  const devicesBox = h("div", {});
  const devicesTitle = h("span", {}, "Bausteine");
  const search = h("input", { class: "input device-search", type: "search", placeholder: "Suchen: Name, Raum, Sprechweise", "aria-label": "Bausteine durchsuchen" });
  search.addEventListener("input", () => renderDevices());
  const bulkOn = h("button", { class: "btn small", type: "button" }, "Alle freigeben");
  const bulkOff = h("button", { class: "btn small", type: "button" }, "Alle sperren");
  const structureLink = h("a", { class: "btn small", href: "/api/loxone/structure", download: "jarvis-loxone-struktur.json" }, "Struktur herunterladen");
  const devicesCard = h(
    "section",
    { class: "card", style: { "margin-top": "clamp(14px, 1.2vw, 24px)" } },
    h("div", { class: "card-title" }, devicesTitle, h("span", { class: "row wrap" }, search, bulkOn, bulkOff, structureLink)),
    h("p", { class: "hint" }, "Nur freigegebene Bausteine sieht Gemini, und nur diese schaltet Jarvis. Sprechweisen sind weitere Namen, z. B. „indirekte Beleuchtung am Fernseher“. Tore, Alarm und Schlösser verlangen ein gesprochenes Ja."),
    devicesBox,
  );
  root.append(devicesCard);

  // ------------------------------------------------- audioserver & mcp
  const asHost = h("input", { class: "input", maxlength: 400, placeholder: "automatisch aus dem Miniserver" });
  const asState = h("span", {}, pill("–", "dim"));
  const asList = h("div", { class: "stack" });
  const asSave = h("button", { class: "btn", type: "button" }, "Speichern & prüfen");
  const mcpUrl = h("input", { class: "input", maxlength: 300, placeholder: "http://192.168.1.30:PORT/mcp" });
  const mcpState = h("div", { class: "hint" }, "");
  const mcpSave = h("button", { class: "btn", type: "button" }, "Speichern & prüfen");
  root.append(
    h(
      "div",
      { class: "grid lower" },
      card(
        "Audioserver",
        h("div", { class: "stack" }, h("div", { class: "row between" }, h("span", { class: "label" }, "Audioserver"), asState), asList, h("span", { class: "label" }, "Adressen (optional)"), asHost, h("p", { class: "hint" }, "Jarvis übernimmt alle Audioserver aus dem Miniserver und spricht jede Zone über ihren eigenen Server an. Leer lassen, außer die Adressen aus Loxone Config sind von hier nicht erreichbar. Dann alle Adressen mit Komma getrennt eintragen. Jarvis meldet sich mit dem Token des Miniserver-Benutzers an und spielt Antworten als Durchsage. Musik läuft danach weiter."), h("div", { class: "row" }, h("span", { class: "spacer" }), asSave)),
      ),
      card(
        "Loxone Config · MCP-Server",
        h("div", { class: "stack" }, mcpUrl, mcpState, h("p", { class: "hint" }, "In Loxone Config in der Titelleiste den MCP-Server einschalten und die angezeigte Adresse hier eintragen. Config bleibt auf einem Rechner im Haus offen. Jede Änderung sagt Jarvis vorher an und wartet auf dein Ja."), h("div", { class: "row" }, h("span", { class: "spacer" }), mcpSave)),
      ),
    ),
  );

  const linkForm = form(connect, host, user, tls);
  const asForm = form(asSave, asHost);
  const mcpForm = form(mcpSave, mcpUrl);

  // ------------------------------------------------------------ render
  function renderTopology(counts) {
    clear(topo);
    const w = topo.clientWidth || 800;
    const narrow = w < 640; // No room for a drawing: the four groups become a plain grid.
    topo.classList.toggle("compact", narrow);
    const hh = topo.clientHeight || 360;
    const cx = w / 2;
    const cy = hh / 2;
    const nodeW = Math.min(230, Math.max(150, w * 0.2));
    const positions = [
      { x: w * 0.06, y: hh * 0.12 },
      { x: w * 0.94 - nodeW, y: hh * 0.12 },
      { x: w * 0.06, y: hh * 0.62 },
      { x: w * 0.94 - nodeW, y: hh * 0.62 },
    ];
    const canvas = svg("svg", { viewBox: `0 0 ${w} ${hh}` });
    const r = Math.min(w, hh) * 0.16;
    canvas.append(
      svg("circle", { class: "ring", cx, cy, r: r * 1.25, "stroke-opacity": 0.18 }),
      svg("circle", { class: "ring", cx, cy, r, "stroke-opacity": 0.7, "stroke-width": 1.5 }),
      svg("circle", { class: "ring", cx, cy, r: r * 0.8, "stroke-opacity": 0.25 }),
    );
    GROUPS.forEach((g, i) => {
      const p = positions[i];
      const nx = i % 2 === 0 ? p.x + nodeW : p.x;
      const ny = p.y + 34;
      const ang = Math.atan2(ny - cy, nx - cx);
      const link = svg("path", { class: "link", d: `M ${cx + Math.cos(ang) * r} ${cy + Math.sin(ang) * r} L ${nx} ${ny}` });
      link.style.setProperty("animation-delay", `${0.15 * i}s`);
      canvas.append(link);
    });
    topo.append(canvas, h("div", { class: "hub" }, h("div", { class: "w" }, "JARVIS"), h("div", { class: "label" }, "Gateway")));
    GROUPS.forEach((g, i) => {
      const p = positions[i];
      const value = h("span", {}, "0");
      const node = h(
        "button",
        { class: `node ${selected === g.id ? "active" : ""}`, type: "button", style: narrow ? {} : { left: `${p.x}px`, top: `${p.y}px`, width: `${nodeW}px`, "animation-delay": `${0.1 * i}s` } },
        h("div", { class: "label" }, g.label),
        h("div", { class: "v" }, value, ` ${g.unit}`),
      );
      node.addEventListener("click", () => select(g.id === "scenes" ? "light" : g.id));
      topo.append(node);
      nodes[g.id] = node;
      countUp(value, g.count(counts));
    });
  }

  function renderInfo(d) {
    clear(info);
    const row = (label, value) => h("div", {}, h("div", { class: "label" }, label), h("div", { style: { "margin-top": "4px" } }, value));
    info.append(
      row("Verbindung", `Lokal / ${d.tls ? "WSS" : "WebSocket"}`),
      row("Datenpunkte", `${number(d.datapoints)} synchronisiert`),
      row("Letzter Sync", timeAgo(d.last_sync)),
      row("Berechtigungen", rightsText(d.rights)), diagnosis,
    );
    if (d.rights & 1) info.append(h("div", { class: "notice" }, "Dieser Benutzer hat Admin-Recht. Für Jarvis einen eigenen Benutzer ohne Admin anlegen."));
    if (d.error) info.append(h("div", { class: "error-text" }, d.error));
  }

  function renderStatus(d) {
    const s = d.status;
    statusPill.replaceChildren(s === "verbunden" ? pill("Verbunden", "live") : s === "fehler" ? pill("Fehler", "bad") : pill(s, "dim"));
    msName.textContent = d.name ? `Miniserver · ${d.name}` : "Miniserver · Zuhause";
    const as = d.audioserver;
    asState.replaceChildren(as.status === "verbunden" ? pill("Angemeldet", "live") : pill(as.status, as.error ? "bad" : "dim"));
    const servers = as.servers || [];
    asList.replaceChildren(
      ...(servers.length
        ? servers.map((sv) =>
            h(
              "div",
              { class: "row between" },
              h("div", {}, h("div", {}, sv.name), h("div", { class: "hint" }, sv.host), sv.error && sv.status !== "verbunden" ? h("div", { class: "error-text" }, sv.error) : null),
              sv.status === "verbunden" ? pill("Angemeldet", "live") : pill(sv.status, sv.error ? "bad" : "dim"),
            ),
          )
        : [h("p", { class: "muted small" }, "Noch kein Audioserver gefunden. Erscheint, sobald der Miniserver verbunden ist.")]),
    );
    if (!asHost.value) asHost.placeholder = as.host ? `automatisch: ${as.host}` : "automatisch aus dem Miniserver";
    mcpState.textContent = d.mcp.error ? `Letzter Fehler: ${d.mcp.error}` : "";
  }

  function renderLast(last) {
    if (!last) return;
    if (last.switch_summary) {
      const s = last.switch_summary;
      series.textContent = "Letzte " + s.count + " Aufträge mit Sendeversuch: " + s.under_two + " unter 2 ms, " +
        s.confirmed + " vollständig quittiert. Maximum bis Senden " + s.max_ms.toLocaleString("de-DE") + " ms.";
    }
    utter.textContent = `„${last.text}“`;
    utterResult.replaceChildren(pill(last.actions && last.actions.length ? "Ausgeführt" : "Beantwortet", "live"));
    const t = last.timing || {};
    const sec = (ms) => `${(ms / 1000).toLocaleString("de-DE", { maximumFractionDigits: 1, minimumFractionDigits: 1 })} s`;
    const voice = typeof t.tts === "number" ? [["Stimme", t.tts], ["Audioserver", t.server]] : [["Stimme", t.voice]];
    const parts = [["Erkennung", t.stt], ["Verstehen und Ausführen", t.brain], ...voice].filter(([, ms]) => typeof ms === "number").map(([label, ms]) => `${label} ${sec(ms)}`);
    const ms = (v) => v.toLocaleString("de-DE", { maximumFractionDigits: 2 }) + " ms";
    if (typeof t.dispatch_ms === "number") parts.push("Transkript bis Senden " + ms(t.dispatch_ms));
    if (typeof t.ack_ms === "number") parts.push("Miniserver " + ms(t.ack_ms));
    if (typeof t.speech_to_send_ms === "number") parts.push("Ab erkanntem Wortende ca. " + ms(t.speech_to_send_ms));
    if (typeof t.transcript_to_audio_ms === "number") parts.push("Transkript bis Wiedergabestart " + ms(t.transcript_to_audio_ms));
    utterMeta.textContent = `${last.area} · ${last.actions && last.actions.length ? last.actions.join(", ") : last.reply} · ${parts.length ? parts.join(" · ") : `${last.ms} ms`}`;
  }

  function select(group) {
    selected = group;
    for (const [id, node] of Object.entries(nodes)) node.classList.toggle("active", id === group);
    renderDevices();
    devicesCard.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function lightKind(c, labels) {
    const select = selectEl(
      [
        { value: "auto", label: `Automatisch (${labels[c.kind] || "offen"})` },
        { value: "direct", label: "Direkt" },
        { value: "indirect", label: "Indirekt" },
      ],
      c.light_kind || "auto",
      { class: "select kind-select" },
    );
    select.addEventListener("change", () => saveControl(c, { light_kind: select.value }).then(renderDevices));
    return select;
  }

  function renderDevices() {
    clear(devicesBox);
    const label = [...GROUPS, ...EXTRA].find((g) => g.id === selected);
    devicesTitle.textContent = selected ? `Bausteine · ${label ? label.label : ""}` : "Bausteine";
    // A search looks through the whole house, not only through the group that is open.
    const words = search.value.toLocaleLowerCase("de").split(/\s+/).filter(Boolean);
    const text = (c) => [c.name, c.room, c.type, c.id, ...(c.aliases || [])].join(" ").toLocaleLowerCase("de");
    const list = controls.filter((c) => (words.length ? words.every((w) => text(c).includes(w)) : !selected || c.group === selected));
    bulkOn.disabled = bulkOff.disabled = !selected;
    if (words.length) devicesTitle.textContent = `Bausteine · ${list.length} gefunden`;
    if (!list.length && words.length) {
      devicesBox.append(h("p", { class: "muted small" }, "Nichts gefunden."));
      return;
    }
    if (!list.length) {
      devicesBox.append(h("p", { class: "muted small" }, data && data.status === "verbunden" ? "Keine Bausteine in dieser Gruppe." : "Erscheinen, sobald der Miniserver verbunden ist."));
      return;
    }
    const table = h("table", { class: "controls-table" });
    const COLUMNS = ["Kennung", "Name", "Raum", "Art", "Lichtart", "Zustand", "Freigabe", "Ja nötig", "Sprechweisen"];
    table.append(h("thead", {}, h("tr", {}, COLUMNS.map((t) => h("th", {}, t)))));
    const KIND_LABEL = { direct: "direkt", indirect: "indirekt", unknown: "offen" };
    const body = h("tbody");
    for (const c of list) {
      const aliases = h("div", { class: "chips" });
      const renderAliases = () => {
        clear(aliases);
        for (const alias of c.aliases) {
          aliases.append(h("span", { class: "chip" }, alias, h("button", { type: "button", "aria-label": "entfernen", on: { click: () => saveControl(c, { aliases: c.aliases.filter((a) => a !== alias) }).then(renderAliases) } }, "×")));
        }
        const input = h("input", { class: "input alias-input", placeholder: "+ Sprechweise", maxlength: 60 });
        input.addEventListener("keydown", (e) => {
          if (e.key === "Enter" && input.value.trim()) saveControl(c, { aliases: [...c.aliases, input.value.trim()] }).then(renderAliases);
        });
        if (c.actions.length) aliases.append(h("small", { class: "muted" }, "Aktionen: " + c.actions.join(", ")));
        if (c.configurable_commands && !c.secured) {
          const editor = h("details", {}, h("summary", {}, "Eigene Sprachbefehle"));
          for (const [phrase, command] of Object.entries(c.voice_commands)) {
            const remove = h("button", { type: "button" }, "Entfernen");
            remove.onclick = async () => {
              const next = { ...c.voice_commands };
              delete next[phrase];
              await saveControl(c, { voice_commands: next });
              renderAliases();
            };
            const states = h("select", {}, h("option", { value: "" }, "Ohne Zustandsrückmeldung"),
              ...(c.available_states || []).map(s => h("option", { value: s }, s)));
            const expected = h("input", { type: "number", step: "any", placeholder: "Zielwert" });
            const mapping = c.voice_feedback[phrase];
            states.value = mapping?.state || "";
            expected.value = mapping?.target ?? "";
            const apply = h("button", { type: "button" }, "Rückmeldung speichern");
            apply.onclick = async () => {
              const next = { ...c.voice_feedback };
              if (!states.value) delete next[phrase];
              else if (expected.value !== "" && Number.isFinite(expected.valueAsNumber))
                next[phrase] = {state: states.value, target: expected.valueAsNumber};
              else return toast("Numerischen Zielwert angeben", "bad");
              await saveControl(c, {voice_feedback: next});
              renderAliases();
            };
            editor.append(h("div", {}, phrase + " → " + command + " ", remove, states, expected, apply));
          }
          const words = h("input", { placeholder: "Gesprochener Auftrag", maxlength: 80 });
          const target = h("input", { placeholder: c.group === "custom" ? "Loxone-Befehl dieses Bausteins" : c.native_commands ? "Aktion oder io:Bausteinbefehl" : "Aktion, ggf. mit /Wert", maxlength: 160 });
          const add = h("button", { type: "button" }, "Zuordnen");
          add.onclick = async () => {
            if (!words.value.trim() || !target.value.trim()) return;
            await saveControl(c, { voice_commands: { ...c.voice_commands, [words.value.trim()]: target.value.trim() } });
            renderAliases();
          };
          editor.append(words, target, add);
          aliases.append(editor);
        }
        aliases.append(input);
      };
      renderAliases();
      body.append(
        h(
          "tr",
          {},
          h("td", { class: "id" }, c.id),
          h("td", {}, c.child ? h("span", { class: "muted" }, "↳ ") : null, c.name),
          h("td", { class: "muted" }, c.room || "–"),
          h("td", { class: "muted small" }, c.type),
          h("td", {}, c.group === "light" ? lightKind(c, KIND_LABEL) : h("span", { class: "muted" }, "–")),
          h("td", { class: "small" }, c.state || "–"),
          h("td", {}, c.secured ? h("span", { class: "hint" }, "Visu-Passwort") : toggle(c.allowed, (v) => saveControl(c, { allowed: v }), { label: "Freigabe" })),
          h("td", {}, toggle(c.critical, (v) => saveControl(c, { critical: v }), { label: "Bestätigung", disabled: c.group === "gate" || c.group === "alarm" || c.type === "CentralAlarm" })),
          h("td", {}, aliases),
        ),
      );
    }
    // On a phone the rows turn into blocks, and every value carries its own heading.
    for (const row of body.children) [...row.children].forEach((cell, i) => (cell.dataset.label = COLUMNS[i]));
    table.append(body);
    devicesBox.append(table);
  }

  async function saveControl(c, fields) {
    try {
      const res = await ctx.api(`/loxone/controls/${c.id}`, { method: "PUT", body: fields });
      Object.assign(c, res);
    } catch (e) {
      toast(e.message, "bad");
      renderDevices();
    }
  }

  // ------------------------------------------------------------ actions
  connect.addEventListener("click", () => busy(connect, async () => {
    try {
      await ctx.api("/settings", { method: "PUT", body: { values: { "loxone.host": host.value, "loxone.user": user.value, "loxone.tls": tls.querySelector("input").checked } } });
      linkForm.saved();
      if (password.value) {
        await ctx.api("/secrets", { method: "PUT", body: { key: "loxone.password", value: password.value } });
        password.value = "";
      }
      await ctx.api("/loxone/reconnect", { method: "POST" });
      toast("Verbinde mit dem Miniserver …");
      setTimeout(load, 2500);
    } catch (e) {
      toast(e.message, "bad");
    }
  }));

  const bulk = (allowed) => async () => {
    if (!selected) return;
    if (allowed && (selected === "gate" || selected === "alarm")) {
      const what = selected === "gate" ? "Alle Tore und Türen" : "Alle Alarm-Bausteine";
      if (!(await confirmDialog("Alle freigeben", `${what} lassen sich danach per Sprache bedienen. Jarvis verlangt weiter ein gesprochenes Ja.`, "Freigeben"))) return;
    }
    await ctx.api("/loxone/controls/bulk", { method: "POST", body: { group: selected, allowed } });
    await loadControls();
  };
  bulkOn.addEventListener("click", bulk(true));
  bulkOff.addEventListener("click", bulk(false));

  asSave.addEventListener("click", () => busy(asSave, async () => {
    await ctx.api("/settings", { method: "PUT", body: { values: { "audioserver.host": asHost.value } } });
    asForm.saved();
    const res = await ctx.api("/audioserver/test", { method: "POST" });
    const count = (res.servers || []).length;
    toast(res.ok ? `${count === 1 ? "Audioserver" : `${count} Audioserver`} angemeldet: ${res.host}` : `Audioserver: ${res.error}`, res.ok ? "info" : "bad");
    load();
  }));

  mcpSave.addEventListener("click", () => busy(mcpSave, async () => {
    try {
      await ctx.api("/settings", { method: "PUT", body: { values: { "mcp.url": mcpUrl.value } } });
      mcpForm.saved();
    } catch (e) {
      toast(e.message, "bad");
      return;
    }
    const res = await ctx.api("/mcp/test", { method: "POST" });
    mcpState.textContent = res.ok
      ? `${res.tools} Werkzeuge, davon ${res.read_only} lesend. ${res.save_tool ? `Speichern auf den Miniserver: ${res.save_tool}.` : "Kein Werkzeug zum Speichern auf den Miniserver: Änderungen bleiben im offenen Projekt."}`
      : `Nicht erreichbar: ${res.error}`;
  }));

  // --------------------------------------------------------------- load
  async function loadControls() {
    const res = await ctx.api("/loxone/controls");
    controls = res.controls;
    redraw(devicesBox, renderDevices);
  }

  async function load() {
    try {
      data = await ctx.api("/loxone");
      linkForm.put(host, data.host);
      linkForm.put(user, data.user || "jarvis");
      linkForm.put(tls, data.tls);
      linkForm.ready();
      const settings = await ctx.api("/settings");
      pwState.textContent = settings.secrets["loxone.password"] ? "Passwort gesetzt" : "Kein Passwort gesetzt";
      asForm.put(asHost, settings.values["audioserver.host"]);
      mcpForm.put(mcpUrl, settings.values["mcp.url"]);
      asForm.ready();
      mcpForm.ready();
      renderStatus(data);
      renderInfo(data);
      renderTopology(data.counts);
      renderLast(data.last);
      await loadControls();
    } catch (e) {
      toast(e.message, "bad");
    }
  }

  load();
  return {
    relayout: () => data && renderTopology(data.counts),
    onLive(msg) {
      if (msg.type === "hello") load(); // Also after a lost connection: names, rights and rooms may have changed.
      if (msg.type === "connection" && !msg.online) statusPill.replaceChildren(pill("Keine Verbindung zu Jarvis", "bad"));
      if (msg.type === "utterance") renderLast(msg.utterance);
      if (msg.type === "event" && msg.event.kind === "loxone") load();
    },
  };
}
