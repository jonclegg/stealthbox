// The note above the browser when the task waits on someone or the owner has the browser.
// It is rebuilt only when what it says changes, so a link in it keeps its focus.

import { byId, linkified, links, opensOnlyThere } from './dom.js';
import { NEEDS_YOU, PAUSED, WAITING_FOR_AGENT } from './states.js';

export class Banner {
  constructor() {
    this.box = byId('banner');
    this.title = byId('banner-title');
    this.text = byId('banner-text');
    this.warning = byId('banner-warning');
    this.hint = byId('banner-hint');
    this.done = byId('done');
    this.answerHere = byId('answer-here');
    this.error = byId('banner-error');
    this.shown = null;
  }

  show(task, state, closed) {
    const key = closed ? 'closed' : `${state.key}:${task.waiting ? task.waiting.seq : ''}`;
    if (key === this.shown) return;
    this.shown = key;
    this.error.replaceChildren();
    const waiting = !closed && (state === NEEDS_YOU || state === WAITING_FOR_AGENT);
    this.box.hidden = !(waiting || (state === PAUSED && !closed));
    if (this.box.hidden) return;
    this.box.className = `banner tone-${state.tone}`;
    this.done.hidden = state !== NEEDS_YOU;
    this.answerHere.hidden = state !== WAITING_FOR_AGENT;
    byId('banner-actions').hidden = state === PAUSED;
    if (state === PAUSED) {
      this.title.textContent = 'You have the browser';
      this.text.textContent = 'Use it as you would. Stealthbox holds after its current step and picks up from '
        + 'what is on screen when you hand back.';
      this.warning.hidden = true;
      this.hint.textContent = '';
      return;
    }
    this.text.replaceChildren(linkified(task.waiting.text));
    // A link to 127.0.0.1 is dead anywhere but the computer running Stealthbox.
    const local = links(task.waiting.text).some(opensOnlyThere);
    this.warning.hidden = !local;
    this.warning.textContent = local ? 'That link opens only on the computer running Stealthbox. Run stealthbox '
      + 'share there for links that work on other devices.' : '';
    if (state === NEEDS_YOU) {
      this.title.textContent = 'Stealthbox needs you';
      this.hint.textContent = 'Do it in the browser here, or with the link, then press Done, carry on. '
        + 'Passwords go in the page, never in a message.';
    } else {
      this.title.textContent = 'Stealthbox asked the agent that started this task';
      this.hint.textContent = 'The agent that asked is being asked. You can answer here instead.';
    }
  }
}
