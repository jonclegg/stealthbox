(dropdown, before) => {
  // The open list of a custom dropdown: its options with their boxes, and the box of the
  // list they scroll in. Options of a closed list have no box.
  const box = (el) => { const r = el.getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2, top: r.top, bottom: r.bottom, height: r.height}; };
  const shown = (el) => el.getBoundingClientRect().height > 0;
  let options = [];
  for (const owner of [dropdown, ...dropdown.querySelectorAll('[aria-controls],[aria-owns]')]) {
    for (const id of `${owner.getAttribute('aria-controls') || ''} ${owner.getAttribute('aria-owns') || ''}`.split(/\s+/).filter(Boolean)) {
      const list = document.getElementById(id);
      if (list) options.push(...list.querySelectorAll('[role=option]'));
    }
  }
  options = options.filter(shown);
  if (!options.length) options = [...document.querySelectorAll('[role=option]')].filter(shown);
  // Plain list items the click showed: in view now and not before it.
  if (!options.length) {
    // The innermost items (not a group holding items), grouped by the list they are in;
    // the list nearest the dropdown is its own (a cookie banner's list is not).
    const fresh = [...document.querySelectorAll('li,[role=menuitem],[role=menuitemradio]')]
      .filter((el) => shown(el) && !before.has(el) && el.innerText.trim());
    const leaves = fresh.filter((el) => !fresh.some((other) => other !== el && el.contains(other)));
    const groups = new Map();
    for (const el of leaves) {
      const list = el.closest('[role=listbox],[role=menu],ul,ol') || el.parentElement;
      groups.set(list, [...(groups.get(list) || []), el]);
    }
    const near = dropdown.getBoundingClientRect();
    const away = (list) => { const r = list.getBoundingClientRect();
      return Math.hypot(Math.max(r.left - near.right, 0, near.left - r.right), Math.max(r.top - near.bottom, 0, near.top - r.bottom)); };
    const lists = [...groups.keys()].sort((a, b) => away(a) - away(b));
    options = lists.length ? groups.get(lists[0]) : [];
  }
  if (!options.length) return null;
  const list = options[0].closest('[role=listbox],[role=menu],ul,ol') || options[0].parentElement;
  return {options: options.map((option) => ({label: option.innerText.trim(), ...box(option)})),
          list: box(list), viewport: innerHeight};
}
