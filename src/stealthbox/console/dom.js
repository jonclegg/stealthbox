// Small helpers for building the page: elements, links in text, times, money, ids.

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

const LINK = /\bhttps?:\/\/[^\s<>"'`]+/g;
// Punctuation that ends a sentence, not the address: "Save it at https://x/y." links https://x/y.
const TRAILING = /[.,;:!?)\]}'"’”]+$/;

// The text with every web address in it made a real link that opens in a new tab.
export function linkified(text) {
  const fragment = document.createDocumentFragment();
  let last = 0;
  for (const match of text.matchAll(LINK)) {
    const address = match[0].replace(TRAILING, '');
    if (!URL.canParse(address)) continue;
    fragment.append(text.slice(last, match.index));
    fragment.append(element('a', { href: address, target: '_blank', rel: 'noopener', text: address }));
    last = match.index + address.length;
  }
  fragment.append(text.slice(last));
  return fragment;
}

export function links(text) {
  return [...text.matchAll(LINK)].map((match) => match[0].replace(TRAILING, '')).filter((address) => URL.canParse(address));
}

const LOOPBACK = new Set(['127.0.0.1', 'localhost', '[::1]']);
export const isLoopback = (hostname) => LOOPBACK.has(hostname);

// A link to the computer running Stealthbox opens nowhere else.
export function opensOnlyThere(address) {
  return isLoopback(new URL(address).hostname) && !isLoopback(location.hostname);
}

// An id the API accepts (6 to 64 of letters, digits, - and _), random enough never to repeat.
export function newId(prefix) {
  const bytes = crypto.getRandomValues(new Uint8Array(9));
  return prefix + '-' + [...bytes].map((byte) => byte.toString(36).padStart(2, '0')).join('');
}

const TIME = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });
const DAY = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' });
const FULL = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

// A time the way a list shows it: the clock today, the date before today.
export function shortTime(seconds) {
  const date = new Date(seconds * 1000);
  return date.toDateString() === new Date().toDateString() ? TIME.format(date) : DAY.format(date);
}

export const fullTime = (seconds) => FULL.format(new Date(seconds * 1000));

export function timeElement(seconds) {
  return element('time', { datetime: new Date(seconds * 1000).toISOString(), title: fullTime(seconds),
                           text: shortTime(seconds) });
}

export function money(usd) {
  return usd >= 1 ? `$${usd.toFixed(2)}` : `$${usd.toFixed(4)}`;
}

// Says something to screen readers without moving focus.
export function announce(text) {
  const region = byId('announce');
  region.textContent = '';
  requestAnimationFrame(() => { region.textContent = text; });
}

export function capitalised(text) {
  return text ? text[0].toUpperCase() + text.slice(1) : text;
}

export function sentence(text) {
  const trimmed = capitalised(text.trim());
  return /[.!?]$/.test(trimmed) ? trimmed : trimmed + '.';
}
