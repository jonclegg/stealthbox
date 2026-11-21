(el) => {
  // Selects what the field holds, so typing replaces it.
  if (['INPUT', 'TEXTAREA'].includes(el.tagName) && el.value) el.select();
  else if (el.isContentEditable && el.textContent) {
    const range = document.createRange();
    range.selectNodeContents(el);
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }
}
