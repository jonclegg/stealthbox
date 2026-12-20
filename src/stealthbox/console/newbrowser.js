// New browser: the owner opens a browser of their own from the console. A dialog asks for an
// address (a search or nothing works too: nothing opens Google) and where to connect from:
// this computer, or one of the owner's proxies (GET /v1/proxies). POST /v1/console/browsers
// opens it already taken over, so the owner can use it at once.

import { act } from './action.js';
import { request, showError } from './api.js';
import { byId, element } from './dom.js';

const DIRECT = 'direct';

const COUNTRIES = new Intl.DisplayNames(undefined, { type: 'region' });

// A country's name from its two-letter code, or the code itself when it is not one.
export function countryName(code) {
  try {
    return COUNTRIES.of(code) || code;
  } catch {
    return code;
  }
}

// A proxy as the list names it: the country and place it leaves from when known, and its name.
export function proxyLabel(proxy) {
  if (proxy.egress === 'proxy') return 'Proxy';
  const where = [proxy.country && countryName(proxy.country), proxy.place].filter(Boolean).join(' · ');
  return where ? `${where} (${proxy.egress})` : proxy.egress;
}

export class NewBrowser {
  constructor(onOpened, onProxies) {
    this.onOpened = onOpened;
    this.onProxies = onProxies;
    this.dialog = byId('new-browser-dialog');
    this.address = byId('new-browser-address');
    this.egress = byId('new-browser-egress');
    this.error = byId('new-browser-error');
    this.asked = 0;
    for (const button of [byId('new-browser'), byId('new-browser-empty')]) button.addEventListener('click', () => this.open());
    for (const button of [byId('new-browser-close'), byId('new-browser-cancel')]) {
      button.addEventListener('click', () => this.dialog.close());
    }
    // Only a press that began outside the dialog closes it (see Settings).
    let pressedOutside = false;
    this.dialog.addEventListener('pointerdown', (event) => { pressedOutside = event.target === this.dialog; });
    this.dialog.addEventListener('click', (event) => {
      if (event.target === this.dialog && pressedOutside) this.dialog.close();
    });
    byId('new-browser-form').addEventListener('submit', (event) => {
      event.preventDefault();
      this.submit();
    });
  }

  open() {
    if (this.dialog.open) return;
    this.address.value = '';
    this.error.replaceChildren();
    this.dialog.showModal();
    this.address.focus();
    this.loadProxies();
  }

  async loadProxies() {
    // An answer to an older asking never replaces a newer one's.
    const asking = ++this.asked;
    let proxies;
    try {
      ({ proxies } = await request('GET', '/v1/proxies'));
    } catch (error) {
      if (asking === this.asked && this.dialog.open) showError(this.error, error);
      return;
    }
    if (asking !== this.asked) return;
    // What is chosen now, which may have been picked while the list was on its way, stays
    // chosen while it is still listed: so does the place last opened from.
    const chosen = this.egress.value;
    this.egress.replaceChildren(
      element('option', { value: DIRECT, text: 'This computer' }),
      // By country, so Sweden is found under S: the owner's own proxy first.
      ...proxies.map((proxy) => ({ value: proxy.egress, text: proxyLabel(proxy) }))
        .sort((one, other) => (other.value === 'proxy') - (one.value === 'proxy') || one.text.localeCompare(other.text))
        .map((option) => element('option', option)));
    this.onProxies(proxies);
    this.egress.value = [...this.egress.options].some((option) => option.value === chosen) ? chosen : DIRECT;
  }

  async submit() {
    const body = { address: this.address.value, egress: this.egress.value };
    const browser = await act(byId('open-browser'), this.error, 'Opening…',
                              () => request('POST', '/v1/console/browsers', { body }));
    if (browser === undefined) return;
    this.dialog.close();
    this.onOpened(browser);
  }
}
