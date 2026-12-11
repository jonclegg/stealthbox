// Typing and pasting into the remote browser.
//
// A physical keyboard types straight into noVNC's canvas once it has focus. A touch screen
// shows a keyboard only for a text field, so the Keyboard button focuses an invisible one
// over the view, and what is typed there is sent as key presses. Paste puts the text on
// the remote clipboard and presses Ctrl+V there: the remote browser runs on Linux.
// Copy goes the other way: what the remote browser copies arrives as the RFB server's cut
// text, and after a copy key it is put on this computer's clipboard (or, where the browser
// refuses that, the Copy button does it).

import KeyTable from './novnc/core/input/keysym.js';
import keysyms from './novnc/core/input/keysymdef.js';
import { byId, element } from './dom.js';

const SPECIAL = {
  Backspace: [KeyTable.XK_BackSpace, 'Backspace'], Enter: [KeyTable.XK_Return, 'Enter'], Tab: [KeyTable.XK_Tab, 'Tab'],
  Escape: [KeyTable.XK_Escape, 'Escape'], Delete: [KeyTable.XK_Delete, 'Delete'], Home: [KeyTable.XK_Home, 'Home'],
  End: [KeyTable.XK_End, 'End'], ArrowLeft: [KeyTable.XK_Left, 'ArrowLeft'], ArrowRight: [KeyTable.XK_Right, 'ArrowRight'],
  ArrowUp: [KeyTable.XK_Up, 'ArrowUp'], ArrowDown: [KeyTable.XK_Down, 'ArrowDown'],
};
// A Mac's Command shortcuts are Control ones on the remote's Linux: Command with one of
// these is sent as Control with it (select all, copy, cut, undo, redo).
const COMMAND_AS_CONTROL = new Set(['a', 'c', 'x', 'z', 'y']);
// The remote clipboard's text that arrives this soon after a copy key is that copy; when
// none has come this soon, the copy left the remote clipboard unchanged.
const COPY_WINDOW_MS = 3000;
const UNCHANGED_AFTER_MS = 1500;
// How long what Copy or Paste did stays on screen.
const NOTE_SECONDS = 4;
// The field always holds this, so a phone keyboard's backspace has something to delete
// (Android's keyboards report most keys as "Unidentified" and only the input says what happened).
const KEEP = '··';

export function typeText(rfb, text) {
  for (const character of text) {
    if (character === '\n') rfb.sendKey(KeyTable.XK_Return, 'Enter');
    else rfb.sendKey(keysyms.lookup(character.codePointAt(0)), null);
  }
}

// Control+key on the remote, with any Command key the remote holds let go for it and pressed
// again after: on a Mac noVNC sends the left Command as Alt and the right one as Super (as
// RealVNC and TigerVNC do), and Control+Alt+V is no paste there. noVNC's own list of the keys
// it has sent down (the vendored 1.7.0's) says which; pressed again, it stays in step with
// noVNC, so the next Command shortcut while the key is held goes as before.
function pressWithControl(rfb, keysym, code) {
  const held = rfb._keyboard._keyDownList;
  const command = ['MetaLeft', 'MetaRight'].filter((each) => each in held).map((each) => [held[each], each]);
  for (const [sym, each] of command) rfb.sendKey(sym, each, false);
  rfb.sendKey(KeyTable.XK_Control_L, 'ControlLeft', true);
  rfb.sendKey(keysym, code);
  rfb.sendKey(KeyTable.XK_Control_L, 'ControlLeft', false);
  for (const [sym, each] of command) rfb.sendKey(sym, each, true);
}

export function pasteText(rfb, text) {
  rfb.clipboardPasteFrom(text);
  pressWithControl(rfb, KeyTable.XK_v, 'KeyV');
}

export function wireKeyboard(live) {
  const view = byId('view'), field = byId('view-keys'), keyboardButton = byId('keyboard-button');
  const pasteButton = byId('paste-button'), copyButton = byId('copy-button');
  const error = byId('view-error'), note = byId('view-note');
  const app = byId('app');
  const touch = matchMedia('(pointer: coarse)');
  let allowed = false;

  const reset = () => {
    field.value = KEEP;
    field.setSelectionRange(KEEP.length, KEEP.length);
  };
  const usable = () => allowed && live.rfb !== null;
  const sendSpecial = (key) => live.rfb.sendKey(...SPECIAL[key]);
  let noteTimer = null;
  const tell = (text) => {
    note.textContent = text;
    error.replaceChildren();
    clearTimeout(noteTimer);
    noteTimer = setTimeout(() => { if (note.textContent === text) note.textContent = ''; }, NOTE_SECONDS * 1000);
  };

  // A press on either button leaves the focus in the typing field: its blur would bring back
  // the bars hidden while typing and move the button out from under the finger.
  for (const button of [keyboardButton, pasteButton, copyButton]) {
    button.addEventListener('mousedown', (event) => event.preventDefault());
  }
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

  // What the remote browser last copied (the RFB server's cut text), and when a copy key
  // was last pressed in the view.
  let remoteText = '';
  let copyPressedAt = 0;
  let copyArrived = false;     // the remote's text came after the last copy key
  const copyHere = async (text) => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      return false;
    }
    tell('Copied to this computer.');
    return true;
  };
  const deliver = async (text) => {
    if (!await copyHere(text)) tell('Copied in the browser. Press Copy to bring it to this computer.');
  };
  copyButton.addEventListener('click', async () => {
    error.replaceChildren();
    note.textContent = '';
    if (!remoteText) {
      tell('Nothing copied in the browser yet. Select text there and press Ctrl+C (⌘C on a Mac).');
      return;
    }
    if (!await copyHere(remoteText)) {
      error.replaceChildren('This browser did not let the console write to the clipboard.');
    }
  });

  // Command shortcuts from a Mac, sent as Control shortcuts; a copy key starts the wait for
  // the copied text.
  view.addEventListener('keydown', (event) => {
    if (!usable() || event.target.tagName !== 'CANVAS') return;
    const key = event.key.toLowerCase();
    if ((event.ctrlKey || event.metaKey) && (key === 'c' || key === 'x')) {
      const pressedAt = copyPressedAt = Date.now();
      copyArrived = false;
      // x11vnc sends nothing when a copy leaves the remote clipboard as it was (the same text
      // again): then what it holds is the text last sent, and that goes here instead.
      setTimeout(() => {
        if (copyPressedAt === pressedAt && !copyArrived && remoteText && usable()) deliver(remoteText);
      }, UNCHANGED_AFTER_MS);
    }
    if (event.metaKey && !event.ctrlKey && COMMAND_AS_CONTROL.has(key)) {
      event.preventDefault();
      event.stopPropagation();
      pressWithControl(live.rfb, keysyms.lookup(key.codePointAt(0)), `Key${key.toUpperCase()}`);
    }
  }, true);

  // Cmd or Ctrl+V on the canvas: the page's own clipboard text, pasted remotely. The key
  // press is kept from noVNC (which would paste the remote clipboard's old text) and the
  // browser then fires its paste event, which carries what the person copied.
  view.addEventListener('keydown', (event) => {
    if (!usable() || event.target.tagName !== 'CANVAS') return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'v') {
      event.stopPropagation();
    }
  }, true);
  view.addEventListener('paste', (event) => {
    if (!usable() || event.target.tagName !== 'CANVAS') return;
    event.preventDefault();
    pasteText(live.rfb, event.clipboardData.getData('text/plain'));
  });

  // noVNC sends every key to the remote browser, Tab included, so a keyboard alone could
  // never leave the view: F6 (the browser's own "next pane" key) leaves it, for the task's
  // controls in the bar (Hand back, when the owner took over).
  view.addEventListener('keydown', (event) => {
    if (event.key !== 'F6' || event.target.tagName !== 'CANVAS') return;
    event.preventDefault();
    event.stopPropagation();
    [...byId('browser-actions').querySelectorAll('button')].find((button) => !button.hidden)?.focus();
  }, true);

  return {
    // The remote clipboard changed: right after a copy key, onto this computer's clipboard.
    async copied(text) {
      remoteText = text;
      if (!usable() || Date.now() - copyPressedAt > COPY_WINDOW_MS) return;
      copyArrived = true;
      await deliver(text);
    },
    // Another browser: what this one copied is not its.
    forget() {
      remoteText = '';
      copyPressedAt = 0;
    },
    allow(on) {
      allowed = on;
      keyboardButton.hidden = !on || !touch.matches;
      pasteButton.hidden = !on;
      copyButton.hidden = !on;
      // The bar goes with its buttons, set here rather than by a :has() rule, so the screen's
      // size is settled in the same moment the tag says the owner has control.
      pasteButton.parentElement.hidden = !on;
      if (!on) {
        if (document.activeElement === field) field.blur();
        note.textContent = '';
      }
    },
  };
}
