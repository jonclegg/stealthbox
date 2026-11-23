// Typing, copying and pasting in the remote browser.
//
// A physical keyboard types straight into noVNC's canvas once it has focus. A touch screen
// shows a keyboard only for a text field, so the Keyboard button focuses an invisible one
// over the view, and what is typed there is sent as key presses. Paste puts the text on
// the remote clipboard and presses Ctrl+V there: the remote browser runs on Linux.
//
// On a Mac, Command is sent as Control, so ⌘C, ⌘V, ⌘A, ⌘X and ⌘Z do there what they do
// here. noVNC on its own sends Command as Alt, and Alt+V is no paste on Linux.

import KeyTable from './novnc/core/input/keysym.js';
import keysyms from './novnc/core/input/keysymdef.js';
import { isIOS, isMac } from './novnc/core/util/browser.js';
import { byId, element } from './dom.js';

const COMMAND_KEYS = new Set(['MetaLeft', 'MetaRight']);

const SPECIAL = {
  Backspace: [KeyTable.XK_BackSpace, 'Backspace'], Enter: [KeyTable.XK_Return, 'Enter'], Tab: [KeyTable.XK_Tab, 'Tab'],
  Escape: [KeyTable.XK_Escape, 'Escape'], Delete: [KeyTable.XK_Delete, 'Delete'], Home: [KeyTable.XK_Home, 'Home'],
  End: [KeyTable.XK_End, 'End'], ArrowLeft: [KeyTable.XK_Left, 'ArrowLeft'], ArrowRight: [KeyTable.XK_Right, 'ArrowRight'],
  ArrowUp: [KeyTable.XK_Up, 'ArrowUp'], ArrowDown: [KeyTable.XK_Down, 'ArrowDown'],
};
// The field always holds this, so a phone keyboard's backspace has something to delete
// (Android's keyboards report most keys as "Unidentified" and only the input says what happened).
const KEEP = '··';

export function typeText(rfb, text) {
  for (const character of text) {
    if (character === '\n') rfb.sendKey(KeyTable.XK_Return, 'Enter');
    else rfb.sendKey(keysyms.lookup(character.codePointAt(0)), null);
  }
}

// `controlHeld`: the person is holding Control (or Command, sent as Control) on the remote
// already, so only the V is pressed; pressing and letting go of Control here would leave the
// remote without it while their finger is still on the key.
export function pasteText(rfb, text, controlHeld = false) {
  rfb.clipboardPasteFrom(text);
  if (!controlHeld) rfb.sendKey(KeyTable.XK_Control_L, 'ControlLeft', true);
  rfb.sendKey(KeyTable.XK_v, 'KeyV');
  if (!controlHeld) rfb.sendKey(KeyTable.XK_Control_L, 'ControlLeft', false);
}

export function wireKeyboard(live) {
  const view = byId('view'), field = byId('view-keys'), keyboardButton = byId('keyboard-button');
  const pasteButton = byId('paste-button'), error = byId('view-error'), note = byId('view-note');
  const app = byId('app');
  const touch = matchMedia('(pointer: coarse)');
  let allowed = false;

  const reset = () => {
    field.value = KEEP;
    field.setSelectionRange(KEEP.length, KEEP.length);
  };
  const usable = () => allowed && live.rfb !== null;
  const sendSpecial = (key) => live.rfb.sendKey(...SPECIAL[key]);
  const tell = (text) => {
    note.textContent = text;
    error.replaceChildren();
  };

  keyboardButton.addEventListener('click', () => {
    if (document.activeElement === field) {
      field.blur();
      return;
    }
    reset();
    field.focus();
  });
  field.addEventListener('focus', () => {
    app.dataset.typing = '';
    keyboardButton.setAttribute('aria-pressed', 'true');
  });
  field.addEventListener('blur', () => {
    delete app.dataset.typing;
    keyboardButton.setAttribute('aria-pressed', 'false');
  });
  field.addEventListener('keydown', (event) => {
    if (!usable() || event.isComposing || !(event.key in SPECIAL)) return;
    event.preventDefault();
    sendSpecial(event.key);
  });
  field.addEventListener('input', (event) => {
    if (event.isComposing || !usable()) return;
    if (event.inputType === 'insertText' || event.inputType === 'insertReplacementText') typeText(live.rfb, event.data || '');
    else if (event.inputType === 'insertLineBreak') sendSpecial('Enter');
    else if (event.inputType === 'deleteContentBackward') sendSpecial('Backspace');
    else if (event.inputType === 'deleteContentForward') sendSpecial('Delete');
    reset();
  });
  field.addEventListener('compositionend', (event) => {
    if (usable()) typeText(live.rfb, event.data || '');
    reset();
  });
  field.addEventListener('paste', (event) => {
    event.preventDefault();
    if (usable()) typeText(live.rfb, event.clipboardData.getData('text/plain'));
  });

  pasteButton.addEventListener('click', async () => {
    error.replaceChildren();
    note.textContent = '';
    let text;
    try {
      text = await navigator.clipboard.readText();
    } catch {
      const instead = touch.matches ? 'Tap Keyboard, then paste there.'
        : 'Click the browser, then press Ctrl+V (⌘V on a Mac).';
      error.replaceChildren('This browser did not let the console read the clipboard. ',
                            element('span', { className: 'next', text: instead }));
      return;
    }
    if (!usable()) return;
    if (!text) {
      tell('The clipboard is empty.');
      return;
    }
    pasteText(live.rfb, text);
    tell('Pasted into the browser.');
  });

  // On a Mac, Command goes to the remote as Control, and is kept from noVNC (which would send
  // Alt). Its default is left alone, so ⌘V still makes the browser fire its paste event.
  const mac = isMac() || isIOS();
  let commandDown = false;
  const command = (down) => {
    if (commandDown === down) return;
    commandDown = down;
    if (live.rfb !== null) live.rfb.sendKey(KeyTable.XK_Control_L, 'ControlLeft', down);
  };
  view.addEventListener('keydown', (event) => {
    if (!mac || !usable() || event.target.tagName !== 'CANVAS' || !COMMAND_KEYS.has(event.code)) return;
    event.stopPropagation();
    command(true);
  }, true);
  view.addEventListener('keyup', (event) => {
    if (!mac || !COMMAND_KEYS.has(event.code)) return;
    event.stopPropagation();
    command(false);
  }, true);
  // ⌘-Tab away never sends the key up here: let go of Control there too.
  addEventListener('blur', () => command(false));

  // Cmd or Ctrl+V on the canvas: the page's own clipboard text, pasted remotely. The key
  // press is kept from noVNC (which would paste the remote clipboard's old text) and the
  // browser then fires its paste event, which carries what the person copied.
  view.addEventListener('keydown', (event) => {
    if (!usable() || event.target.tagName !== 'CANVAS') return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'v') event.stopPropagation();
    // Ctrl or ⌘ with C or X: what the remote copies next comes back to this computer.
    if ((event.ctrlKey || event.metaKey) && ['c', 'x'].includes(event.key.toLowerCase())) live.copyAsked();
  }, true);
  view.addEventListener('paste', (event) => {
    if (!usable() || event.target.tagName !== 'CANVAS') return;
    event.preventDefault();
    // Control is held on the remote: noVNC sent it, or Command went as Control.
    pasteText(live.rfb, event.clipboardData.getData('text/plain'), true);
  });

  // noVNC sends every key to the remote browser, Tab included, so a keyboard alone could
  // never leave the view: F6 (the browser's own "next pane" key) leaves it, for the bar above.
  view.addEventListener('keydown', (event) => {
    if (event.key !== 'F6' || event.target.tagName !== 'CANVAS') return;
    event.preventDefault();
    event.stopPropagation();
    if ('full' in app.dataset) byId('exit-full').click();
    byId('browser-title').focus();
  }, true);

  return {
    allow(on) {
      allowed = on;
      keyboardButton.hidden = !on || !touch.matches;
      pasteButton.hidden = !on;
      if (!on) {
        if (document.activeElement === field) field.blur();
        note.textContent = '';
      }
    },
  };
}
