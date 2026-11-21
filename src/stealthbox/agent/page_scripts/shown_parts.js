(dropdown) => {
  // What a custom dropdown shows as chosen, as its separate texts: an input's value, else
  // its text nodes outside any list of options it holds (an open list inside it would
  // otherwise show every option as chosen).
  const field = dropdown.matches('input') ? dropdown : dropdown.querySelector('input');
  // Never a password's value, masked or only labelled one: it would reach the step's log
  // line (describe_field.js withholds the same). A card's expiry month or year is no secret,
  // and the select is checked against what it shows.
  if (field) {
    const named = [field.id, field.name, field.autocomplete, field.getAttribute('aria-label'), field.placeholder].join(' ');
    if (field.type === 'password' || /password|passwd|pwd|\bpass\b/i.test(named)) return ['(a password, not shown)'];
  }
  if (field && field.value) return [field.value.trim()];
  const parts = [];
  const walker = document.createTreeWalker(dropdown, NodeFilter.SHOW_TEXT);
  for (let node; (node = walker.nextNode());) {
    const list = node.parentElement.closest('[role=listbox],[role=option],[role=menu],[role=menuitem],ul,ol,li');
    if ((!list || !dropdown.contains(list)) && node.textContent.trim()) parts.push(node.textContent.trim());
  }
  return parts;
}
