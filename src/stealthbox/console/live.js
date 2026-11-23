// A live browser: noVNC on the WebSocket /viewer/main (the main browser, the tab in front)
// or /viewer/{task id} (a task's own). Always the person's to use: they click and type in
// it directly. When there is no live picture it says why instead of a blank box.
//
// What the remote browser copies comes back here: straight onto this computer's clipboard
// when the person just pressed Ctrl or ⌘ with C or X in the view, and otherwise only when
// they press Copy, so a page or the agent writing the remote clipboard never overwrites theirs.

import RFB from './novnc/core/rfb.js';
import { initLogging } from './novnc/core/util/logging.js';
import { explanation, request } from './api.js';
import { byId, element } from './dom.js';
import { wireKeyboard } from './keys.js';

// noVNC reports every failure as a 'disconnect' event, which this page turns into words on
// the view; its own console lines would only repeat them.
initLogging('none');

// A page being left closes its view; that is not a failure to explain.
let leaving = false;
addEventListener('pagehide', () => { leaving = true; });
addEventListener('pageshow', () => { leaving = false; });

// A connection that was live and dropped (a restart, the tunnel) gets one quiet retry.
const RETRY_AFTER_DROP_SECONDS = 2;
// How long after Ctrl+C or ⌘C the remote's new clipboard counts as that copy.
const COPY_WINDOW_MILLISECONDS = 5000;

export class LiveView {
  constructor() {
    this.view = byId('view');
    this.frame = byId('view-frame');
    this.message = byId('view-message');
    this.messageText = byId('view-message-text');
    this.tag = byId('view-tag');
    this.rfb = null;
    this.target = null;           // 'main' or a task id
    this.retryTimer = null;
    this.copied = null;           // the text the remote browser last copied
    this.copyAskedAt = -Infinity;
    this.copyButton = byId('copy-button');
    this.copyButton.addEventListener('click', () => this.copyOut());
    byId('view-retry').addEventListener('click', () => this.connect());
    this.keyboard = wireKeyboard(this);
  }

  open(target) {
    if (target === this.target) return;
    this.close();
    this.target = target;
    this.connect();
  }

  close() {
    clearTimeout(this.retryTimer);
    const rfb = this.rfb;
    this.rfb = null;
    rfb?.disconnect();
    this.target = null;
    this.copied = null;
    this.copyButton.hidden = true;
    this.setMode('none');
  }

  connect() {
    clearTimeout(this.retryTimer);
    this.rfb?.disconnect();
    this.setMode('connecting');
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
    // noVNC must ask for `binary`: the API answers only that subprotocol.
    const rfb = new RFB(this.frame, `${scheme}://${location.host}/viewer/${encodeURIComponent(this.target)}`,
                        { wsProtocols: ['binary'] });
    // Fit the whole remote screen in the box. noVNC maps every pointer position through the
    // canvas's on-screen rectangle, so this scale, a pinch-zoomed page and a phone's pixel
    // ratio all land on the right remote pixel.
    rfb.scaleViewport = true;
    rfb.background = 'transparent';
    let live = false;
    rfb.addEventListener('connect', () => {
      if (this.rfb !== rfb) return;
      live = true;
      this.setMode('live');
    });
    rfb.addEventListener('clipboard', (event) => {
      if (this.rfb === rfb) this.remoteCopied(event.detail.text);
    });
    rfb.addEventListener('disconnect', () => {
      if (this.rfb !== rfb || leaving) return;
      this.rfb = null;
      this.dropped(live);
    });
    this.rfb = rfb;
  }

  async dropped(wasLive) {
    this.setMode('failed');
    if (wasLive) {
      this.say('The live view lost its connection.');
      this.retryTimer = setTimeout(() => this.connect(), RETRY_AFTER_DROP_SECONDS * 1000);
      return;
    }
    // A WebSocket cannot read the answer that refused it, so the same address is asked once
    // more without the upgrade, which opens nothing: 503 is no browser, 502 is a screen that
    // did not answer, 200 is a view that would work, so the connection failed on the way.
    const target = this.target;
    let text;
    try {
      await request('GET', `/viewer/${encodeURIComponent(target)}`);
      text = 'The live view could not connect.';
    } catch (error) {
      if (error.name === 'AbortError') return;
      text = explanation(error).text;
    }
    if (target === this.target && this.rfb === null) this.say(text);
  }

  // Ctrl or ⌘ with C or X was pressed in the view.
  copyAsked() {
    this.copyAskedAt = performance.now();
  }

  remoteCopied(text) {
    this.copied = text;
    this.copyButton.hidden = false;
    if (performance.now() - this.copyAskedAt < COPY_WINDOW_MILLISECONDS) {
      this.copyAskedAt = -Infinity;
      this.copyOut();
    }
  }

  async copyOut() {
    const note = byId('view-note'), error = byId('view-error');
    error.replaceChildren();
    note.textContent = '';
    try {
      await navigator.clipboard.writeText(this.copied);
    } catch {
      error.replaceChildren('This browser did not let the console write to the clipboard. ',
                            element('span', { className: 'next', text: 'Press Copy to try again.' }));
      return;
    }
    note.textContent = 'Copied to this computer.';
  }

  say(text) {
    this.messageText.textContent = text;
    this.message.hidden = false;
  }

  // What is open changed: a view that failed may work now (a task's browser opened).
  nudge() {
    if (this.view.dataset.mode === 'failed' && this.target !== null) this.connect();
  }

  setMode(mode) {
    const live = mode === 'live';
    this.view.dataset.mode = mode;
    if (mode !== 'failed') this.message.hidden = true;
    const canvas = this.frame.querySelector('canvas');
    // noVNC's canvas takes focus only by click; a keyboard user reaches it with Tab.
    if (canvas) {
      canvas.tabIndex = 0;
      canvas.setAttribute('aria-label', 'The browser. Type into it; F6 leaves it.');
    }
    this.tag.textContent = { connecting: 'Connecting…', failed: 'Not live', live: '', none: '' }[mode];
    this.keyboard.allow(live);
  }
}
