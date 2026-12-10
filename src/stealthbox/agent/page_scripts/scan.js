([widgets, patterns, selector, limit]) => {
  const inView = (box) => !(box.bottom <= 0 || box.top >= innerHeight || box.right <= 0 || box.left >= innerWidth);
  const shown = (el) => {
    const style = getComputedStyle(el);
    return style.visibility !== 'hidden' && style.display !== 'none' && style.opacity !== '0';
  };
  // The document and every open shadow root in it: a sign-up modal can live in one
  // (a shop's), and from the document its fields are only the modal's host element.
  const roots = [document];
  for (let index = 0; index < roots.length; index++) {
    for (const el of roots[index].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
  }
  const all = (query) => roots.flatMap((root) => [...root.querySelectorAll(query)]);
  // A challenge is put where the visitor sees it; one far down the page is not.
  const widget = (el) => {
    const box = el.getBoundingClientRect();
    return box.width >= 60 && box.height >= 30 && inView(box) && shown(el);
  };
  const found = [];
  for (const [name, widgetSelector] of Object.entries(widgets)) {
    if (all(widgetSelector).slice(0, 4).some(widget)) found.push(name);
  }
  // Matched here: the text of a long page is hundreds of kilobytes to send back.
  const text = (document.title || '') + '\n' + (document.body ? document.body.innerText : '');
  for (const [name, source] of patterns) {
    if (new RegExp(source, 'i').test(text)) found.push(name);
  }
  const hints = [];
  for (const el of all(selector)) {
    if (hints.length >= limit) break;
    const box = el.getBoundingClientRect();
    if (box.width < 4 || box.height < 4) continue;
    if (box.bottom < 0 || box.right < 0 || box.top > innerHeight || box.left > innerWidth) continue;
    if (!shown(el)) continue;
    hints.push({
      tag: el.tagName.toLowerCase(),
      text: (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 60),
      label: (el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.id || '').slice(0, 40),
      x: box.x + box.width / 2,
      y: box.y + box.height / 2,
      box: [box.left, box.top, box.right, box.bottom],
    });
  }
  const hasPassword = all('input').some((el) => {
    const box = el.getBoundingClientRect();
    if (box.width < 4 || box.height < 4 || !inView(box) || !shown(el)) return false;
    if ((el.type || '').toLowerCase() === 'password') return true;
    const descriptor = `${el.name || ''} ${el.id || ''} ${el.getAttribute('aria-label') || ''} ${el.getAttribute('placeholder') || ''}`;
    return /\bpass(?:word|code)\b/i.test(descriptor);
  });
  return {found, hints, has_password: hasPassword};
}
