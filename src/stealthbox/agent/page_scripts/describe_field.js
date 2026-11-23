(el) => {
  const tag = el.tagName;
  const frame = tag === 'IFRAME' || tag === 'FRAME';
  const input = tag === 'INPUT';
  const labels = el.labels ? Array.from(el.labels, (label) => label.innerText) : [];
  const named = [el.id, el.name, el.autocomplete, el.getAttribute('aria-label'), el.placeholder, ...labels].join(' ');
  const card = /(^|\s)cc-/.test(el.getAttribute('autocomplete') || '');
  const password = input && el.type === 'password';
  const textInput = input && ['text', 'search', 'email', 'url', 'tel', 'number'].includes(el.type);
  const passwordWords = /password|passwd|pwd|\bpass\b/i.test(named);
  // Buttons and checkboxes are inputs with a value too; these are the fields text is typed into.
  const textField = tag === 'TEXTAREA' || textInput || el.isContentEditable;
  // What the field holds, for the log line after a click: never a card's, nor a password's,
  // whether the page masks it or only labels it one.
  const withheld = card ? 'a card detail' : (password || passwordWords) && textField ? 'a password' : null;
  let holds = null;
  if (withheld === null && (tag === 'TEXTAREA' || textInput)) holds = el.value;
  else if (withheld === null && el.isContentEditable) holds = el.innerText.trim();
  return {
    frame,
    // What typing can go into. A field inside a frame is focused through the frame element.
    typable: frame || el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(tag),
    textField,
    password,
    // A text field the page labels as a password (Temu's sign-up password is type=text).
    labelledPassword: !password && textField && passwordWords,
    withheld,
    holds,
  };
}
