// How strong a new console password is, as the owner types it. The same rules and limits
// as strength() in api/auth.py and its Config defaults; a console test holds them together.

const MIN_LENGTH = 8;
export const MIN_STRENGTH = 2;
const GUESSABLE = ['password', 'stealthbox', 'qwerty', '123456', 'abcdef', 'letmein', 'iloveyou'];
const COLORS = ['var(--bad-ink)', 'var(--bad-ink)', 'var(--fair-ink)', 'var(--ok-ink)', 'var(--ok-ink)'];

// 0 to 4, and the words the meter shows.
export function strength(password) {
  const chars = [...password], lowered = password.toLowerCase();
  if (chars.length < MIN_LENGTH) return [0, `Too short: at least ${MIN_LENGTH} characters`];
  if (new Set([...lowered]).size < 5 || GUESSABLE.some((word) => lowered.includes(word))) return [0, 'Too easy to guess'];
  const pool = [[/[a-z]/, 26], [/[A-Z]/, 26], [/[0-9]/, 10], [/[^A-Za-z0-9]/u, 33]]
    .reduce((sum, [pattern, size]) => sum + (pattern.test(password) ? size : 0), 0);
  const bits = chars.length * Math.log2(pool);
  if (bits < 50) return [1, 'Weak: make it longer, or mix in capitals, numbers and symbols'];
  if (bits < 65) return [2, 'Fair'];
  if (bits < 85) return [3, 'Strong'];
  return [4, 'Very strong'];
}

// The meter, the match tick and the Show button for a new password and its confirmation.
// `onChange(valid)` hears whether the pair may be saved.
export function wireNewPassword({ password, again, segments, verdict, advice, tick, error, show }, onChange) {
  // "Doesn't match" waits until the second box has been left once.
  let left = false;
  const update = () => {
    const [score, text] = strength(password.value);
    const [words, tip = ''] = password.value ? text.split(': ') : ['', ''];
    const filled = password.value ? Math.max(score, 1) : 0;
    [...segments.children].forEach((segment, index) => { segment.style.background = index < filled ? COLORS[score] : ''; });
    verdict.textContent = words;
    verdict.style.color = COLORS[score];
    advice.textContent = tip && tip[0].toUpperCase() + tip.slice(1);
    const same = password.value === again.value;
    tick.classList.toggle('on', !!again.value && same);
    const wrong = left && !!again.value && !same;
    error.textContent = wrong ? 'Doesn’t match the password above' : '';
    again.setAttribute('aria-invalid', String(wrong));
    onChange(score >= MIN_STRENGTH && same);
  };
  show.addEventListener('click', () => {
    const hidden = password.type === 'password';
    password.type = again.type = hidden ? 'text' : 'password';
    show.textContent = hidden ? 'Hide' : 'Show';
    show.setAttribute('aria-pressed', String(hidden));
  });
  password.addEventListener('input', update);
  again.addEventListener('input', update);
  again.addEventListener('blur', () => { left = true; update(); });
  update();
  return () => { left = false; update(); };
}
