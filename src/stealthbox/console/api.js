// Every call to Stealthbox's API goes through `request`: JSON in and out, the device cookie
// sent by the browser (never read or stored by this page), and two kinds of failure.

import { element, sentence } from './dom.js';

// Stealthbox answered and said no: its own `error`, and `next`, what to do about it.
export class ApiFailure extends Error {
  constructor(status, error, next) {
    super(error);
    this.status = status;
    this.next = next;
  }
}

// Stealthbox could not be reached, or something else answered for it.
export class Unreachable extends Error {}

export async function request(method, path, { body, signal } = {}) {
  let response;
  try {
    response = await fetch(path, {
      method, signal, credentials: 'same-origin', cache: 'no-store',
      headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Unreachable('Could not reach Stealthbox.');
  }
  if (response.status === 401) {
    signedOut();
    throw new ApiFailure(401, 'not signed in', null);
  }
  let payload = null;
  if ((response.headers.get('Content-Type') || '').startsWith('application/json')) {
    try {
      payload = await response.json();
    } catch (error) {
      if (error.name === 'AbortError') throw error;
      throw new Unreachable(`Stealthbox's answer was cut off (HTTP ${response.status}).`);
    }
  }
  if (!response.ok) {
    // No `error` means the answer came from the share tunnel, not Stealthbox (a 502
    // through HTTP/2 has no status text at all).
    if (payload === null || typeof payload.error !== 'string') {
      throw new Unreachable(`Stealthbox did not answer (HTTP ${response.status}).`);
    }
    throw new ApiFailure(response.status, payload.error, payload.next);
  }
  return payload;
}

// The sign-in ended (a new password, a device signed out from Settings, 30 days): the
// sign-in page says so, and the task in the address comes back after signing in.
let leaving = false;
export function signedOut() {
  if (leaving) return;
  leaving = true;
  location.replace(`/console?signed-out${location.hash.startsWith('#/') ? '' : location.hash}`);
}

// What to show a person when their action failed: the API's words and its next step.
export function explanation(error) {
  if (error instanceof ApiFailure) {
    const next = error.next ? nextStep(error.next) : null;
    return { text: sentence(error.message), next };
  }
  if (error instanceof Unreachable) {
    return { text: error.message, next: 'Check the connection, then try again.' };
  }
  throw error;
}

// A next step that is a command runs on the computer running Stealthbox.
function nextStep(next) {
  if (/^stealthbox [a-z-]+$/.test(next)) {
    const line = element('span', { className: 'next' }, 'Run ', element('code', { text: next }),
                         ' on the computer running Stealthbox.');
    return line;
  }
  return element('span', { className: 'next', text: sentence(next) });
}

export function showError(slot, error) {
  const { text, next } = explanation(error);
  slot.replaceChildren(text);
  if (next !== null) slot.append(' ', typeof next === 'string' ? element('span', { className: 'next', text: next }) : next);
}
