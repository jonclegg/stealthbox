// A browser's live screen: noVNC on the WebSocket /viewer/{id}. View only while its agent
// drives, interactive once the owner takes it over. When there is no live picture it says
// why and shows the browser's last screenshot instead of a blank box.

import RFB from './novnc/core/rfb.js';
import { initLogging } from './novnc/core/util/logging.js';
import { explanation, request } from './api.js';
import { byId } from './dom.js';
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

export class LiveView {
  constructor() {
    this.view = byId('view');
    this.frame = byId('view-frame');
    this.poster = byId('view-poster');
    this.message = byId('view-message');
    this.messageText = byId('view-message-text');
    this.tag = byId('view-tag');
    this.rfb = null;
    this.browserId = null;
    this.interactive = false;
    this.posterAddress = null;
    this.retryTimer = null;
    byId('view-retry').addEventListener('click', () => this.connect());
    this.keyboard = wireKeyboard(this);
  }

  open(browserId) {
    if (browserId === this.browserId) return;
    this.close();
    this.keyboard.forget();
    this.browserId = browserId;
    this.connect();
  }

  close() {
    clearTimeout(this.retryTimer);
    const rfb = this.rfb;
    this.rfb = null;
    rfb?.disconnect();
    this.browserId = null;
    this.setPoster(null);
    this.setMode('none');
  }

  connect() {
    clearTimeout(this.retryTimer);
    this.rfb?.disconnect();
    this.setMode('connecting');
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
    // noVNC must ask for `binary`: the API answers only that subprotocol.
    const rfb = new RFB(this.frame, `${scheme}://${location.host}/viewer/${encodeURIComponent(this.browserId)}`,
                        { wsProtocols: ['binary'] });
    // Fit the whole remote screen in the box. noVNC maps every pointer position through the
    // canvas's on-screen rectangle, so this scale, a pinch-zoomed page and a phone's pixel
    // ratio all land on the right remote pixel.
    rfb.scaleViewport = true;
    rfb.background = 'transparent';
    rfb.viewOnly = !this.interactive;
    let live = false;
    rfb.addEventListener('connect', () => {
      if (this.rfb !== rfb) return;
      live = true;
      this.setMode('live');
      this.applyInteractive();
    });
    rfb.addEventListener('clipboard', (event) => {
      if (this.rfb === rfb) this.keyboard.copied(event.detail.text);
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
    const browserId = this.browserId;
    let text;
    try {
      await request('GET', `/viewer/${encodeURIComponent(browserId)}`);
      text = 'The live view could not connect.';
    } catch (error) {
      if (error.name === 'AbortError') return;
      text = explanation(error).text;
    }
    if (browserId === this.browserId && this.rfb === null) this.say(text);
  }

  say(text) {
    this.messageText.textContent = this.posterAddress ? `${text} Showing the last screenshot.` : text;
    this.message.hidden = false;
  }

    setPoster(address) {
    this.posterAddress = address;
    if (address === null) {
      this.poster.hidden = true;
      this.poster.removeAttribute('src');
    } else if (this.poster.getAttribute('src') !== address) {
      this.poster.src = address;
      this.poster.hidden = false;
    }
  }

  setInteractive(interactive) {
    this.interactive = interactive;
    this.applyInteractive();
  }

  applyInteractive() {
    const live = this.view.dataset.mode === 'live';
    if (this.rfb) this.rfb.viewOnly = !this.interactive;
    const canvas = this.frame.querySelector('canvas');
    // noVNC's canvas takes focus only by click; a keyboard user reaches it with Tab when it is theirs.
    if (canvas) {
      canvas.tabIndex = this.interactive ? 0 : -1;
      canvas.setAttribute('aria-label', this.interactive ? 'The browser. Type into it; F6 leaves it.' : 'The browser');
    }
    if (this.interactive) this.view.dataset.interactive = '';
    else delete this.view.dataset.interactive;
    this.tag.classList.toggle('control', this.interactive && live);
    this.tag.classList.toggle('live', live && !this.interactive);
    this.tag.textContent = !live ? this.modeTag() : this.interactive ? 'You have control' : 'Live';
    this.tag.title = live && !this.interactive ? 'View only. Take over to use it.' : '';
    this.keyboard.allow(this.interactive && live);
  }

  modeTag() {
    return { connecting: 'Connecting…', failed: 'Not live', none: '' }[this.view.dataset.mode];
  }

  setMode(mode) {
    this.view.dataset.mode = mode;
    if (mode !== 'failed') this.message.hidden = true;
    this.applyInteractive();
  }
}
