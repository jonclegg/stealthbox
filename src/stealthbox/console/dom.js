// Small helpers for building the page: elements, times, the address it was opened at, sentences.

export const byId = (id) => document.getElementById(id);

// An element with attributes and children. `text` sets its text; other keys are attributes
// (`className` and `hidden` as properties).
export function element(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value === undefined || value === null || value === false) continue;
    if (name === 'text') node.textContent = value;
    else if (name === 'className') node.className = value;
    else if (name === 'hidden') node.hidden = true;
    else node.setAttribute(name, value === true ? '' : value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

const LOOPBACK = new Set(['127.0.0.1', 'localhost', '[::1]']);
export const isLoopback = (hostname) => LOOPBACK.has(hostname);

const FULL = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

export const fullTime = (seconds) => FULL.format(new Date(seconds * 1000));

// Says something to screen readers without moving focus.
export function announce(text) {
  const region = byId('announce');
  region.textContent = '';
  requestAnimationFrame(() => { region.textContent = text; });
}

function capitalised(text) {
  return text ? text[0].toUpperCase() + text.slice(1) : text;
}

export function sentence(text) {
  const trimmed = capitalised(text.trim());
  return /[.!?]$/.test(trimmed) ? trimmed : trimmed + '.';
}
