// The one place a task's state becomes words and a colour. Every pill, group, banner and
// conversation line takes its label from here.

export const NEEDS_YOU = { key: 'needs-you', label: 'Needs you', tone: 'needs' };
export const WORKING = { key: 'working', label: 'Working', tone: 'active', moving: true };
export const PAUSED = { key: 'paused', label: 'Paused', tone: 'active' };
export const WAITING_FOR_AGENT = { key: 'waiting-for-agent', label: 'Waiting for the agent that asked', tone: 'neutral' };
export const FINISHED = { key: 'finished', label: 'Finished', tone: 'ok' };
export const STOPPED = { key: 'stopped', label: 'Stopped', tone: 'neutral' };
export const FAILED = { key: 'failed', label: 'Failed', tone: 'bad' };

const OUTCOMES = { done: FINISHED, cancelled: STOPPED, failed: FAILED };

// result.why, in plain words.
export const REASONS = {
  reported: 'Stealthbox said it could not do it.',
  stuck: 'Too many steps in a row changed nothing on the page.',
  step_cap: 'It took the most steps one message gets.',
  cost_cap: 'It spent the most money one message may spend.',
  model: 'The model could not be reached, or the key is wrong or out of credit.',
  browser: 'The browser stopped answering.',
  interrupted: 'Stealthbox restarted while it was working.',
  error: 'Something went wrong inside Stealthbox.',
};

// A task as the API gives it: {state, paused, waiting, result}.
export function stateOf(task) {
  if (task.state === 'waiting') return task.waiting.for === 'user' ? NEEDS_YOU : WAITING_FOR_AGENT;
  if (task.state === 'working') return task.paused ? PAUSED : WORKING;
  if (task.state === 'stopped') return task.result === null ? STOPPED : outcomeOf(task.result.outcome);
  throw new Error(`a task in an unknown state: ${task.state}`);
}

export function outcomeOf(outcome) {
  const state = OUTCOMES[outcome];
  if (state === undefined) throw new Error(`a result with an unknown outcome: ${outcome}`);
  return state;
}

export function reasonFor(why) {
  const reason = REASONS[why];
  if (reason === undefined) throw new Error(`a failure with an unknown reason: ${why}`);
  return reason;
}

// The list's groups, in order, and which states each holds.
export const GROUPS = [
  { title: 'Needs you', states: [NEEDS_YOU] },
  { title: 'Working', states: [WORKING, PAUSED, WAITING_FOR_AGENT] },
  { title: 'Earlier', states: [FINISHED, STOPPED, FAILED] },
];

export function pill(node, state) {
  node.className = `pill tone-${state.tone}${state.moving ? ' moving' : ''}`;
  node.textContent = state.label;
  node.dataset.state = state.key;
  return node;
}
