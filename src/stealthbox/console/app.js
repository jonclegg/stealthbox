// The console: which screen the address asks for, and the parts that fill it.
//   /console               the task list (beside an empty page on a wide screen)
//   /console#<task id>     that task
//   /console#/settings     settings (task ids never hold a "/")

import { byId } from './dom.js';
import { TaskList } from './list.js';
import { Settings } from './settings.js';
import { TaskView } from './task.js';
import './viewport.js';

const TASK_ID = /^[A-Za-z0-9_-]{6,64}$/;
const app = byId('app');
const list = new TaskList(() => showNeedsCount());
const task = new TaskView(list, (id) => showMissing(id));
const settings = new Settings();
const sections = ['empty-screen', 'task-screen', 'settings-screen', 'missing-screen'];

// The sign-in page's "you were signed out" flag has done its job once the console is open.
if (location.search) history.replaceState(null, '', `/console${location.hash}`);

function show(screen, section) {
  app.dataset.screen = screen;
  for (const id of sections) byId(id).hidden = id !== section;
  if (screen === 'settings') byId('settings-link').setAttribute('aria-current', 'page');
  else byId('settings-link').removeAttribute('aria-current');
}

function route(moved) {
  const hash = decodeURIComponent(location.hash.slice(1));
  const previous = task.id;
  if (hash === '/settings') {
    task.leave();
    list.setOpen(null);
    show('settings', 'settings-screen');
    document.title = 'Settings · Stealthbox console';
    settings.open();
    if (moved) byId('settings-title').focus();
  } else if (TASK_ID.test(hash)) {
    show('task', 'task-screen');
    list.setOpen(hash);
    task.open(hash);
    if (moved) byId('task-title').focus();
  } else if (hash === '') {
    task.leave();
    list.setOpen(null);
    show('list', 'empty-screen');
    document.title = 'Stealthbox console';
    // Back on the list, the keyboard is where it left: on the task it came from.
    if (moved && previous) document.querySelector(`.row[href="#${CSS.escape(previous)}"]`)?.focus();
  } else {
    showMissing(hash);
  }
  showNeedsCount();
}

function showMissing(id) {
  task.leave();
  list.setOpen(null);
  show('task', 'missing-screen');
  document.title = 'No such task · Stealthbox console';
  byId('missing-text').textContent = `Stealthbox has no task ${id}.`;
}

// On a phone the list is a screen away: the way back says how many other tasks need you.
function showNeedsCount() {
  const count = list.needsYou(task.id);
  const badge = byId('needs-count');
  badge.hidden = count === 0;
  badge.textContent = `${count} need${count === 1 ? 's' : ''} you`;
}

addEventListener('hashchange', () => route(true));
route(false);
list.start();
