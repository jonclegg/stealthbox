// The console: what is open, and one of them live for the person to use.
//   /console               the list (beside the main browser's live view on a wide screen)
//   /console#tab/<id>      that tab of the main browser, brought to the front
//   /console#<task id>     that task's browser: its own, or the main browser at the task's tab
//   /console#/settings     settings (task ids never hold a "/")
//
// The main browser's live view always shows the tab in front, and Chrome lists that tab
// first, so the first tab is the one highlighted, whoever brought it forward.

import { ApiFailure, explanation, request } from './api.js';
import { byId } from './dom.js';
import { OpenList, siteOf } from './list.js';
import { LiveView } from './live.js';
import { Settings } from './settings.js';
import './viewport.js';

const TASK_ID = /^[A-Za-z0-9_-]{6,64}$/;
const TAB = /^tab\/[A-Za-z0-9]+$/;
const wide = matchMedia('(min-width: 900px)');
const app = byId('app');
const live = new LiveView();
const settings = new Settings();
const list = new OpenList(() => showOpen());
const sections = ['browser-screen', 'empty-screen', 'settings-screen', 'missing-screen'];
let shown = null;   // what the live view shows: 'main' or a task id; null for none

// The sign-in page's "you were signed out" flag has done its job once the console is open.
if (location.search) history.replaceState(null, '', `/console${location.hash}`);

function show(screen, section) {
  if (section !== 'browser-screen') delete app.dataset.full;
  app.dataset.screen = screen;
  for (const id of sections) byId(id).hidden = id !== section;
  if (screen === 'settings') byId('settings-link').setAttribute('aria-current', 'page');
  else byId('settings-link').removeAttribute('aria-current');
}

function showBrowser(target, moved) {
  shown = target;
  show(target === 'main' && location.hash === '' ? 'list' : 'browser', 'browser-screen');
  live.open(target);
  showOpen();
  if (moved && app.dataset.screen === 'browser') byId('browser-title').focus();
}

// The highlighted row and the address above the view, from the latest listing.
function showOpen() {
  live.nudge();
  if (list.listing === null || shown === null) return;
  const { tabs } = list.listing;
  if (shown === 'main') {
    const front = tabs[0];
    list.setOpen(front ? `tab/${front.id}` : null);
    byId('browser-title').textContent = front ? front.url : 'The browser';
    document.title = `${front ? siteOf(front.url) : 'Browser'} · Stealthbox console`;
    // No tab open: say so rather than show an empty screen.
    byId('browser-screen').hidden = tabs.length === 0;
    byId('empty-screen').hidden = tabs.length !== 0;
  } else {
    const task = list.find(shown);
    list.setOpen(shown);
    byId('browser-title').textContent = task ? `${task.site || 'No site yet'} · ${task.message}` : shown;
    document.title = `${task?.site || 'Task'} · Stealthbox console`;
  }
}

function showMissing(text) {
  if (typeof text !== 'string') text = explanation(text).text;
  shown = null;
  live.close();
  list.setOpen(null);
  show('browser', 'missing-screen');
  document.title = 'Not open · Stealthbox console';
  byId('missing-text').textContent = text;
}

async function openTask(taskId, moved) {
  let task;
  try {
    task = await request('GET', `/v1/tasks/${encodeURIComponent(taskId)}`);
  } catch (error) {
    if (error.name === 'AbortError' || error.status === 401 || location.hash.slice(1) !== taskId) return;
    return showMissing(error.status === 404 ? `Stealthbox has no task ${taskId}.` : error);
  }
  if (location.hash.slice(1) !== taskId) return;   // the person moved on meanwhile
  if (task.closed) return showMissing(`Task ${taskId} is closed; its browser is gone.`);
  if (task.tab === null) return showBrowser(taskId, moved);
  // A task in a caller's tab works in the main browser: show that tab.
  await front(task.tab, moved);
}

// Bring a tab of the main browser to the front and show the main browser.
async function front(tab, moved) {
  const asked = location.hash;
  try {
    await request('POST', `/v1/open/tabs/${encodeURIComponent(tab)}/front`);
  } catch (error) {
    if (error.name === 'AbortError' || error.status === 401 || location.hash !== asked) return;
    return showMissing(error instanceof ApiFailure && error.status === 404 ? 'That tab is not open any more.' : error);
  }
  if (location.hash !== asked) return;   // the person moved on meanwhile
  showBrowser('main', moved);
}

async function route(moved) {
  const hash = decodeURIComponent(location.hash.slice(1));
  if (hash === '/settings') {
    shown = null;
    live.close();
    list.setOpen(null);
    show('settings', 'settings-screen');
    document.title = 'Settings · Stealthbox console';
    settings.open();
    if (moved) byId('settings-title').focus();
  } else if (hash === '') {
    if (wide.matches) showBrowser('main', moved);
    else {
      // On a phone the list is its own screen: no live view behind it.
      shown = null;
      live.close();
      show('list', 'browser-screen');
    }
  } else if (TAB.test(hash)) {
    await front(hash.slice(4), moved);
  } else if (TASK_ID.test(hash)) {
    await openTask(hash, moved);
  } else {
    showMissing('The console has no such page.');
  }
}

// Full screen: the live view fills the window (CSS, which works everywhere, an iPhone and a
// page in a frame too), and the browser hides its own bars where it lets a page ask. Esc or
// the button in the corner leaves it.
function setFull(on) {
  if (on) {
    app.dataset.full = '';
    // Refused in a frame and on an iPhone: the view still fills the window.
    if (document.fullscreenEnabled && !document.fullscreenElement) document.documentElement.requestFullscreen().catch(() => {});
    byId('view').querySelector('canvas')?.focus();
  } else {
    delete app.dataset.full;
    if (document.fullscreenElement) document.exitFullscreen();
    byId('full-screen').focus();
  }
}
byId('full-screen').addEventListener('click', () => setFull(true));
byId('exit-full').addEventListener('click', () => setFull(false));
// Esc in the browser's own full screen ends it first; the window fill goes with it.
document.addEventListener('fullscreenchange', () => { if (!document.fullscreenElement && 'full' in app.dataset) setFull(false); });
// Before noVNC sends it to the remote page.
addEventListener('keydown', (event) => {
  if (event.key !== 'Escape' || !('full' in app.dataset)) return;
  event.preventDefault();
  event.stopPropagation();
  setFull(false);
}, true);

addEventListener('hashchange', () => route(true));
wide.addEventListener('change', () => { if (location.hash === '') route(false); });
route(false);
list.start();
