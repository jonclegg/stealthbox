// The message box under the conversation. What it says depends on the task's state; what
// it sends goes through the task (task.js), which owns the message ids and the answers.

import { byId } from './dom.js';
import { NEEDS_YOU, WAITING_FOR_AGENT, WORKING, PAUSED } from './states.js';

const WORDS = new Map([
  [NEEDS_YOU, ['e.g. I signed in with Google, carry on', 'A message answers what it asked, like Done, carry on.']],
  [WAITING_FOR_AGENT, ['Your answer', 'Your message answers it, instead of the agent that asked.']],
  [WORKING, ['Message Stealthbox about this task…', 'Queues behind what it is doing now.']],
  [PAUSED, ['Message Stealthbox about this task…', 'Queues behind what it is doing now.']],
]);
const STOPPED_WORDS = ['e.g. Now sort by price', 'Same browser, same conversation.'];

export class Composer {
  constructor(send) {
    this.form = byId('composer');
    this.text = byId('composer-text');
    this.button = byId('send');
    this.error = byId('composer-error');
    this.hint = byId('composer-hint');
    this.form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const text = this.text.value.trim();
      if (!text) {
        this.error.textContent = 'Write a message first.';
        this.text.focus();
        return;
      }
      if (await send(text, this.button, this.error)) {
        this.text.value = '';
        this.fit();
      }
    });
    // Enter sends where there is a real keyboard; on a touch screen it starts a new line
    // and the Send button sends.
    const touch = matchMedia('(pointer: coarse)');
    this.text.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && !touch.matches) {
        event.preventDefault();
        this.form.requestSubmit();
      }
    });
    this.text.addEventListener('input', () => {
      this.error.textContent = '';
      this.fit();
    });
  }

  fit() {
    this.text.style.height = 'auto';
    this.text.style.height = `${this.text.scrollHeight + 2}px`;
  }

  show(state) {
    const [placeholder, hint] = WORDS.get(state) || STOPPED_WORDS;
    this.text.placeholder = placeholder;
    this.hint.textContent = hint;
  }

  reset() {
    this.text.value = '';
    this.error.textContent = '';
    this.fit();
  }

  focus() {
    this.text.focus();
  }
}
