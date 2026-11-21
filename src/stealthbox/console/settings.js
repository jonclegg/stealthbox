// Settings: the console password, the signed-in devices, saved logins, what is set up and
// the address to open the console from elsewhere. Read when the screen opens; nothing here polls.

import { act, confirmFirst } from './action.js';
import { request, showError, signedOut } from './api.js';
import { announce, byId, element, fullTime, isLoopback } from './dom.js';
import { wireNewPassword } from './strength.js';

export class Settings {
  constructor() {
    this.wirePassword();
    confirmFirst(byId('sign-out-all'), byId('sign-out-all-confirm'), byId('sign-out-all-yes'), byId('sign-out-all-no'),
      async () => {
        const answer = await act(byId('sign-out-all-yes'), byId('sign-out-all-error'), 'Signing out…',
                                 () => request('POST', '/v1/devices/sign-out-all'));
        // This device is signed out too: the sign-in page says so.
        if (answer !== undefined) signedOut();
        return answer;
      });
    this.wireShare();
  }

  open() {
    for (const note of ['password-note', 'devices-note', 'logins-note', 'copy-note']) byId(note).textContent = '';
    this.load('devices', '/v1/devices', (body) => body.devices, (device) => this.device(device));
    this.load('logins', '/v1/logins', (body) => body.logins, (login) => this.login(login),
              'None saved. A task that needs a login gives you a link to save one.');
    this.load('setup', '/v1/status', (status) => this.setUp(status), (row) => row);
  }

  // What is set up, as rows; the share's address goes to the share card.
  setUp(status) {
    this.showShare(status.share_url);
    const fact = (name, value) => element('li', { className: 'item' },
                                          element('p', { className: 'item-name', text: name }),
                                          element('p', { className: 'item-detail', text: value }));
    return [
      fact('Browser', status.ready ? 'Ready' : 'Starting. Look again in a minute.'),
      fact('Model key', status.model_key_set ? 'Set'
        : 'Not set. Run stealthbox key on the computer running Stealthbox for a link to set it.'),
      fact('Share link', status.share_url ? 'On' : 'Off'),
      fact('Version', status.version),
    ];
  }

  async load(listId, path, pick, render, emptyText) {
    const list = byId(listId);
    list.replaceChildren(element('li', { className: 'hint', text: 'Loading…' }));
    try {
      const items = pick(await request('GET', path));
      list.replaceChildren(...items.map(render));
      if (items.length === 0) list.replaceChildren(element('li', { className: 'hint', text: emptyText }));
    } catch (error) {
      const slot = element('p', { className: 'error', role: 'alert' });
      showError(slot, error);
      const retry = element('button', { className: 'button', type: 'button', text: 'Try again' });
      retry.addEventListener('click', () => this.load(listId, path, pick, render, emptyText));
      list.replaceChildren(element('li', {}, slot, retry));
    }
  }

  // One row with a button that asks first, then calls the API and removes the row.
  item({ name, detail, label, question, working, method, path, noteId, doneText, afterwards }) {
    const trigger = element('button', { className: 'button danger', type: 'button', text: label });
    const yes = element('button', { className: 'button danger filled', type: 'button', text: label });
    const no = element('button', { className: 'button', type: 'button', text: 'Cancel' });
    const error = element('p', { className: 'error', role: 'alert' });
    const box = element('div', { className: 'confirm', hidden: true }, element('p', { text: question }), yes, no, error);
    const row = element('li', { className: 'item' }, name, element('p', { className: 'item-detail', text: detail }),
                        trigger, box);
    confirmFirst(trigger, box, yes, no, async () => {
      const answer = await act(yes, error, working, () => request(method, path));
      if (answer !== undefined) {
        const list = row.parentElement;
        row.remove();
        byId(noteId).textContent = doneText;
        announce(doneText);
        list.querySelector('button')?.focus();
        afterwards?.();
      }
      return answer;
    });
    return row;
  }

  device(device) {
    const name = element('p', { className: 'item-name', text: device.label },
                         device.current ? element('span', { className: 'tag', text: 'This device' }) : null);
    return this.item({
      name, detail: `${device.host} · Signed in ${fullTime(device.signed_in)}`, label: 'Sign out',
      question: device.current ? 'Sign out this device?' : `Sign out ${device.label}?`, working: 'Signing out…',
      method: 'POST', path: `/v1/devices/${encodeURIComponent(device.id)}/sign-out`, noteId: 'devices-note',
      doneText: `Signed out ${device.label}.`, afterwards: device.current ? signedOut : null,
    });
  }

  login(login) {
    const name = element('p', { className: 'item-name', text: login.site });
    return this.item({
      name, detail: `${login.username} · Saved ${fullTime(login.when)}`, label: 'Forget',
      question: `Forget the login for ${login.site}? A task that needs it will ask you to save it again.`,
      working: 'Forgetting…', method: 'DELETE', path: `/v1/logins/${encodeURIComponent(login.site)}`,
      noteId: 'logins-note', doneText: `Forgot the login for ${login.site}.`,
    });
  }

  wirePassword() {
    const form = byId('password-form'), button = byId('change-password'), current = byId('current-password');
    const fields = {
      password: byId('new-password'), again: byId('again-password'), segments: byId('new-password-segments'),
      verdict: byId('new-password-verdict'), advice: byId('new-password-advice'), tick: byId('again-password-tick'),
      error: byId('again-password-error'), show: byId('show-passwords'),
    };
    let valid = false;
    const decide = () => { button.disabled = !valid || !current.value; };
    const recheck = wireNewPassword(fields, (pairValid) => { valid = pairValid; decide(); });
    current.addEventListener('input', decide);
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      byId('password-note').textContent = '';
      const body = { current: current.value, password: fields.password.value, again: fields.again.value };
      const answer = await act(button, byId('password-error'), 'Changing…', () => request('POST', '/v1/password', { body }));
      decide();
      if (answer === undefined) return;
      form.reset();
      recheck();
      this.open();
      byId('password-note').textContent = 'Password changed. Every other device is signed out.';
    });
  }

  // The address for other devices: the share's while there is one, else this one when it
  // is not this computer's own.
  showShare(shareUrl) {
    const address = shareUrl ? `${shareUrl}/console` : isLoopback(location.hostname) ? null : `${location.origin}/console`;
    this.shareAddress = address;
    byId('share-remote').hidden = address === null;
    byId('share-local').hidden = address !== null;
    byId('share-address').textContent = address ?? '';
  }

  wireShare() {
    this.showShare(null);
    byId('copy-address').addEventListener('click', async () => {
      byId('copy-error').textContent = '';
      try {
        await navigator.clipboard.writeText(this.shareAddress);
      } catch {
        byId('copy-error').textContent = 'This browser did not let the console copy. Select the address and copy it.';
        return;
      }
      byId('copy-note').textContent = 'Copied.';
    });
  }
}
