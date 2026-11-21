// A button that does something: it says it is working while the request is out, ignores
// presses meanwhile, and puts any failure in the error line beside it.

import { showError } from './api.js';
import { announce } from './dom.js';

export async function act(button, errorSlot, workingLabel, work) {
  if (button.getAttribute('aria-busy') === 'true') return undefined;
  const label = button.textContent;
  errorSlot.replaceChildren();
  button.setAttribute('aria-busy', 'true');
  button.disabled = true;
  button.textContent = workingLabel;
  try {
    return await work();
  } catch (error) {
    showError(errorSlot, error);
    announce(errorSlot.textContent);
    return undefined;
  } finally {
    button.removeAttribute('aria-busy');
    button.disabled = false;
    button.textContent = label;
  }
}

// An in-page confirm (never the browser's own dialog, which blocks a phone): the button
// opens a question with a yes and a cancel beside it.
export function confirmFirst(trigger, box, yes, no, onYes) {
  trigger.setAttribute('aria-expanded', 'false');
  const shut = () => {
    box.hidden = true;
    trigger.setAttribute('aria-expanded', 'false');
  };
  trigger.addEventListener('click', () => {
    box.hidden = false;
    trigger.setAttribute('aria-expanded', 'true');
    no.focus();
  });
  no.addEventListener('click', () => {
    shut();
    trigger.focus();
  });
  yes.addEventListener('click', async () => {
    if (await onYes() !== undefined) shut();
  });
  return shut;
}
