// Small DOM helpers. Text is always set as text, never as HTML.

// Who is at work: "jarvis" or "friday" (the switch on the KI page). The texts of the interface are written for Jarvis and
// get the right name here, on their way into the page. What people said is passed through said() and stays as it was.
export const persona = () => (document.documentElement.dataset.persona === "friday" ? "friday" : "jarvis");
export const isFriday = () => persona() === "friday";
export const named = (text) => (isFriday() && typeof text === "string"
  ? text.replace(/\bJarvis(['’])?(?!\w)/g, (_, of) => (of ? "Fridays" : "Friday")).replace(/\bJARVIS\b/g, "FRIDAY") : text);
export const said = (text) => document.createTextNode(String(text ?? ""));
const SPOKEN_ATTRS = ["aria-label", "placeholder", "title"];

// After a change: the parts of the page that stay get the new name, in either direction.
export function rename(root) {
  const back = (text) => (isFriday() ? named(text) : text.replace(/\bFridays\b/g, "Jarvis'").replace(/\bFriday\b/g, "Jarvis").replace(/\bFRIDAY\b/g, "JARVIS"));
  const texts = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (texts.nextNode()) {
    if (texts.currentNode.parentElement?.closest(".live-caption, .who")) continue; // What was said stays as it was said.
    const now = back(texts.currentNode.data);
    if (now !== texts.currentNode.data) texts.currentNode.data = now;
  }
  for (const el of root.querySelectorAll(SPOKEN_ATTRS.map((a) => `[${a}]`).join())) {
    for (const a of SPOKEN_ATTRS) if (el.hasAttribute(a)) el.setAttribute(a, back(el.getAttribute(a)));
  }
}

// A colour of the stylesheet for a canvas: "242, 194, 27".
export const goldRgb = () => getComputedStyle(document.documentElement).getPropertyValue("--gold-rgb").trim();

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "text") el.textContent = named(value);
    else if (key === "on") for (const [ev, fn] of Object.entries(value)) el.addEventListener(ev, fn);
    else if (key === "style") for (const [prop, v] of Object.entries(value)) el.style.setProperty(prop, v);
    else if (key === "dataset") Object.assign(el.dataset, value);
    else if (key in el && typeof value !== "string") el[key] = value;
    else el.setAttribute(key, value === true ? "" : SPOKEN_ATTRS.includes(key) ? named(String(value)) : String(value));
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(named(String(child))));
  }
  return el;
}

export function svg(tag, attrs = {}, ...children) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, String(value));
  for (const child of children.flat()) if (child) el.append(child);
  return el;
}

export const $ = (selector, root = document) => root.querySelector(selector);

export function clear(el) {
  while (el.firstChild) el.firstChild.remove();
  return el;
}

export function toast(message, kind = "info") {
  const box = document.getElementById("toasts");
  const el = h("div", { class: `toast ${kind === "bad" ? "bad" : ""}`, role: "status" }, message);
  box.append(el);
  setTimeout(() => el.remove(), kind === "bad" ? 6500 : 3500);
}

const FOCUSABLE = "a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary";

export function modal({ title, body, actions = [], onClose }) {
  const before = document.activeElement;
  let open = true;
  const close = () => {
    if (!open) return;
    open = false;
    backdrop.remove();
    if (before && before.isConnected) before.focus({ preventScroll: true });
    document.removeEventListener("keydown", onKey);
    window.removeEventListener("hashchange", close);
    if (onClose) onClose();
  };
  const onKey = (e) => {
    if (backdrop !== document.body.querySelector(":scope > .backdrop:last-of-type")) return; // Only the dialog on top.
    if (e.key === "Escape") close();
    if (e.key !== "Tab") return;
    // The page behind the dialog stays out of reach of the keyboard.
    const stops = [...box.querySelectorAll(FOCUSABLE)].filter((el) => el.offsetParent !== null);
    if (!stops.length) return;
    const last = stops[stops.length - 1];
    if (!box.contains(document.activeElement)) {
      e.preventDefault();
      stops[0].focus();
    } else if (e.shiftKey ? document.activeElement === stops[0] : document.activeElement === last) {
      e.preventDefault();
      (e.shiftKey ? last : stops[0]).focus();
    }
  };
  const buttons = actions.map((a) =>
    h("button", { class: `btn ${a.kind || ""}`, type: "button", on: { click: () => a.onClick(close) } }, a.label),
  );
  const box = h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title }, h("h3", {}, title), body, h("div", { class: "actions" }, buttons));
  const backdrop = h("div", { class: "backdrop", on: { mousedown: (e) => e.target === backdrop && close() } }, box);
  document.body.append(backdrop);
  document.addEventListener("keydown", onKey);
  window.addEventListener("hashchange", close); // The browser's back button leaves the dialog too.
  const first = box.querySelector("input, select, textarea, button");
  if (first) first.focus();
  return { close, box };
}

export function confirmDialog(title, text, label = "Bestätigen") {
  return new Promise((resolve) => {
    let decided = false;
    modal({
      title,
      body: h("p", { class: "muted" }, text),
      actions: [
        { label: "Abbrechen", onClick: (close) => close() },
        { label, kind: "primary", onClick: (close) => { decided = true; close(); } },
      ],
      onClose: () => resolve(decided),
    });
  });
}

export const calm = window.matchMedia("(prefers-reduced-motion: reduce)");

export function number(value, decimals = 0) {
  return Number(value).toLocaleString("de-DE", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

export function countUp(el, to, { duration = 1100, decimals = 0 } = {}) {
  const target = Number(to);
  if (!Number.isFinite(target)) {
    el.textContent = to ?? "–";
    return;
  }
  if (el.dataset.counted === "1" || calm.matches) {
    el.dataset.shown = String(target);
    el.textContent = number(target, decimals);
    return;
  }
  el.dataset.counted = "1";
  el.dataset.shown = String(target);
  const start = performance.now();
  const step = (now) => {
    if (el.dataset.shown !== String(target)) return; // A newer value has arrived meanwhile.
    const t = Math.min(1, (now - start) / duration);
    const eased = 1 - Math.pow(1 - t, 3);
    el.textContent = number(target * eased, decimals);
    if (t < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

export function selectEl(options, value, attrs = {}) {
  const el = h("select", { class: "select", ...attrs });
  for (const opt of options) {
    const o = typeof opt === "string" ? { value: opt, label: opt } : opt;
    const option = h("option", { value: o.value }, o.label);
    if (String(o.value) === String(value ?? "")) option.selected = true;
    el.append(option);
  }
  return el;
}

export function toggle(checked, onChange, { disabled = false, label = "" } = {}) {
  const input = h("input", { type: "checkbox", "aria-label": label });
  input.checked = !!checked;
  input.disabled = !!disabled;
  input.addEventListener("change", () => onChange(input.checked, input));
  return h("label", { class: "toggle" }, input, h("span"));
}

export function pill(text, kind = "") {
  return h("span", { class: `pill ${kind}` }, h("span", { class: "dot" }), text);
}

export function card(title, ...children) {
  return h("section", { class: "card" }, title ? h("div", { class: "card-title" }, title) : null, children);
}

export function pageHead(lead, right = null) {
  return h("div", { class: "page-head" }, h("p", { class: "lead" }, lead), right);
}

export function timeAgo(ts) {
  if (!ts) return "–";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 45) return "gerade eben";
  if (s < 3600) return `vor ${Math.round(s / 60)} Min.`;
  if (s < 86400) return `vor ${Math.round(s / 3600)} Std.`;
  return new Date(ts * 1000).toLocaleDateString("de-DE");
}

// A form that belongs to one "save" button. The button stays off until the values were read from the server, so a
// failed page load can never write empty fields back. Fields changed by hand are not overwritten by later loads.
export function form(button, ...inputs) {
  const fields = inputs.map((el) => (el.matches("input, select, textarea") ? el : el.querySelector("input")));
  const touched = new Set();
  button.disabled = true;
  button.title = "Wird geladen …";
  for (const el of fields) {
    for (const kind of ["input", "change"]) {
      el.addEventListener(kind, () => {
        touched.add(el);
        button.classList.add("changed");
      });
    }
  }
  return {
    get touched() {
      return touched.size > 0;
    },
    changed: (input) => touched.has(fields[inputs.indexOf(input)]),
    put(input, value) {
      const el = fields[inputs.indexOf(input)];
      if (touched.has(el)) return;
      if (el.type === "checkbox") el.checked = !!value;
      else el.value = value ?? "";
    },
    ready() {
      button.disabled = false;
      button.title = "";
    },
    saved() {
      touched.clear();
      button.classList.remove("changed");
    },
  };
}

// Redraws a list, but not under the hands of somebody typing in it.
const waiting = new WeakMap();
export function redraw(box, draw) {
  const active = document.activeElement;
  if (!active || !box.contains(active) || !active.matches("input:not([type=checkbox]), textarea")) {
    waiting.delete(box);
    draw();
    return;
  }
  const first = !waiting.has(box);
  waiting.set(box, draw);
  if (!first) return;
  active.addEventListener("blur", () => setTimeout(() => {
    const next = waiting.get(box);
    waiting.delete(box);
    if (next && box.isConnected) redraw(box, next);
  }), { once: true });
}

export function debounce(fn, ms = 500) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

export async function busy(button, fn) {
  const old = button.textContent;
  button.disabled = true;
  try {
    return await fn();
  } finally {
    button.disabled = false;
    button.textContent = old;
  }
}
