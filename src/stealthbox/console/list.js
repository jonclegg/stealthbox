// The task list (Needs you, Working, Earlier) and the box that starts a task. It reads
// GET /v1/changes, a counter that moves whenever any task changes, and fetches the list
// again only when the counter moved.

import { act } from './action.js';
import { request } from './api.js';
import { byId, element, newId, timeElement } from './dom.js';
import { LongPoll } from './poll.js';
import { GROUPS, NEEDS_YOU, pill, stateOf } from './states.js';

const WAIT_SECONDS = 25;

export class TaskList {
  constructor(onTasks) {
    this.onTasks = onTasks;
    this.tasks = null;
    this.openId = null;
    this.rows = new Map();
    this.counter = 0;
    this.groups = GROUPS.map((group) => {
      const list = element('ul');
      const section = element('section', { className: 'group', hidden: true }, element('h2', { text: group.title }), list);
      byId('task-list').append(section);
      return { ...group, section, list };
    });
    this.poll = new LongPoll('changes', (signal, fresh) => this.turn(signal, fresh));
    this.wireStart();
  }

  start() {
    this.poll.start();
  }

  async turn(signal, fresh) {
    const { changes } = await request('GET', `/v1/changes?after=${this.counter}&wait=${fresh ? 0 : WAIT_SECONDS}`,
                                      { signal });
    // A restart starts the counter again from nothing, so any difference means "look again".
    if (fresh || changes !== this.counter) {
      const { tasks } = await request('GET', '/v1/tasks', { signal });
      this.counter = changes;
      this.show(tasks);
    }
  }

  // Tell the list what an action just returned, before the next poll would.
  update(task) {
    if (this.tasks === null) return;
    const others = this.tasks.filter((listed) => listed.id !== task.id);
    this.show([task, ...others].sort((one, other) => other.updated - one.updated));
  }

  show(tasks) {
    this.tasks = tasks;
    const seen = new Set();
    for (const group of this.groups) {
      const members = tasks.filter((task) => group.states.includes(stateOf(task)));
      group.section.hidden = members.length === 0;
      let previous = null;
      for (const task of members) {
        const row = this.row(task);
        seen.add(task.id);
        // Moved only when out of place, so a row under the pointer or the keyboard stays put.
        const expected = previous === null ? group.list.firstChild : previous.nextSibling;
        if (row !== expected) group.list.insertBefore(row, expected);
        previous = row;
      }
    }
    for (const [id, row] of this.rows) {
      if (!seen.has(id)) {
        row.remove();
        this.rows.delete(id);
      }
    }
    byId('list-empty').hidden = tasks.length > 0;
    byId('list-empty').textContent = 'No tasks yet.';
    this.onTasks(tasks);
  }

  row(task) {
    let item = this.rows.get(task.id);
    if (item === undefined) {
      item = element('li', {}, element('a', { className: 'row', href: `#${task.id}` }));
      this.rows.set(task.id, item);
    }
    const link = item.firstChild;
    const state = stateOf(task);
    link.replaceChildren(
      element('span', { className: task.site ? 'row-site' : 'row-site none', text: task.site || 'No site yet' }),
      element('span', { className: 'row-time' }, timeElement(task.updated)),
      element('span', { className: 'row-message', text: task.message }),
      pill(element('span'), state));
    link.dataset.state = state.key;
    if (task.id === this.openId) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
    return item;
  }

  setOpen(id) {
    this.openId = id;
    for (const [taskId, item] of this.rows) {
      if (taskId === id) item.firstChild.setAttribute('aria-current', 'page');
      else item.firstChild.removeAttribute('aria-current');
    }
  }

  needsYou(exceptId) {
    return (this.tasks || []).filter((task) => task.id !== exceptId && stateOf(task) === NEEDS_YOU).length;
  }

  wireStart() {
    const form = byId('start-form'), text = byId('start-text'), button = byId('start-button');
    const error = byId('start-error');
    // The same words again reuse the id, so a retry after a dropped answer cannot start a second task.
    let pending = null;
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const message = text.value.trim();
      if (!message) {
        error.textContent = 'Write what Stealthbox should do first.';
        text.focus();
        return;
      }
      if (pending === null || pending.message !== message) pending = { id: newId('task'), message };
      const task = await act(button, error, 'Starting…',
                             () => request('PUT', `/v1/tasks/${pending.id}`, { body: { message } }));
      if (task !== undefined) {
        pending = null;
        text.value = '';
        this.update(task);
        location.hash = task.id;
      }
    });
    text.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        form.requestSubmit();
      }
    });
    text.addEventListener('input', () => { error.textContent = ''; });
  }
}
