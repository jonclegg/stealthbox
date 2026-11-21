([x, y]) => {
  // The element a click at a point lands on: the nearest interactive element around what is
  // under the point, by tag and box. Clicks at different spots inside one big field are one target.
  const hit = document.elementFromPoint(x, y);
  if (!hit) return null;
  const el = hit.closest('a,button,input,textarea,select,label,[contenteditable="true"],[role]') || hit;
  const box = el.getBoundingClientRect();
  return `${el.tagName.toLowerCase()}${el.id ? '#' + el.id : ''} ` +
    `${Math.round(box.left)},${Math.round(box.top)} ${Math.round(box.width)}x${Math.round(box.height)}`;
}
