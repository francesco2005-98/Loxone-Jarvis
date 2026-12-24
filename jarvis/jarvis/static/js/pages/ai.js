import { busy, card, clear, confirmDialog, form, h, isFriday, named, number, pageHead, persona, said, pill, selectEl, timeAgo, toast, toggle } from "../dom.js";

export default function ai(view, ctx) {
  const root = h("div", { class: "page" });
  view.append(root);
  root.append(pageHead("Sprachmodell, lokale Hausbefehle und Sprachausgabe"));

  // ------------------------------------------------------ Jarvis or Friday
  const WHO = [
    { key: "jarvis", name: "Jarvis", text: "Der britische Butler. Höflich, trocken, mit ruhiger Männerstimme." },
    { key: "friday", name: "Friday", text: "Seine Nachfolgerin. Direkt, locker, mit klarer Frauenstimme." },
  ];
  const whoHint = h("p", { class: "hint", role: "status" }, "Stellt Name, Weckwort, Stimme, Persönlichkeit und Farbe für das ganze Haus um. Stimme, Tempo und System-Prompt darunter gehören immer zur gewählten KI.");
  const who = h("div", { class: "who", role: "radiogroup", "aria-label": "Wer antwortet" });
  for (const { key, name, text } of WHO) {
    const on = persona() === key;
    const button = h("button", { type: "button", role: "radio", "aria-checked": String(on), class: key },
      h("span", { class: "orb" }), h("span", { class: "huge" }, said(name)), h("span", { class: "is" }, on ? "AKTIV" : ""), h("span", { class: "hint" }, text));
    button.addEventListener("click", async () => {
      if (persona() === key) return;
      for (const b of who.children) b.disabled = true;
      try {
        await ctx.api("/settings", { method: "PUT", body: { values: { "assistant.persona": key } } });
        ctx.setPersona(key);
        toast(`${name} übernimmt.`);
      } catch (e) {
        toast(e.message, "bad");
      } finally {
        for (const b of who.children) b.disabled = false;
      }
    });
    who.append(button);
  }
  root.append(h("div", { class: "grid" }, card("Wer antwortet", who, whoHint)));

  // --------------------------------------------------------------- gemini
  const statePill = h("span", {}, pill("Nicht geprüft", "dim"));
  const keyState = h("span", { class: "mask" }, "–");
  const keyInput = h("input", { class: "input", type: "password", autocomplete: "off", placeholder: "Neuen Schlüssel aus Google AI Studio einfügen" });
  const keySave = h("button", { class: "btn", type: "button" }, "Setzen");
  const keyClear = h("button", { class: "btn small danger", type: "button" }, "Schlüssel löschen");
  keyClear.style.setProperty("display", "none");
  const modelSelect = selectEl([], "");
  const fallbackSelect = selectEl([], "auto");
  const prompt = h("textarea", { class: "input", rows: 7, maxlength: 4000 });
  const testBtn = h("button", { class: "btn primary", type: "button" }, "Verbindung prüfen");
  const saveBtn = h("button", { class: "btn", type: "button" }, "Speichern");
  const testResult = h("div", { class: "hint" }, "");

  const gemini = h(
    "section",
    { class: "card gold" },
    h(
      "div",
      { class: "provider" },
      h("div", { class: "badge-letter" }, "G"),
      h("div", { style: { flex: "1" } }, h("div", { class: "row between" }, h("div", { class: "huge" }, "Gemini"), statePill), h("div", { class: "muted" }, "Multimodale Intelligenz · Google")),
    ),
    h("hr", { class: "sep" }),
    h(
      "div",
      { class: "kv" },
      h("div", { class: "label" }, "API-Schlüssel"),
      h("div", { class: "stack" }, h("div", { class: "row between" }, keyState, keyClear), h("div", { class: "row" }, keyInput, keySave)),
      h("div", { class: "label" }, "Modell"),
      h("div", { class: "stack" }, modelSelect, h("div", { class: "hint" }, "Der Verbindungstest prüft das gespeicherte Gemini-Modell.")),
      h("div", { class: "label" }, "Ausweichmodell"),
      h("div", { class: "stack" }, fallbackSelect, h("div", { class: "hint" }, "Antwortet, wenn das Modell sein Kontingent aufgebraucht hat, überlastet ist oder nicht antwortet. Jedes Modell hat bei Google ein eigenes Kontingent.")),
      h("div", { class: "label" }, "System-Prompt"),
      h("div", { class: "stack" }, prompt, h("div", { class: "hint" }, "Persönlichkeit und Ton. Die Sicherheitsregeln hängt Jarvis immer selbst an.")),
    ),
    h("div", { class: "row", style: { "margin-top": "18px" } }, testResult, h("span", { class: "spacer" }), saveBtn, testBtn),
  );

  // --------------------------------------------------------------- voices
  const voiceDe = selectEl([], "");
  const voiceEn = selectEl([], "");
  const speed = h("input", { type: "range", min: "0.7", max: "1.4", step: "0.05" });
  const speedLabel = h("span", { class: "gold-text" }, "");
  const playDe = h("button", { class: "btn small", type: "button" }, "Probehören");
  const playEn = h("button", { class: "btn small", type: "button" }, "Probehören");
  const voiceSave = h("button", { class: "btn", type: "button" }, "Stimmen speichern");
  const voiceHint = h("div", { class: "hint" }, "");
  const voices = card(
    "Stimmen · Piper lokal",
    h(
      "div",
      { class: "kv" },
      h("div", { class: "label" }, "Deutsch"),
      h("div", { class: "row" }, voiceDe, playDe),
      h("div", { class: "label" }, "Englisch"),
      h("div", { class: "row" }, voiceEn, playEn),
      h("div", { class: "label" }, "Tempo"),
      h("div", { class: "row" }, speed, speedLabel),
    ),
    h("p", { class: "hint" }, "Jarvis antwortet mit der Stimme der Sprache, in der du fragst. Die Stimmen liegen im Container, nichts geht ins Netz."),
    voiceHint,
    h("div", { class: "row" }, h("span", { class: "spacer" }), voiceSave),
  );

  root.append(h("div", { class: "grid ai-grid" }, gemini, voices));
  const geminiForm = form(saveBtn, modelSelect, fallbackSelect, prompt);
  const voiceForm = form(voiceSave, voiceDe, voiceEn, speed);

  // ------------------------------------------------------------ tuning
  const slider = (min, max, step, fmt) => {
    const input = h("input", { type: "range", min: String(min), max: String(max), step: String(step) });
    const label = h("span", { class: "gold-text" }, "");
    const update = () => (label.textContent = fmt(Number(input.value)));
    input.addEventListener("input", update);
    return { input, label, update, row: h("div", { class: "row" }, input, label) };
  };
  const endSilence = slider(300, 1500, 50, (v) => `${v} ms`);
  const knownSpeakers = toggle(false, () => {});
  const noticeAreas = h("input", { class: "input", maxlength: 512, placeholder: "Alle Bereiche" });
  const quietFrom = h("input", { type: "number", min: 0, max: 23 });
  const quietUntil = h("input", { type: "number", min: 0, max: 23 });
  const rainSensor = h("input", { class: "input", maxlength: 16, placeholder: "Sensor-Kennung" });
  const freeFollowup = toggle(false, () => {});
  const followup = slider(0, 20, 1, (v) => (v === 0 ? "aus" : `${v} s`));
  const conversation = slider(15, 300, 15, (v) => (v < 60 ? `${v} s` : `${Math.floor(v / 60)} min${v % 60 ? ` ${v % 60} s` : ""}`));
  const declineHours = slider(0, 24, 1, (v) => (v === 0 ? "nicht merken" : `${v} h`));
  const suggestions = selectEl(
    [
      { value: "reserved", label: "Zurückhaltend · nur wenn es klar passt" },
      { value: "active", label: "Aktiv · Gemini auch nach lokalen Befehlen fragen" },
      { value: "off", label: "Aus · keine Gegenfragen" },
    ],
    "reserved",
  );
  const speculative = toggle(false, () => {});
  const fastEnd = toggle(false, () => {});
  const confirmStyle = selectEl(
    [
      { value: "satz", label: `Ganzer Satz · „${isFriday() ? "Alles klar, Boss" : "Sehr wohl, Sir"}. Ich schalte das Licht im Esszimmer ein.“` },
      { value: "kurz", label: `Kurz · „${isFriday() ? "Alles klar, Boss" : "Sehr wohl, Sir"}.“` },
    ],
    "satz",
  );
  const quickToggle = toggle(false, () => {});
  const quietLights = toggle(false, () => {});
  const earlyWake = toggle(false, () => {});
  const thinking = selectEl(
    [
      { value: "auto", label: "Automatisch (Flash minimal, Pro niedrig)" },
      { value: "minimal", label: "Minimal · am schnellsten" },
      { value: "low", label: "Niedrig" },
      { value: "medium", label: "Mittel" },
      { value: "high", label: "Hoch · am gründlichsten" },
    ],
    "auto",
  );
  const phraseList = h("div", { class: "stack" });
  const phraseState = h("div", { class: "hint" }, "");
  const phraseBtn = h("button", { class: "btn small", type: "button" }, "Neu formulieren");
  const tuneSave = h("button", { class: "btn primary", type: "button" }, "Speichern");
  const row = (label, control, hint) => [h("div", { class: "label" }, label), h("div", { class: "stack", style: { gap: "4px" } }, control, hint ? h("div", { class: "hint" }, hint) : null)];
  const tuning = card(
    "Feinabstimmung · Reaktion",
    h(
      "div",
      { class: "kv" },
      ...row("Satzende nach", endSilence.row, "So lange Stille gilt als Satzende, Vorgabe 700 ms. Kürzer antwortet schneller, schneidet aber Sätze mit kurzen Denkpausen ab."),
      ...row("Schnelles Satzende", fastEnd, "Ist ein Befehl vollständig und eindeutig, etwa „Licht im Esszimmer an“, beginnt Jarvis nach 0,4 s Stille statt nach der vollen Satzende-Pause. Nie bei Tor und Alarm. Wer nach „Licht an“ kurz absetzt und dann den Raum nennt, schaltet mit dieser Option das Licht des eigenen Raums."),
      ...row("Bestätigung", confirmStyle, "Wie Jarvis eine Schaltung bestätigt. Fehler und Teilerfolge werden immer vollständig gesagt."),
      ...row("Vorab-Erkennung", speculative, "Bereitet das Transkript in Sprechpausen vor. Bei Schaltbefehlen wartet Jarvis auf das Satzende, damit du dich korrigieren kannst, außer „Schnelles Satzende“ ist eingeschaltet."),
      ...row("Nur bekannte Stimmen", knownSpeakers, "Befehle nur bei erkanntem Stimmprofil verarbeiten. Zuerst unter Übersicht ein Profil aufnehmen. Sehr kurze Antworten können unerkannt bleiben."),
      ...row("Hinweisbereiche", noticeAreas, "Für Regenhinweise und aktive Vorschläge. Bereichsnamen mit Komma trennen. Leer gilt für alle Bereiche."),
      ...row("Ruhezeit ab", quietFrom, "Ortszeit, volle Stunde. Gleiche Anfangs- und Endstunde deaktiviert die Ruhezeit."),
      ...row("Ruhezeit bis", quietUntil, "Erste Stunde, in der Hinweise wieder erlaubt sind."),
      ...row("Regenhinweis", rainSensor, "Kennung eines freigegebenen digitalen Regenkontakts (aktiv = Regen). Bei offenem Fenster einmal im betroffenen Bereich ansagen. Leer lassen zum Abschalten."),
      ...row("Freies Weiterreden", freeFollowup, "Ohne Weckwort nach jeder Antwort weiterreden. Aus: nur nach einer Frage oder einem offenen Hinweis."),
      ...row("Nachfrage-Fenster", followup.row, "So lange hört Jarvis nach einer Antwort ohne erneutes „Jarvis“ zu."),
      ...row("Gespräch endet nach", conversation.row, "So lange nach dem letzten „Jarvis“ gehen Rückfragen ohne Aktivierungswort. Danach, und sobald ein Satz nicht an Jarvis gerichtet ist (Gespräch im Raum, Fernseher), ist wieder ein „Jarvis“ nötig. Der Gesprächsverlauf wird dann geleert."),
      ...row("Sofortantworten", quickToggle, "Licht, Lichtkreise, Stimmungen, Dimmen, Rollos, Uhrzeit und Datum ohne Gemini, in Jarvis' Persönlichkeit."),
      ...row("Licht im Raum still schalten", quietLights, "Bei lokalen Sofortbefehlen am Raummikrofon genügt die sichtbare Änderung. Fehler werden angesagt."),
      ...row("Nachdenken von Gemini", thinking, "Weniger Nachdenken antwortet schneller, mehr hilft bei komplexen Fragen."),
      ...row("Vorschläge & Gegenfragen", suggestions, "Jarvis bietet passende Folgeaktionen an, etwa abends die Rollos zu den Lichtern. Ein einfaches „Ja“ genügt, ausgeführt wird sofort und lokal."),
      ...row("Abgelehnte Vorschläge merken", declineHours.row, "So lange schlägt Jarvis nach einem „Nein“ dasselbe nicht erneut vor."),
      ...row("Live: früh hinhören", earlyWake, "Erkennt „Jarvis“ schon während du sprichst und zeigt sofort, dass jemand zuhört."),
    ),
    h("hr", { class: "sep" }),
    h("div", { class: "row between" }, h("span", { class: "label" }, "So klingen Sofortantworten"), phraseBtn),
    phraseList,
    phraseState,
    h("div", { class: "row", style: { "margin-top": "12px" } }, h("span", { class: "spacer" }), tuneSave),
  );
  root.append(h("div", { class: "grid", style: { "margin-top": "clamp(14px, 1.2vw, 24px)" } }, tuning));

  const tuneForm = form(tuneSave, endSilence.input, knownSpeakers, noticeAreas, quietFrom, quietUntil, rainSensor, freeFollowup,
    followup.input, conversation.input, thinking, suggestions, declineHours.input, speculative, fastEnd, confirmStyle, quickToggle, quietLights, earlyWake);
  let loaded = false;

  function renderPhrases(res) {
    clear(phraseList);
    for (const text of res.examples) phraseList.append(h("div", { class: "notice" }, `„${text}“`));
    phraseState.textContent = res.generated_at
      ? `Von Gemini aus der Persönlichkeit formuliert, ${timeAgo(res.generated_at)}${res.current ? "" : " · Persönlichkeit seitdem geändert, wird neu formuliert"}.`
      : named("Eingebaute Sätze. Mit Gemini-Schlüssel formuliert Jarvis sie aus deiner Persönlichkeit.");
  }

  phraseBtn.addEventListener("click", () =>
    busy(phraseBtn, async () => {
      try {
        renderPhrases(await ctx.api("/phrases/refresh", { method: "POST" }));
        toast("Sofortantworten neu formuliert");
      } catch (e) {
        toast(e.message, "bad");
      }
    }),
  );

  tuneSave.addEventListener("click", () =>
    busy(tuneSave, async () => {
      try {
        await ctx.api("/settings", {
          method: "PUT",
          body: {
            values: {
              "voice.end_silence_ms": Number(endSilence.input.value),
              "voice.known_speakers_only": knownSpeakers.querySelector("input").checked,
              "house.notice_areas": noticeAreas.value.trim(),
              "house.quiet_from": Number(quietFrom.value),
              "house.quiet_until": Number(quietUntil.value),
              "house.rain_contact": rainSensor.value.trim(),
              "voice.free_followup": freeFollowup.querySelector("input").checked,
              "voice.followup_s": Number(followup.input.value),
              "voice.conversation_s": Number(conversation.input.value),
              "brain.thinking": thinking.value,
              "brain.suggestions": suggestions.value,
              "brain.decline_hours": Number(declineHours.input.value),
              "voice.speculative": speculative.querySelector("input").checked,
              "voice.fast_end": fastEnd.querySelector("input").checked,
              "brain.confirm_style": confirmStyle.value,
              "brain.quick": quickToggle.querySelector("input").checked,
              "brain.quiet_lights": quietLights.querySelector("input").checked,
              "live.early_wake": earlyWake.querySelector("input").checked,
            },
          },
        });
        tuneForm.saved();
        toast("Feinabstimmung gespeichert");
      } catch (e) {
        toast(e.message, "bad");
      }
    }),
  );

  const audio = new Audio();

  async function preview(lang, select, button) {
    await busy(button, async () => {
      try {
        const res = await ctx.api("/tts/preview", { method: "POST", body: { lang, voice: select.value }, raw: true });
        const blob = await res.blob();
        if (audio.src) URL.revokeObjectURL(audio.src);
        audio.src = URL.createObjectURL(blob);
        await audio.play();
      } catch (e) {
        toast(`Piper: ${e.message}`, "bad");
      }
    });
  }
  playDe.addEventListener("click", () => preview("de", voiceDe, playDe));
  playEn.addEventListener("click", () => preview("en", voiceEn, playEn));
  speed.addEventListener("input", () => {
    speedLabel.textContent = `${number(speed.value, 2)}×`;
  });

  keyClear.addEventListener("click", async () => {
    if (!(await confirmDialog("Schlüssel löschen", "Ohne Schlüssel beantwortet Jarvis keine offenen Fragen mehr. Lokale Befehle gehen weiter.", "Löschen"))) return;
    await ctx.api("/secrets", { method: "PUT", body: { key: "gemini.api_key", value: "" } });
    toast("Schlüssel gelöscht");
    await load();
  });
  keySave.addEventListener("click", () =>
    busy(keySave, async () => {
      const key = keyInput.value.trim();
      if (!key) {
        toast("Erst den Schlüssel in das Feld einfügen.", "bad");
        return;
      }
      try {
        await ctx.api("/secrets", { method: "PUT", body: { key: "gemini.api_key", value: key } });
        keyInput.value = "";
        toast("Schlüssel gespeichert");
        await load();
      } catch (e) {
        toast(e.message, "bad");
      }
    }),
  );

  saveBtn.addEventListener("click", () =>
    busy(saveBtn, async () => {
      try {
        await ctx.api("/settings", { method: "PUT", body: { values: { "gemini.model": modelSelect.value, "gemini.fallback_model": fallbackSelect.value, "gemini.system_prompt": prompt.value } } });
        geminiForm.saved();
        toast("Gespeichert");
        setTimeout(() => ctx.api("/phrases").then(renderPhrases).catch(() => {}), 8000);
      } catch (e) {
        toast(e.message, "bad");
      }
    }),
  );

  testBtn.addEventListener("click", () =>
    busy(testBtn, async () => {
      testResult.textContent = "Prüfe …";
      try {
        const res = await ctx.api("/ai/test", { method: "POST" });
        statePill.replaceChildren(res.ok ? pill("Verbunden", "live") : pill("Fehler", "bad"));
        testResult.textContent = res.ok ? (res.note || `${res.model} antwortet in ${res.ms} ms.`) : res.error;
      } catch (error) {
        statePill.replaceChildren(pill("Fehler", "bad"));
        testResult.textContent = error.message;
      }
    }),
  );

  voiceSave.addEventListener("click", () =>
    busy(voiceSave, async () => {
      try {
        await ctx.api("/settings", { method: "PUT", body: { values: { "voice.de": voiceDe.value, "voice.en": voiceEn.value, "voice.speed": Number(speed.value) } } });
        voiceForm.saved();
        toast("Stimmen gespeichert");
      } catch (e) {
        toast(e.message, "bad");
      }
    }),
  );

  function fill(select, items, value) {
    select.replaceChildren(...items.map((it) => {
      const o = h("option", { value: it.value }, it.label);
      if (it.value === value) o.selected = true;
      return o;
    }));
  }

  function fillFallback(models, value) {
    const items = [{ value: "auto", label: "Automatisch (leichtes Flash-Modell)" }, { value: "off", label: "Keins" }];
    for (const m of [...new Set([value, ...models])]) {
      if (m && m !== "auto" && m !== "off") items.push({ value: m, label: m });
    }
    fill(fallbackSelect, items, value || "auto");
  }

  async function loadModels() {
    const res = await ctx.api("/ai/models");
    const models = [...new Set([res.current, ...res.models].filter(Boolean))];
    const chosen = geminiForm.touched ? modelSelect.value : res.current;
    fill(modelSelect, [...new Set([chosen, ...models])].map((m) => ({ value: m, label: m })), chosen);
    fillFallback(models, geminiForm.touched ? fallbackSelect.value : res.fallback || fallbackSelect.value);
    if (res.error) testResult.textContent = res.error;
  }

  async function load() {
    try {
      const settings = await ctx.api("/settings");
      const v = settings.values;
      keyState.textContent = settings.secrets["gemini.api_key"] ? "•••• •••• •••• ••••" : "Noch kein Schlüssel";
      keyClear.style.setProperty("display", settings.secrets["gemini.api_key"] ? "" : "none");
      geminiForm.put(prompt, v["gemini.system_prompt"]);
      tuneForm.put(endSilence.input, v["voice.end_silence_ms"]);
      endSilence.update();
      tuneForm.put(knownSpeakers, v["voice.known_speakers_only"]);
      tuneForm.put(noticeAreas, v["house.notice_areas"]);
      tuneForm.put(quietFrom, v["house.quiet_from"]);
      tuneForm.put(quietUntil, v["house.quiet_until"]);
      tuneForm.put(rainSensor, v["house.rain_contact"]);
      tuneForm.put(freeFollowup, v["voice.free_followup"]);
      tuneForm.put(followup.input, v["voice.followup_s"]);
      followup.update();
      tuneForm.put(conversation.input, v["voice.conversation_s"]);
      conversation.update();
      tuneForm.put(thinking, v["brain.thinking"]);
      tuneForm.put(suggestions, v["brain.suggestions"]);
      tuneForm.put(declineHours.input, v["brain.decline_hours"]);
      declineHours.update();
      tuneForm.put(speculative, v["voice.speculative"]);
      tuneForm.put(fastEnd, v["voice.fast_end"]);
      tuneForm.put(confirmStyle, v["brain.confirm_style"]);
      tuneForm.put(quickToggle, v["brain.quick"]);
      tuneForm.put(quietLights, v["brain.quiet_lights"]);
      tuneForm.put(earlyWake, v["live.early_wake"]);
      tuneForm.ready();
      ctx.api("/phrases").then(renderPhrases).catch(() => {});
      voiceForm.put(speed, v["voice.speed"]);
      speedLabel.textContent = `${number(speed.value, 2)}×`;
      if (!geminiForm.touched) {
        fill(modelSelect, [{ value: v["gemini.model"], label: v["gemini.model"] }], v["gemini.model"]);
        fillFallback([], v["gemini.fallback_model"]);
      }
      geminiForm.ready();
      const res = await ctx.api("/voices");
      const label = (voice) => `${voice.name} · ${voice.quality} (${voice.locale})`;
      const de = res.voices.filter((x) => x.lang === "de").map((x) => ({ value: x.id, label: label(x) }));
      const en = res.voices.filter((x) => x.lang === "en").map((x) => ({ value: x.id, label: label(x) }));
      fill(voiceDe, de.length ? de : [{ value: v["voice.de"], label: v["voice.de"] }], (voiceForm.touched && voiceDe.value) || v["voice.de"]);
      fill(voiceEn, en.length ? en : [{ value: v["voice.en"], label: v["voice.en"] }], (voiceForm.touched && voiceEn.value) || v["voice.en"]);
      voiceForm.ready();
      loaded = true;
      voiceHint.textContent = res.error ? `Piper nicht erreichbar: ${res.error}` : "";
      if (settings.secrets["gemini.api_key"]) loadModels().catch(() => {});
    } catch (e) {
      toast(e.message, "bad");
    }
  }

  load();
  return {
    onLive(msg) {
      if (msg.type === "hello" && !loaded) load();
    },
    destroy() {
      audio.pause();
      if (audio.src) URL.revokeObjectURL(audio.src);
    },
  };
}
