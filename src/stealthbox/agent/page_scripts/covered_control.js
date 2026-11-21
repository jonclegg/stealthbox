([x, y]) => {
  // A control under the point that something else covers, or null when the point is on a
  // control or nothing clickable is under it.
  const controls = 'button,a[href],input,select,textarea,[role=button],[role=link],[role=checkbox]';
  const stack = document.elementsFromPoint(x, y);
  const top = stack[0];
  if (!top || top.closest(controls)) return null;
  // A click on a web component's own content (a shop's date picker, be-datepicker): from the
  // document only its host shows, and what lies under the component was called covered by it,
  // so the model was told to scroll away from the calendar it was using.
  if (top.shadowRoot && top.shadowRoot.elementFromPoint(x, y)) return null;
  const label = top.closest('label');
  for (const el of stack.slice(1)) {
    const control = el.closest(controls);
    // A styled box in a label passes its click to the label's own input: not covered.
    if (control && label && (label.control === control || label.contains(control))) return null;
    if (control && !top.contains(control) && !control.contains(top)) {
      // Never a field's value: it can be a password.
      const name = (control.tagName === 'INPUT' || control.tagName === 'TEXTAREA'
        ? control.getAttribute('aria-label') || control.placeholder || control.type
        : control.innerText || control.getAttribute('aria-label') || '').trim().slice(0, 40);
      const describe = (e) => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '');
      return {cover: describe(top), control: describe(control) + (name ? ` "${name}"` : '')};
    }
  }
  return null;
}
