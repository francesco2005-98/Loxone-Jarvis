import { busy, card, confirmDialog, form, h, timeAgo, toast, toggle } from "./dom.js";

// Jarvis asks GitHub for a new tested version and Coolify in the house to deploy it.
export function updateCard(ctx) {
  const state = h("p", { class: "hint", role: "status" }, "–");
  const url = h("input", { class: "input", maxlength: 400, spellcheck: "false", autocomplete: "off", placeholder: "http://192.168.1.10:8000/api/v1/deploy?uuid=…&force=false", "aria-label": "Deploy-Webhook von Coolify" });
  const token = h("input", { class: "input", type: "password", maxlength: 500, autocomplete: "off", "aria-label": "API-Token von Coolify" });
  const auto = toggle(true, () => {}, { label: "Automatisch aktualisieren" });
  const save = h("button", { class: "btn primary", type: "button" }, "Speichern");
  const look = h("button", { class: "btn", type: "button" }, "Nach neuer Version sehen");
  const now = h("button", { class: "btn", type: "button" }, "Jetzt neu bauen");
  const fields = form(save, url, token, auto);

  function show(s) {
    look.disabled = now.disabled = !s.ready;
    const lines = [];
    if (!s.ready) lines.push("Noch nicht eingerichtet. Es fehlen Webhook und Token aus Coolify.");
    else if (s.error) lines.push(`${s.error}.`);
    else if (!s.checked_at) lines.push("Eingerichtet, die erste Prüfung läuft gleich.");
    else if (s.testing) lines.push(`Version ${s.latest} liegt auf GitHub und wird dort noch getestet.`);
    else if (s.latest === s.deployed || s.latest === s.running) lines.push(`Auf dem neuesten Stand (${s.latest}).`);
    else lines.push(`Version ${s.latest} ist bereit${s.auto ? " und wird eingespielt, sobald eine Minute lang niemand spricht" : ""}.`);
    if (s.deployed_at) lines.push(`Zuletzt ${timeAgo(s.deployed_at)} an Coolify übergeben.`);
    state.textContent = lines.join(" ");
  }

  async function load() {
    const [settings, update] = await Promise.all([ctx.api("/settings"), ctx.api("/update")]);
    fields.put(url, settings.values["deploy.url"]);
    fields.put(auto, settings.values["deploy.auto"]);
    token.placeholder = settings.secrets["coolify.token"] ? "•••• gespeichert, nur zum Ändern ausfüllen" : "Token mit dem Recht „deploy“";
    fields.ready();
    show(update);
  }

  save.addEventListener("click", () =>
    busy(save, async () => {
      try {
        await ctx.api("/settings", { method: "PUT", body: { values: { "deploy.url": url.value.trim(), "deploy.auto": auto.querySelector("input").checked } } });
        if (token.value.trim()) await ctx.api("/secrets", { method: "PUT", body: { key: "coolify.token", value: token.value.trim() } });
        token.value = "";
        fields.saved();
        toast("Aktualisierung gespeichert");
        await load();
      } catch (e) {
        toast(e.message, "bad");
      }
    }),
  );
  look.addEventListener("click", () =>
    busy(look, async () => {
      try {
        show(await ctx.api("/update/check", { method: "POST" }));
      } catch (e) {
        toast(e.message, "bad");
      }
    }),
  );
  now.addEventListener("click", async () => {
    if (!(await confirmDialog("Jetzt neu bauen", "Coolify baut die neueste Version. Während des Neustarts ist die Sprachsteuerung kurz weg.", "Neu bauen"))) return;
    await busy(now, async () => {
      try {
        show(await ctx.api("/update/deploy", { method: "POST" }));
        toast("Coolify baut die neue Version");
      } catch (e) {
        toast(e.message, "bad");
      }
    });
  });
  load().catch((e) => (state.textContent = e.message));

  return card(
    "Aktualisierung · Coolify",
    h("div", { class: "kv" },
      h("div", { class: "label" }, "Deploy-Webhook"),
      h("div", { class: "stack" }, url, h("div", { class: "hint" }, "In Coolify bei der Anwendung unter „Webhooks“ kopieren. Statt localhost die Adresse des Servers im Heimnetz eintragen.")),
      h("div", { class: "label" }, "API-Token"),
      h("div", { class: "stack" }, token, h("div", { class: "hint" }, "In Coolify unter „Keys & Tokens“ anlegen, das Recht „deploy“ genügt. Er wird verschlüsselt gespeichert und nur an diese Adresse gesendet.")),
      h("div", { class: "label" }, "Automatisch"),
      h("div", { class: "stack" }, auto, h("div", { class: "hint" }, "Alle fünf Minuten fragt der Server bei GitHub nach. Eingespielt wird nur, was dort alle Tests bestanden hat, und nie mitten im Gespräch."))),
    state,
    h("div", { class: "row", style: { "flex-wrap": "wrap" } }, look, now, h("span", { class: "spacer" }), save),
  );
}
