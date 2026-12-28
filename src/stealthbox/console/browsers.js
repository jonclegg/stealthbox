// The open browsers: the one picked shown live and large, every one as a tab (a small
// preview and its site, and a close button while the owner has it) in the strip, the
// console's one bar along the top. The owner takes one over to sign in, and hands it back or
// closes it; a browser the owner opened themself (newbrowser.js) starts taken over. The list
// is GET /v1/browsers, read again whenever GET /v1/changes moves; the previews are
// GET /v1/browsers/{id}/shot, fetched again every PREVIEW_SECONDS while they are seen.
//
// An address naming a browser that is not open says so: showing another bot's browser in
// its place would have the owner sign in, or pay, in the wrong page. A console tab out of
// sight lets go of its live view, so it holds no browser open or awake.

import { act } from './action.js';
import { request } from './api.js';
import { announce, byId, element } from './dom.js';
import { leaveFullScreen, wireFullScreen } from './fullscreen.js';
import { LiveView } from './live.js';
import { proxyLabel } from './newbrowser.js';
import { LongPoll } from './poll.js';

const WAIT_SECONDS = 25;
const PREVIEW_SECONDS = 10;

// A browser's name on screen: its page's site, or its title before it has one.
export function siteOf(browser) {
  try {
    const host = new URL(browser.url).hostname.replace(/^www\./, '');
    if (host) return host;
  } catch {
    // about:blank, a chrome:// page: no site yet
  }
  return browser.title || 'New browser';
}

// The whole address, its site's name made to stand out.
function showAddress(slot, url) {
  let parsed = null;
  try {
    parsed = new URL(url);
  } catch {
    // about:blank, or no page yet
  }
  const at = parsed && parsed.host ? url.indexOf(parsed.host) : -1;
  if (at < 0) {
    slot.textContent = url;
    return;
  }
  slot.replaceChildren(url.slice(0, at), element('span', { className: 'host', text: parsed.host }),
                       url.slice(at + parsed.host.length));
}

export class Browsers {
  constructor() {
    this.live = new LiveView();
    wireFullScreen();
    this.list = null;               // the browsers as last read, newest first
    this.picked = null;             // the id the address asks for, or null for the newest
    this.shown = null;              // the id on screen
    this.watched = null;            // the id last on screen, kept while the page is out of sight
    this.proxies = null;            // egress -> proxy as GET /v1/proxies lists it; null until read
    this.added = null;              // the browser the owner just opened, until a list has been read
    this.counter = 0;
    this.previews = new Map();      // id -> its tab in the strip: its preview (a link) and its close button
    this.poll = new LongPoll('browsers', (signal, fresh) => this.turn(signal, fresh));
    byId('take-over').addEventListener('click', () => this.hold('take', byId('take-over'), 'Taking over…'));
    byId('hand-back').addEventListener('click', () => this.hold('give', byId('hand-back'), 'Handing back…'));
    setInterval(() => this.refreshPreviews(), PREVIEW_SECONDS * 1000);
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') this.render();
      else this.show(null);
    });
  }

  start() {
    this.poll.start();
  }

  async turn(signal, fresh) {
    const { changes } = await request('GET', `/v1/changes?after=${this.counter}&wait=${fresh ? 0 : WAIT_SECONDS}`,
                                      { signal });
    // A restart starts the counter again from nothing, so any difference means "look again".
    if (fresh || changes !== this.counter) {
      const { browsers } = await request('GET', '/v1/browsers', { signal });
      this.counter = changes;
      // Where a browser on a proxy connects from shows on its tab: the proxies are read when
      // one first needs naming.
      if (browsers.some((each) => each.egress !== 'direct' && !this.proxies?.has(each.egress))) {
        this.setProxies((await request('GET', '/v1/proxies', { signal })).proxies);
      }
      // A list asked for before the owner's new browser was open does not have it: it is kept
      // this once, so it never reads as closed. If it has really closed, the next list says so.
      const added = this.added;
      this.added = null;
      this.list = added && !browsers.some((each) => each.id === added.id) ? [added, ...browsers] : browsers;
      this.render();
    }
  }

  setProxies(proxies) {
    this.proxies = new Map(proxies.map((proxy) => [proxy.egress, proxy]));
    if (this.list !== null) this.renderStrip();
  }

  pick(id, moved) {
    this.picked = id;
    this.render();
    if (moved && this.shown !== null) byId('browser-title').focus();
  }

  render() {
    if (this.list === null) return;
    this.renderStrip();
    const browser = this.picked === null ? this.list[0] || null
      : this.list.find((each) => each.id === this.picked) || null;
    const gone = this.picked !== null && browser === null;
    byId('strip').hidden = this.list.length === 0;
    byId('gone-screen').hidden = !gone;
    byId('empty-screen').hidden = gone || browser !== null;
    byId('browser-screen').hidden = browser === null;
    byId('browser-head').hidden = browser === null;
    this.show(document.visibilityState === 'visible' ? browser : null);
  }

  renderStrip() {
    const strip = byId('strip');
    const seen = new Set();
    let previous = null;
    for (const browser of this.list) {
      seen.add(browser.id);
      const preview = this.preview(browser);
      const expected = previous === null ? strip.firstChild : previous.nextSibling;
      if (preview !== expected) strip.insertBefore(preview, expected);
      previous = preview;
    }
    for (const [id, preview] of this.previews) {
      if (!seen.has(id)) {
        preview.remove();
        this.previews.delete(id);
      }
    }
  }

  preview(browser) {
    let tab = this.previews.get(browser.id);
    if (tab === undefined) {
      const image = element('img', { alt: '', src: shotAddress(browser.id) });
      const preview = element('a', { className: 'preview', href: `#${browser.id}` },
                              element('span', { className: 'picture' }, image, element('span', { className: 'from', hidden: true })),
                              element('span', { className: 'caption' }));
      image.addEventListener('load', () => { preview.dataset.loaded = 'true'; });
      const close = element('button', { className: 'tab-close', type: 'button', text: '×' });
      close.addEventListener('click', () => this.close(browser.id, close));
      tab = element('div', { className: 'tab' }, preview, close);
      this.previews.set(browser.id, tab);
    }
    const preview = tab.querySelector('.preview');
    const caption = preview.querySelector('.caption');
    caption.replaceChildren(element('span', { className: 'site', text: siteOf(browser) }));
    if (browser.held) caption.append(element('span', { className: 'state mine', text: 'You have it' }));
    else if (browser.helping) caption.append(element('span', { className: 'state helping', text: 'Stealthbox helping' }));
    // On a proxy: the country it connects from over its picture, the whole of it in the tip.
    const proxy = browser.egress === 'direct' ? null : this.proxies?.get(browser.egress) ?? { egress: browser.egress };
    const from = preview.querySelector('.from');
    from.hidden = proxy === null;
    from.textContent = proxy === null ? '' : proxy.country || 'Proxy';
    preview.title = proxy === null ? browser.url : `${browser.url}\nConnected from ${proxyLabel(proxy)}`;
    // The owner closes only a browser they hold: one its agent is driving is not closed under it.
    const close = tab.querySelector('.tab-close');
    close.hidden = !browser.held;
    close.title = `Close ${siteOf(browser)}`;
    close.setAttribute('aria-label', close.title);
    tab.dataset.closable = browser.held ? 'true' : 'false';
    return tab;
  }

  refreshPreviews() {
    if (document.visibilityState !== 'visible' || this.list === null) return;
    const now = Date.now();
    // The picture under the live view too: what shows if the view drops is the screen now.
    if (this.shown !== null) this.live.setPoster(shotAddress(this.shown, now));
    for (const [id, tab] of this.previews) {
      const image = tab.querySelector('img');
      // The next picture replaces this one only once it has loaded, so the strip never blinks.
      const next = new Image();
      next.addEventListener('load', () => { image.src = next.src; });
      next.src = shotAddress(id, now);
    }
  }

  show(browser) {
    for (const [id, tab] of this.previews) {
      const preview = tab.querySelector('.preview');
      if (browser !== null && id === browser.id) preview.setAttribute('aria-current', 'page');
      else preview.removeAttribute('aria-current');
    }
    if (browser === null) {
      if (this.shown !== null) this.live.close();
      // Out of sight (another Space, a locked phone) the view lets go but full screen stays for
      // the return. In sight with no browser to show (it closed, even while out of sight), full
      // screen ends: it hides the tabs and Settings, and the full screen button went with the browser.
      if (document.visibilityState === 'visible') {
        this.watched = null;
        leaveFullScreen();
      }
      this.shown = null;
      document.title = 'Stealthbox console';
      return;
    }
    if (browser.id !== this.shown) {
      // Another browser taking the screen (a newer one opened) must not do it unseen: in full
      // screen the strip that would show the change is hidden.
      if (this.watched !== null && this.watched !== browser.id) leaveFullScreen();
      this.shown = browser.id;
      this.watched = browser.id;
      byId('actions-error').replaceChildren();
      this.live.open(browser.id);
    }
    byId('browser-title').textContent = siteOf(browser);
    showAddress(byId('browser-address'), browser.url || '');
    document.title = `${siteOf(browser)} · Stealthbox console`;
    byId('take-over').hidden = browser.held;
    byId('hand-back').hidden = !browser.held;
    const helping = byId('browser-helping');
    helping.hidden = !browser.helping;
    helping.textContent = browser.helping ? 'Stealthbox’s agent is working in this browser for the agent that asked.' : '';
    byId('frame').dataset.mine = browser.held ? 'true' : 'false';
    if (this.live.posterAddress === null) this.live.setPoster(shotAddress(browser.id, Date.now()));
    // The owner's hands only while the owner holds it: otherwise its agent drives.
    this.live.setInteractive(browser.held);
  }

  async hold(action, button, working) {
    const id = this.shown;
    const answer = await act(button, byId('actions-error'), working,
                             () => request('POST', `/v1/browsers/${encodeURIComponent(id)}/${action}`));
    if (answer === undefined || this.list === null) return;
    // Shown at once; the next turn of the poll brings the same.
    this.list = this.list.map((browser) => (browser.id === answer.id ? answer : browser));
    this.render();
    announce(answer.held ? 'You have the browser.' : 'Handed back.');
    if (id === this.shown) (answer.held ? byId('hand-back') : byId('take-over')).focus();
  }

  // A browser the owner just opened: in the list at once, and the one shown.
  opened(browser) {
    this.added = browser;
    if (this.list !== null && !this.list.some((each) => each.id === browser.id)) this.list = [browser, ...this.list];
    if (location.hash === `#${browser.id}`) this.pick(browser.id, true);
    else location.hash = browser.id;
    announce('Browser opened. You have it.');
  }

  async close(id, button) {
    const answer = await act(button, byId('actions-error'), '…',
                             () => request('POST', `/v1/browsers/${encodeURIComponent(id)}/close`));
    if (answer === undefined || this.list === null) return;
    this.list = this.list.filter((browser) => browser.id !== id);
    // The address stops naming it, so the newest of the rest shows, not "this browser has closed".
    if (this.picked === id) {
      history.replaceState(null, '', '/console');
      this.picked = null;
    }
    this.render();
    announce('Browser closed.');
  }
}

export function shotAddress(id, version) {
  return `/v1/browsers/${encodeURIComponent(id)}/shot${version ? `?at=${version}` : ''}`;
}
