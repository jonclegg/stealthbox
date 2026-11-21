// A long poll that keeps itself going. Each turn is one request that the API holds for up
// to 25 seconds (a Cloudflare tunnel ends a request at 100, and it holds server-sent
// events back, so there is no event stream). When a turn fails for want of Stealthbox, the
// page keeps what it shows, says "Reconnecting…", and tries again, sooner when the
// network comes back or the page is looked at again.

import { ApiFailure, Unreachable } from './api.js';
import { byId } from './dom.js';

const BACKOFF_SECONDS = [1, 2, 4, 8, 15];
const failing = new Set();

function showConnection() {
  const connection = byId('connection');
  if (connection.dataset.broken) return;
  connection.hidden = failing.size === 0;
}

// A bug in the console, not a network problem: shown, never retried.
function showBroken(error) {
  const connection = byId('connection');
  connection.dataset.broken = 'true';
  connection.textContent = `The console stopped updating: ${error.message}. Reload the page.`;
  connection.hidden = false;
}

export class LongPoll {
  // `turn(signal, fresh)` makes one request and handles its answer; `fresh` is true for the
  // first turn and after a failure, when it should answer at once rather than wait.
  // `onRefused(failure)` hears an ApiFailure the turn cannot get past (such as a 404).
  constructor(name, turn, onRefused) {
    this.name = name;
    this.turn = turn;
    this.onRefused = onRefused;
    this.controller = null;
    this.wake = null;
  }

  start() {
    this.controller = new AbortController();
    this.run(this.controller.signal);
  }

  stop() {
    this.controller?.abort();
    this.controller = null;
    failing.delete(this);
    showConnection();
  }

  // Try now instead of at the end of the wait between tries.
  retryNow() {
    this.wake?.();
  }

  async run(signal) {
    let fresh = true;
    let tries = 0;
    while (!signal.aborted) {
      try {
        await this.turn(signal, fresh);
        fresh = false;
        tries = 0;
        failing.delete(this);
        showConnection();
      } catch (error) {
        if (signal.aborted) return;
        if (error instanceof ApiFailure && error.status === 401) return;
        if (error instanceof ApiFailure && error.status === 404) {
          this.onRefused(error);
          return;
        }
        if (!(error instanceof Unreachable || error instanceof ApiFailure)) {
          showBroken(error);
          throw error;
        }
        fresh = true;
        failing.add(this);
        showConnection();
        await this.pause(BACKOFF_SECONDS[Math.min(tries, BACKOFF_SECONDS.length - 1)], signal);
        tries += 1;
      }
    }
  }

  pause(seconds, signal) {
    return new Promise((resolve) => {
      const done = () => {
        clearTimeout(timer);
        removeEventListener('online', done);
        document.removeEventListener('visibilitychange', visible);
        signal.removeEventListener('abort', done);
        this.wake = null;
        resolve();
      };
      const visible = () => { if (document.visibilityState === 'visible') done(); };
      const timer = setTimeout(done, seconds * 1000);
      addEventListener('online', done);
      document.addEventListener('visibilitychange', visible);
      signal.addEventListener('abort', done);
      this.wake = done;
    });
  }
}
