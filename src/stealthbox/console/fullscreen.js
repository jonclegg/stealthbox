// Full screen for the browser view: the console's bar, cut to the picked browser's address
// and controls (Take over, Hand back), and its screen. The tabs and Settings step aside.
// The browser's own full screen where it has one for an element; iPhone Safari has none,
// so there the console just drops the tabs, and Escape or the button brings them back.
// In full screen the bar goes under the screen: on a Mac the menu bar drops over the
// top edge of the screen when the pointer nears it, and takes the clicks there.

import { byId } from './dom.js';

const ATTEMPTS = 10;
const RETRY_MS = 200;

function native() {
  return document.fullscreenElement || document.webkitFullscreenElement || null;
}

export function fullScreenOn() {
  return native() !== null || document.body.classList.contains('expanded');
}

// Chrome on a Mac turns element full screen into the window's own, animated; while that
// runs it can refuse to leave, so a refused request is tried again.
async function leave() {
  for (let attempt = 0; attempt < ATTEMPTS && native() !== null; attempt++) {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else document.webkitExitFullscreen();
    } catch {
      await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
    }
  }
}

function show() {
  const button = byId('full-screen');
  // The label says what the button does now; a pressed state on top would say it twice.
  const label = fullScreenOn() ? 'Exit full screen' : 'Full screen';
  button.setAttribute('aria-label', label);
  button.title = label;
  button.dataset.on = fullScreenOn() ? 'true' : 'false';
}

export async function leaveFullScreen() {
  await leave();
  document.body.classList.remove('expanded');
  show();
}

export function wireFullScreen() {
  const view = byId('app');
  byId('full-screen').addEventListener('click', async () => {
    if (fullScreenOn()) {
      await leaveFullScreen();
      return;
    }
    if (view.requestFullscreen) {
      await view.requestFullscreen().catch(() => document.body.classList.add('expanded'));
    } else if (view.webkitRequestFullscreen) {
      view.webkitRequestFullscreen();
    } else {
      document.body.classList.add('expanded');
    }
    show();
  });
  document.addEventListener('fullscreenchange', show);
  document.addEventListener('webkitfullscreenchange', show);
  document.addEventListener('keydown', (event) => {
    // An Escape typed into the remote browser (the phone's typing field sends it there) is not for the console.
    if (event.key !== 'Escape' || event.defaultPrevented || event.target.id === 'view-keys') return;
    if (document.body.classList.contains('expanded')) leaveFullScreen();
  });
}
