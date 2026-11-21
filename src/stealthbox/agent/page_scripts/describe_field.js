(el) => {
  const tag = el.tagName;
  const frame = tag === 'IFRAME' || tag === 'FRAME';
  const input = tag === 'INPUT';
  const named = [el.id, el.name, el.autocomplete, el.getAttribute('aria-label'), el.placeholder].join(' ');
  const card = /(^|\s)cc-/.test(el.getAttribute('autocomplete') || '');
  // What the field holds, for the log line after a click: never a password's or a card's,
  // and buttons and checkboxes are inputs with a value too.
  let holds = null;
  if (card) holds = '(a card detail, not shown)';
  else if (tag === 'TEXTAREA') holds = el.value;
  else if (input && ['text', 'search', 'email', 'url', 'tel', 'number'].includes(el.type)) holds = el.value;
  else if (el.isContentEditable) holds = el.innerText.trim();
  return {
    frame,
    // What typing can go into. A field inside a frame is focused through the frame element.
    typable: frame || el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(tag),
    textField: holds !== null,
    password: input && el.type === 'password',
    // A text field the page labels as a password (Temu's sign-up password is type=text).
    labelledPassword: input && el.type === 'text' && /password|passwd|pwd|\bpass\b/i.test(named),
    holds,
  };
}
