// One task on screen: its header, banner, live browser and conversation, kept current by
// a long poll on GET /v1/tasks/{id} (plus its steps), and the actions the owner takes on it.

import { act, confirmFirst } from './action.js';
import { ApiFailure, request } from './api.js';
import { Banner } from './banner.js';
import { Composer } from './composer.js';
import { Conversation, shotAddress } from './conversation.js';
import { announce, byId, money, newId } from './dom.js';
import { LiveView } from './live.js';
import { LongPoll } from './poll.js';
import { FAILED, NEEDS_YOU, PAUSED, WAITING_FOR_AGENT, WORKING, pill, reasonFor, stateOf } from './states.js';

const WAIT_SECONDS = 25;
const DONE_TEXT = 'I’m done, carry on';
const NOW = new Map([
  [PAUSED, 'Paused. You have the browser.'],
  [NEEDS_YOU, 'Waiting for you.'],
  [WAITING_FOR_AGENT, 'Waiting for the agent that asked.'],
]);

export class TaskView {
  constructor(list, onMissing) {
    this.list = list;
    this.onMissing = onMissing;
    this.screen = byId('task-screen');
    this.conversation = new Conversation(byId('thread'));
    this.live = new LiveView();
    this.banner = new Banner();
    this.composer = new Composer((text, button, slot) => this.send(text, button, slot));
    this.id = null;
    this.poll = null;
    this.wire();
  }

  open(id) {
    if (id === this.id) return;
    this.leave();
    this.id = id;
    this.task = null;
    this.seq = 0;
    this.stepCount = 0;
    this.lastStep = null;
    this.cost = 0;
    this.closed = false;
    this.progress = { messages: [], started: new Set(), ended: new Set() };
    this.outgoing = null;
    this.conversation.reset(id);
    this.composer.reset();
    this.banner.shown = null;
    this.banner.box.hidden = true;
    for (const slot of ['actions-error', 'banner-error', 'view-error', 'view-note', 'task-note']) byId(slot).replaceChildren();
    byId('task-title').textContent = 'Loading…';
    byId('task-state').hidden = true;
    byId('task-message').textContent = '';
    byId('task-now').textContent = '';
    byId('task-cost').textContent = '';
    byId('task-actions').hidden = true;
    this.shut();
    this.showPanel('browser');
    this.live.open(id);
    this.poll = new LongPoll('task', (signal, fresh) => this.turn(signal, fresh), () => this.onMissing(id));
    this.poll.start();
  }

  leave() {
    this.poll?.stop();
    this.poll = null;
    this.live.close();
    this.id = null;
  }

  async turn(signal, fresh) {
    const path = `/v1/tasks/${encodeURIComponent(this.id)}`;
    const task = await request('GET', `${path}?after=${this.seq}&wait=${fresh ? 0 : WAIT_SECONDS}`, { signal });
    // Steps are written as the run goes, without a log entry, so they are asked for each turn while it works.
    const wanted = fresh || task.entries.length > 0 || task.state === 'working';
    const { steps } = wanted ? await request('GET', `${path}/steps?after=${this.stepCount}`, { signal }) : { steps: [] };
    if (signal.aborted) return;
    const entries = task.entries.filter((entry) => entry.seq > this.seq);
    for (const entry of entries) this.track(entry);
    if (entries.length > 0) this.seq = entries[entries.length - 1].seq;
    this.conversation.add(entries);
    this.stepCount += steps.length;
    if (steps.length > 0) this.lastStep = steps[steps.length - 1];
    this.conversation.addSteps(steps);
    delete task.entries;
    this.show(task);
    if (entries.length > 0) this.live.nudge();
  }

  track(entry) {
    const progress = this.progress;
    if (entry.kind === 'message') progress.messages.push(entry.seq);
    else if (entry.kind === 'started') progress.started.add(entry.message);
    else if (entry.kind === 'question' || entry.kind === 'result') {
      progress.ended.add(entry.message);
      this.cost += entry.cost_usd || 0;
    } else if (entry.kind === 'closed') this.closed = true;
  }

  // The task as an answer gave it. An older answer arriving late never undoes a newer one.
  show(task) {
    if (this.task !== null && task.seq < this.task.seq) return;
    this.task = task;
    const state = stateOf(task);
    const { messages, started, ended } = this.progress;
    const open = messages.filter((seq) => !ended.has(seq));
    const running = open.find((seq) => started.has(seq)) ?? null;
    const queued = open.filter((seq) => !started.has(seq));

    byId('task-title').textContent = task.site || 'No site yet';
    document.title = `${task.site || 'No site yet'} · ${state.label} · Stealthbox console`;
    byId('task-state').hidden = false;
    pill(byId('task-state'), state);
    byId('task-message').textContent = task.message;
    byId('task-now').textContent = this.closed ? 'This task is closed.' : this.now(task, state, running);
    byId('task-cost').textContent = ended.size > 0 ? `Cost ${money(this.cost)}` : '';
    byId('task-actions').hidden = false;
    byId('take-over').hidden = this.closed || state !== WORKING;
    byId('hand-back').hidden = this.closed || state !== PAUSED;
    byId('stop').hidden = this.closed || !['working', 'waiting'].includes(task.state);
    byId('close').hidden = this.closed || task.state !== 'stopped';
    if (byId('close').hidden) this.shut();
    this.banner.show(task, state, this.closed);
    this.composer.show(state);
    byId('composer').hidden = this.closed;
    this.conversation.markOpen(task.state === 'waiting' && task.waiting.for === 'user' ? task.waiting.seq : null);
    this.conversation.progress(queued, running, task.paused);
    // A closed task has given up its browser: opening the view would start a new one.
    if (this.closed) this.live.close();
    this.live.setPoster(this.lastStep?.shot ? shotAddress(this.id, this.lastStep.shot) : null);
    // The agent drives while it works; otherwise the browser is the owner's.
    this.live.setInteractive(!this.closed && state !== WORKING);
    if (this.shownState !== undefined && this.shownState !== state) announce(`${byId('task-title').textContent}: ${state.label}`);
    this.shownState = state;
  }

  now(task, state, running) {
    if (state === WORKING) {
      if (running === null) return 'Waiting to start.';
      const step = this.lastStep?.message === running ? this.lastStep : null;
      return step ? `Step ${step.number}: ${step.did}` : 'Starting.';
    }
    if (state === FAILED && task.result.why) return `Failed: ${reasonFor(task.result.why)}`;
    return NOW.get(state) || `${state.label}.`;
  }

  // Send a message. Its id is kept until it is accepted, so pressing again after a failure
  // sends the same message, which the API takes once.
  async send(text, button, slot) {
    if (button.getAttribute('aria-busy') === 'true') return false;
    const waiting = this.task?.state === 'waiting' ? this.task.waiting.seq : undefined;
    const key = `${text}\n${waiting}`;
    if (this.outgoing === null || this.outgoing.key !== key) this.outgoing = { key, id: newId('message') };
    const { id } = this.outgoing;
    const taskId = this.id;
    byId('task-note').textContent = '';
    this.conversation.addPending(id, text);
    const answer = await act(button, slot, 'Sending…', async () => {
      try {
        return await request('POST', `/v1/tasks/${encodeURIComponent(taskId)}/messages`,
                             { body: { id, text, answers: waiting } });
      } catch (error) {
        const answered = error instanceof ApiFailure && error.status === 409 && waiting !== undefined
          ? await this.answeredBy(taskId, waiting) : null;
        if (answered === null) throw error;
        return { answered };
      }
    });
    if (taskId !== this.id) return false;
    if (answer === undefined || answer.answered) this.conversation.dropPending(id);
    if (answer === undefined) return false;
    this.outgoing = null;
    if (answer.answered) {
      byId('task-note').textContent = answer.answered;
      announce(answer.answered);
      return true;
    }
    this.accepted(answer);
    return true;
  }

  // Two devices answered at once and the other one won: say who, from the log.
  async answeredBy(taskId, questionSeq) {
    const { entries } = await request('GET', `/v1/tasks/${encodeURIComponent(taskId)}?after=0`);
    const answer = entries.find((entry) => entry.kind === 'message' && entry.answers === questionSeq);
    if (answer === undefined) return null;
    const who = answer.from === 'caller' ? 'by the agent that asked' : 'from the console on another device';
    return `This was already answered ${who}: “${answer.text}”.`;
  }

  accepted(task) {
    this.show(task);
    this.list.update(task);
  }

  async action(button, working, path) {
    const taskId = this.id;
    const task = await act(button, byId('actions-error'), working,
                           () => request('POST', `/v1/tasks/${encodeURIComponent(taskId)}/${path}`));
    if (task !== undefined && taskId === this.id) this.accepted(task);
    return task;
  }

  wire() {
    byId('take-over').addEventListener('click', async () => {
      if (await this.action(byId('take-over'), 'Taking over…', 'pause')) this.showPanel('browser');
    });
    byId('hand-back').addEventListener('click', () => this.action(byId('hand-back'), 'Handing back…', 'resume'));
    byId('stop').addEventListener('click', () => this.action(byId('stop'), 'Stopping…', 'stop'));
    this.shut = confirmFirst(byId('close'), byId('close-confirm'), byId('close-yes'), byId('close-no'), async () => {
      const task = await this.action(byId('close-yes'), 'Closing…', 'close');
      if (task !== undefined) location.hash = '';
      return task;
    });
    byId('done').addEventListener('click', () => this.send(DONE_TEXT, byId('done'), byId('banner-error')));
    byId('answer-here').addEventListener('click', () => {
      this.showPanel('conversation');
      this.composer.focus();
    });
    const tabs = [byId('tab-browser'), byId('tab-conversation')];
    tabs.forEach((tab, index) => {
      tab.addEventListener('click', () => this.showPanel(index === 0 ? 'browser' : 'conversation'));
      tab.addEventListener('keydown', (event) => {
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
        const other = tabs[1 - index];
        other.click();
        other.focus();
      });
    });
  }

  showPanel(panel) {
    this.screen.dataset.panel = panel;
    byId('tab-browser').setAttribute('aria-selected', String(panel === 'browser'));
    byId('tab-conversation').setAttribute('aria-selected', String(panel === 'conversation'));
    byId('tab-browser').tabIndex = panel === 'browser' ? 0 : -1;
    byId('tab-conversation').tabIndex = panel === 'conversation' ? 0 : -1;
  }
}
