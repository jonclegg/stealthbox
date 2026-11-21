// The conversation: who said what, in order, with each run's steps under Stealthbox's
// turn. The log and the steps only ever grow, so each entry and step is added once.

import { element, linkified, money } from './dom.js';
import { outcomeOf, reasonFor } from './states.js';

const WHO = { user: 'You', caller: 'The agent that asked', stealthbox: 'Stealthbox' };
const DONE_BY = { user: 'You', caller: 'The agent that asked' };

export class Conversation {
  constructor(thread) {
    this.thread = thread;
    this.reset(null);
  }

  reset(taskId) {
    this.taskId = taskId;
    this.thread.replaceChildren();
    this.runs = new Map();          // message seq -> its Stealthbox turn
    this.messages = new Map();      // message seq -> its bubble
    this.pending = new Map();       // message id -> a bubble not yet in the log
    this.questions = new Map();     // question seq -> its bubble
  }

  // Keeps the newest in view, unless the person scrolled up to read.
  following(change) {
    const near = this.thread.scrollHeight - this.thread.scrollTop - this.thread.clientHeight < 48;
    change();
    if (near) this.thread.scrollTop = this.thread.scrollHeight;
  }

  add(entries) {
    this.following(() => entries.forEach((entry) => this.entry(entry)));
  }

  entry(entry) {
    const by = DONE_BY[entry.from];
    switch (entry.kind) {
      case 'created':
        return;
      case 'message':
        return this.message(entry);
      case 'started':
        this.run(entry.message);
        return;
      case 'question':
      case 'result':
        if (entry.from === 'system') return this.systemResult(entry);
        return this.reply(entry);
      case 'stop':
        return this.notice(`${by} stopped it.`);
      case 'paused':
        return this.notice('You took over the browser.');
      case 'resumed':
        return this.notice('You handed the browser back to Stealthbox.');
      case 'note':
        return this.notice(entry.text);
      case 'closed':
        return this.notice(`${by} closed this task.`);
      default:
        throw new Error(`a log entry of an unknown kind: ${entry.kind}`);
    }
  }

  message(entry) {
    const bubble = said(entry.from, entry.text);
    bubble.dataset.seq = entry.seq;
    const pending = this.pending.get(entry.id);
    if (pending) {
      pending.replaceWith(bubble);
      this.pending.delete(entry.id);
    } else {
      this.thread.append(bubble);
    }
    this.messages.set(entry.seq, bubble);
  }

  run(messageSeq) {
    let turn = this.runs.get(messageSeq);
    if (turn === undefined) {
      const list = element('ol');
      const summary = element('summary');
      const steps = element('details', { className: 'steps', open: true, hidden: true }, summary, list);
      const working = element('p', { className: 'working-line', text: 'Working…' });
      const node = element('li', { className: 'said from-stealthbox' }, element('p', { className: 'who', text: 'Stealthbox' }),
                           steps, working);
      turn = { node, steps, summary, list, working, count: 0, cost: 0 };
      this.runs.set(messageSeq, turn);
      this.thread.append(node);
    }
    return turn;
  }

  reply(entry) {
    const turn = this.run(entry.message);
    turn.working.remove();
    turn.steps.open = false;
    turn.node.append(element('p', { className: 'text' }, linkified(entry.text)));
    if (entry.kind === 'question') {
      this.questions.set(entry.seq, turn.node);
    } else if (entry.files.length > 0) {
      turn.node.append(element('div', { className: 'files' }, ...entry.files.map((path) => element('a', {
        href: `/v1/tasks/${encodeURIComponent(this.taskId)}/files/${path.split('/').map(encodeURIComponent).join('/')}`,
        download: path.split('/').pop(), text: path.split('/').pop() }))));
    }
    turn.ending = { entry, meta: element('p', { className: 'meta' }) };
    turn.node.append(turn.ending.meta);
    this.tally(turn);
  }

  // The line under a reply: how the run ended, its steps (which may arrive after it) and its cost.
  tally(turn) {
    if (!turn.ending) return;
    const { entry, meta } = turn.ending;
    let ending;
    if (entry.kind === 'question') ending = entry.for === 'user' ? 'Asked you' : 'Asked the agent that asked';
    else ending = entry.why ? `${outcomeOf(entry.outcome).label}: ${reasonFor(entry.why)}` : outcomeOf(entry.outcome).label;
    const parts = [ending];
    if (turn.count > 0) parts.push(turn.count === 1 ? '1 step' : `${turn.count} steps`);
    parts.push(money(entry.cost_usd));
    meta.textContent = parts.join(' · ');
  }

  // A result the system wrote: stopped before it started, while it waited, or by a restart.
  systemResult(entry) {
    const turn = this.runs.get(entry.message);
    if (turn) turn.working.remove();
    const outcome = outcomeOf(entry.outcome).label;
    this.notice(`${outcome}. ${entry.text}`);
  }

  notice(text) {
    this.thread.append(element('li', { className: 'notice', text }));
  }

  // Which question is open for the person, so its bubble stands out until it is answered.
  markOpen(questionSeq) {
    for (const [seq, node] of this.questions) node.classList.toggle('asking', seq === questionSeq);
  }

  // The bubbles of messages no run has started yet say so; `paused` changes the working line.
  progress(queued, running, paused) {
    for (const [seq, node] of this.messages) {
      let meta = node.querySelector('.meta');
      const waiting = queued.includes(seq);
      if (waiting && !meta) node.append(meta = element('p', { className: 'meta' }));
      if (meta) meta.textContent = waiting ? 'Starts when the run before it is done.' : '';
      if (meta && !waiting) meta.remove();
    }
    const turn = running === null ? undefined : this.runs.get(running);
    if (turn) turn.working.textContent = paused ? 'Holding while you have the browser.' : 'Working…';
  }

  addSteps(steps) {
    this.following(() => steps.forEach((step) => this.step(step)));
  }

  step(step) {
    if (typeof step.message !== 'number') throw new Error(`step ${step.number} does not say which message it worked`);
    const turn = this.run(step.message);
    turn.count += 1;
    turn.steps.hidden = false;
    turn.summary.textContent = turn.count === 1 ? '1 step' : `${turn.count} steps`;
    this.tally(turn);
    const seconds = Object.values(step.seconds || {}).reduce((sum, value) => sum + value, 0);
    const item = element('li', { className: 'step' },
      element('p', { className: 'step-head', text: `Step ${step.number}${seconds ? ` · ${seconds.toFixed(1)} s` : ''}` }),
      element('p', { className: 'step-did', text: step.did }),
      step.observation ? element('p', { className: 'step-saw', text: `Saw: ${step.observation}` }) : null,
      step.reason ? element('p', { className: 'step-why', text: `Why: ${step.reason}` }) : null);
    if (step.shot) item.append(this.shotButton(step));
    turn.list.append(item);
  }

  shotButton(step) {
    const button = element('button', { className: 'button', type: 'button', 'aria-expanded': 'false',
                                       text: 'Show screenshot' });
    let image = null;
    button.addEventListener('click', () => {
      const showing = button.getAttribute('aria-expanded') === 'true';
      if (image === null) {
        image = element('img', { alt: `The page at step ${step.number}`, loading: 'lazy',
                                 src: shotAddress(this.taskId, step.shot) });
        image.addEventListener('error', () => {
          image.replaceWith(element('p', { className: 'error', text: 'The screenshot could not be loaded.' }));
        });
        button.after(image);
      }
      image.hidden = showing;
      button.setAttribute('aria-expanded', String(!showing));
      button.textContent = showing ? 'Show screenshot' : 'Hide screenshot';
    });
    return button;
  }

  addPending(id, text) {
    const bubble = said('user', text);
    bubble.classList.add('pending');
    bubble.append(element('p', { className: 'meta', text: 'Sending…' }));
    this.pending.set(id, bubble);
    this.following(() => this.thread.append(bubble));
  }

  dropPending(id) {
    this.pending.get(id)?.remove();
    this.pending.delete(id);
  }
}

export function shotAddress(taskId, shot) {
  return `/v1/tasks/${encodeURIComponent(taskId)}/shots/${encodeURIComponent(shot)}`;
}

function said(from, text) {
  return element('li', { className: `said from-${from}` },
                 element('p', { className: 'who', text: WHO[from] }),
                 element('p', { className: 'text' }, linkified(text)));
}
