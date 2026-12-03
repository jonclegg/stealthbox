// Settings: a dialog over the console. The model key and the console password, each behind
// a button that opens its form, the signed-in devices, the address to open the console from
// a phone, and the version. Both the key and the password are optional: with no password the
// console opens on this computer only. Read each time the dialog opens; nothing here polls.

import { act, confirmFirst } from './action.js';
import { request, showError, signedOut } from './api.js';
import { announce, byId, element, fullTime, isLoopback } from './dom.js';
import { wireNewPassword } from './strength.js';

const PASSWORD_IS_FOR = 'Signs you in to this console.';
const NO_PASSWORD = 'None. The console opens without one on this computer only. Set one if other people use this computer.';
const KEY_SET = 'Set. Stealthbox\'s agent can get a bot past bot checks.';
const NO_KEY = 'Not set. Optional: add an OpenRouter key so Stealthbox\'s agent can get a bot past bot checks (a captcha, a press-and-hold).';

export class Settings {
  constructor() {
    this.dialog = byId('settings');
    byId('settings-link').addEventListener('click', () => this.open());
    byId('settings-close').addEventListener('click', () => this.dialog.close());
    // A press outside the dialog lands on the dialog element itself (its backdrop). Only a
    // press that also began there closes it: a drag that selects text in a field and ends
    // outside is a click on the dialog too, and would throw away what was typed.
    let pressedOutside = false;
    this.dialog.addEventListener('pointerdown', (event) => { pressedOutside = event.target === this.dialog; });
    this.dialog.addEventListener('click', (event) => {
      if (event.target === this.dialog && pressedOutside) this.dialog.close();
    });
    // Closed, it keeps nothing half done: no open form, no question waiting for a yes.
    this.dialog.addEventListener('close', () => {
      this.showPasswordForm(false);
      this.showKeyForm(false);
      this.shutSignOutAll();
      for (const slot of ['sign-out-all-error', 'copy-error']) byId(slot).replaceChildren();
    });
    this.loads = { devices: 0, status: 0 };
    this.passwordNote = null;
    // Until the status says otherwise, there is a password to change.
    this.passwordSet = true;
    this.wirePassword();
    this.wireKey();
    this.shutSignOutAll = confirmFirst(byId('sign-out-all'), byId('sign-out-all-confirm'), byId('sign-out-all-yes'), byId('sign-out-all-no'),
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
    if (this.dialog.open) return;
    for (const note of ['devices-note', 'copy-note']) byId(note).textContent = '';
    // A change that finished after the dialog was closed is said now.
    byId('password-note').textContent = this.passwordNote ?? (this.passwordSet ? PASSWORD_IS_FOR : NO_PASSWORD);
    this.passwordNote = null;
    this.dialog.showModal();
    this.loadDevices();
    this.loadStatus();
  }

  async loadDevices() {
    const list = byId('devices');
    list.replaceChildren(element('li', { className: 'hint', text: 'Loading…' }));
    // An answer to an older asking never replaces a newer one's.
    const asking = ++this.loads.devices;
    try {
      const { devices } = await request('GET', '/v1/devices');
      if (asking === this.loads.devices) list.replaceChildren(...devices.map((device) => this.device(device)));
    } catch (error) {
      if (asking === this.loads.devices) list.replaceChildren(element('li', {}, this.failure(error, () => this.loadDevices())));
    }
  }

  // The share's address, the version, and whether the key and the password are set.
  async loadStatus() {
    const slot = byId('settings-error');
    slot.replaceChildren();
    const asking = ++this.loads.status;
    try {
      const status = await request('GET', '/v1/status');
      if (asking !== this.loads.status) return;
      this.showKey(status.model_key_set);
      this.showPasswordSet(status.console_password_set);
      byId('version').textContent = `Stealthbox ${status.version}`;
      this.showShare(status.share_url);
    } catch (error) {
      if (asking === this.loads.status) slot.replaceChildren(this.failure(error, () => this.loadStatus()));
    }
  }

  failure(error, again) {
    const slot = element('p', { className: 'error', role: 'alert' });
    showError(slot, error);
    const retry = element('button', { className: 'button small', type: 'button', text: 'Try again' });
    retry.addEventListener('click', again);
    return element('div', { className: 'failure' }, slot, retry);
  }

  // One device: its name, when it signed in, and Sign out, which asks first.
  device(device) {
    const trigger = element('button', { className: 'link', type: 'button', text: 'Sign out' });
    const yes = element('button', { className: 'button small danger filled', type: 'button', text: 'Sign out' });
    const no = element('button', { className: 'button small', type: 'button', text: 'Cancel' });
    const error = element('p', { className: 'error', role: 'alert' });
    const question = device.current ? 'Sign out this device?' : `Sign out ${device.label}?`;
    const box = element('div', { className: 'confirm', hidden: true }, element('p', { text: question }), yes, no, error);
    const row = element('li', { className: 'item' },
      element('p', { className: 'item-name', text: device.label },
              device.current ? element('span', { className: 'tag', text: 'This device' }) : null),
      element('p', { className: 'item-detail', text: `Signed in ${fullTime(device.signed_in)}` }),
      trigger, box);
    confirmFirst(trigger, box, yes, no, async () => {
      const answer = await act(yes, error, 'Signing out…',
                               () => request('POST', `/v1/devices/${encodeURIComponent(device.id)}/sign-out`));
      if (answer === undefined) return answer;
      if (device.current) {
        signedOut();
        return answer;
      }
      row.remove();
      byId('devices-note').textContent = `Signed out ${device.label}.`;
      announce(byId('devices-note').textContent);
      byId('devices').querySelector('button')?.focus();
      return answer;
    });
    return row;
  }

  // With no password there is no current one to give, and nobody signed in to list.
  showPasswordSet(set) {
    const wasSet = this.passwordSet;
    this.passwordSet = set;
    byId('password-open').textContent = set ? 'Change…' : 'Set…';
    byId('current-password-part').hidden = !set;
    byId('change-password').textContent = set ? 'Change password' : 'Set password';
    byId('password-effect').textContent = set ? 'Changing it signs out every other device.'
                                              : 'Once it is set, every device signs in with it, this one included.';
    byId('devices-group').hidden = !set;
    this.decidePassword();
    const form = byId('password-form');
    if (!form.hidden && !set && document.activeElement === byId('current-password')) byId('new-password').focus();
    const note = byId('password-note');
    if (note.textContent === (wasSet ? PASSWORD_IS_FOR : NO_PASSWORD)) note.textContent = set ? PASSWORD_IS_FOR : NO_PASSWORD;
  }

  showPasswordForm(shown) {
    const form = byId('password-form'), opener = byId('password-open');
    form.hidden = !shown;
    opener.hidden = shown;
    opener.setAttribute('aria-expanded', String(shown));
    if (shown) byId(this.passwordSet ? 'current-password' : 'new-password').focus();
    else this.resetPassword();
  }

  wirePassword() {
    const form = byId('password-form'), button = byId('change-password'), current = byId('current-password');
    const fields = {
      password: byId('new-password'), again: byId('again-password'), segments: byId('new-password-segments'),
      verdict: byId('new-password-verdict'), advice: byId('new-password-advice'), tick: byId('again-password-tick'),
      error: byId('again-password-error'), show: byId('show-passwords'),
    };
    let valid = false;
    const decide = () => { button.disabled = !valid || (this.passwordSet && !current.value); };
    this.decidePassword = decide;
    const recheck = wireNewPassword(fields, (pairValid) => { valid = pairValid; decide(); });
    this.resetPassword = () => {
      form.reset();
      // Shown passwords are hidden again: the next one must not be typed in plain sight.
      if (fields.password.type === 'text') fields.show.click();
      byId('password-error').replaceChildren();
      recheck();
    };
    current.addEventListener('input', decide);
    byId('password-open').addEventListener('click', () => this.showPasswordForm(true));
    byId('password-cancel').addEventListener('click', () => {
      this.showPasswordForm(false);
      byId('password-open').focus();
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const first = !this.passwordSet;
      const body = { password: fields.password.value, again: fields.again.value };
      if (!first) body.current = current.value;
      const answer = await act(button, byId('password-error'), first ? 'Setting…' : 'Changing…',
                               () => request('POST', '/v1/password', { body }));
      decide();
      if (answer === undefined) return;
      if (first) this.showPasswordSet(true);
      const changed = first ? 'Password set. This browser is signed in with it.'
                            : 'Password changed. Every other device is signed out.';
      announce(changed);
      if (!this.dialog.open) {
        this.passwordNote = changed;
        return;
      }
      this.showPasswordForm(false);
      byId('password-note').textContent = changed;
      byId('password-open').focus();
      this.loadDevices();
    });
  }

  showKey(set) {
    byId('key-note').textContent = set ? KEY_SET : NO_KEY;
    byId('key-open').textContent = set ? 'Replace…' : 'Add…';
  }

  showKeyForm(shown) {
    const form = byId('key-form'), opener = byId('key-open');
    form.hidden = !shown;
    opener.hidden = shown;
    opener.setAttribute('aria-expanded', String(shown));
    if (shown) {
      byId('model-key').focus();
      return;
    }
    form.reset();
    byId('key-error').replaceChildren();
  }

  // OpenRouter checks the key before it is saved, so a wrong one is said here, not in a task.
  wireKey() {
    const form = byId('key-form'), button = byId('save-key'), field = byId('model-key');
    const decide = () => { button.disabled = !field.value.trim(); };
    decide();
    field.addEventListener('input', decide);
    byId('key-open').addEventListener('click', () => this.showKeyForm(true));
    byId('key-cancel').addEventListener('click', () => {
      this.showKeyForm(false);
      byId('key-open').focus();
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const answer = await act(button, byId('key-error'), 'Checking with OpenRouter…',
                               () => request('POST', '/v1/key', { body: { key: field.value.trim() } }));
      decide();
      if (answer === undefined) return;
      this.showKeyForm(false);
      this.showKey(true);
      byId('key-note').textContent = 'Saved. OpenRouter accepted the key.';
      announce(byId('key-note').textContent);
      byId('key-open').focus();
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
