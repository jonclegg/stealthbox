([x, y]) => {
  // The interactive control a click at a point lands on, by tag and box: clicks at different
  // spots inside one field or button are one target. Non-controls (images, canvases, divs)
  // return null so distinct clicks inside a multi-click captcha or canvas are compared by x,y.
  const hit = document.elementFromPoint(x, y);
  if (!hit) return null;
  const el = hit.closest(
    'a,button,input,textarea,select,label,[contenteditable="true"],' +
    '[role="button"],[role="link"],[role="textbox"],[role="searchbox"],' +
    '[role="combobox"],[role="checkbox"],[role="radio"],[role="switch"],' +
    '[role="tab"],[role="menuitem"],[role="option"]'
  );
  if (!el) return null;
  const box = el.getBoundingClientRect();
  return `${el.tagName.toLowerCase()}${el.id ? '#' + el.id : ''} ` +
    `${Math.round(box.left)},${Math.round(box.top)} ${Math.round(box.width)}x${Math.round(box.height)}`;
}
