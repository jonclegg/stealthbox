// What is open: the main browser's tabs (the browser agents drive over CDP), then any task
// with a browser of its own. It reads GET /v1/open, which the API holds until something
// listed changes (or 25 seconds pass), so the list follows tabs opening, closing and moving.
// Chrome lists the tab in front first, so its order changes with every switch; the list
// keeps the order it first saw each tab in, and the first tab of the listing is `front`.

import { request } from './api.js';
import { byId, element } from './dom.js';
import { LongPoll } from './poll.js';

const WAIT_SECONDS = 25;

// A tab's address, as a person reads it: the host, without "www.".
export function siteOf(url) {
  if (!URL.canParse(url)) return url;
  const address = new URL(url);
  if (address.protocol === 'chrome:' && address.host === 'newtab') return 'New tab';
  if (!address.host) return url;
  return address.host.replace(/^www\./, '');
}

export class OpenList {
  constructor(onShown) {
    this.onShown = onShown;
    this.listing = null;
    this.version = null;
    this.openKey = null;
    this.front = null;            // the id of the main browser's tab in front
    this.seen = new Map();        // tab id -> when the list first saw it, for a steady order
    this.poll = new LongPoll('open', (signal, fresh) => this.turn(signal, fresh), (failure) => this.refused(failure));
  }

  start() {
    this.poll.start();
  }

  async turn(signal, fresh) {
    const seen = fresh || this.version === null ? '' : `&seen=${this.version}`;
    const listing = await request('GET', `/v1/open?wait=${fresh ? 0 : WAIT_SECONDS}${seen}`, { signal });
    // A wait that ended with nothing changed redraws nothing, so a row being pointed at or
    // holding the keyboard stays put.
    if (listing.version === this.version && this.listing !== null) return;
    this.version = listing.version;
    this.show(listing);
  }

  // The API has no list of what is open (an older one, mid-update): say so; a reload tries again.
  refused(failure) {
    byId('open-list').replaceChildren(element('p', { className: 'list-empty', id: 'list-empty',
      text: `Stealthbox would not list what is open: ${failure.message}. Reload the page to try again.` }));
  }

  // The entry an address names ("tab/<id>" or a task id); null when it is not open.
  find(key) {
    if (this.listing === null) return null;
    if (key.startsWith('tab/')) {
      const tab = this.listing.tabs.find((listed) => listed.id === key.slice(4));
      return tab ? { kind: 'tab', ...tab } : null;
    }
    const task = this.listing.tasks.find((listed) => listed.id === key);
    return task ? { kind: 'task', ...task } : null;
  }

  setOpen(key) {
    this.openKey = key;
    for (const row of byId('open-list').querySelectorAll('.row')) {
      if (row.dataset.key === key) row.setAttribute('aria-current', 'page');
      else row.removeAttribute('aria-current');
    }
  }

  show(listing) {
    this.listing = listing;
    this.front = listing.tabs[0]?.id ?? null;
    for (const tab of listing.tabs) if (!this.seen.has(tab.id)) this.seen.set(tab.id, this.seen.size);
    const steady = [...listing.tabs].sort((one, other) => this.seen.get(one.id) - this.seen.get(other.id));
    const tabRows = steady.map((tab) => this.row(`tab/${tab.id}`, siteOf(tab.url), tab.title || tab.url));
    const taskRows = listing.tasks.map((task) => this.row(task.id, task.site || 'No site yet', task.message, task.state));
    const parts = [];
    if (tabRows.length) parts.push(element('ul', { 'aria-label': 'Browser tabs' }, ...tabRows));
    if (taskRows.length) {
      parts.push(element('h2', { className: 'rail-title', text: 'Stealthbox tasks' }),
                 element('ul', { 'aria-label': 'Stealthbox tasks' }, ...taskRows));
    }
    if (!parts.length) {
      parts.push(element('p', { className: 'list-empty', id: 'list-empty',
                                 text: 'Nothing open. Tabs your agents open in the browser show up here.' }));
    }
    const focused = document.activeElement?.closest?.('.row')?.dataset.key;
    byId('open-list').replaceChildren(...parts);
    this.setOpen(this.openKey);
    if (focused) byId('open-list').querySelector(`.row[data-key="${CSS.escape(focused)}"]`)?.focus();
    this.onShown(listing);
  }

  row(key, site, detail, state = null) {
    const link = element('a', { className: 'row', href: `#${key}` },
      element('span', { className: 'row-site', text: site }),
      element('span', { className: 'row-detail', text: detail }),
      state ? element('span', { className: 'row-state', text: state }) : null);
    link.dataset.key = key;
    return element('li', {}, link);
  }
}
