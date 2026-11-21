([selector, text]) => {
  // The box of the first element matching `selector` (and holding `text`, when given) that
  // is on screen and shown.
  for (const el of document.querySelectorAll(selector)) {
    if (text && !(el.innerText || '').includes(text)) continue;
    const box = el.getBoundingClientRect();
    if (box.width < 4 || box.height < 4) continue;
    if (box.bottom < 0 || box.right < 0 || box.top > innerHeight || box.left > innerWidth) continue;
    const style = getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none' || style.opacity === '0') continue;
    return {x: box.x, y: box.y, width: box.width, height: box.height};
  }
  return null;
}
