([x, y]) => {
  // The dropdown at a point: a native list (<select>, also through its <label>), or a custom
  // one built from divs (role=combobox, as on TikTok's and Facebook's sign-up birthday
  // fields), whose options exist only as page elements.
  const NEAR = 40;
  const hit = document.elementFromPoint(x, y);
  if (!hit) return null;
  const label = hit.closest('label');
  const native = hit.closest('select') || (label && label.querySelector('select'));
  if (native) return native;
  const custom = '[role=combobox],[aria-haspopup=listbox]';
  // A button that opens a menu (aria-haspopup=true|menu) counts only when aimed at: in the
  // nearest-dropdown search below it would find header account and More menus.
  const menus = custom + ',[aria-haspopup=menu],[aria-haspopup=true]';
  const found = hit.closest(menus) || (label && label.querySelector(custom));
  if (found) return found;
  // Not on one: the nearest within NEAR px. The model's y for a dropdown has been 28 px
  // below it (TikTok's Day, 16.11.2026), and the select then found nothing.
  let best = null, distance = NEAR + 1;
  for (const el of document.querySelectorAll('select,' + custom)) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    // Only one a click at its centre reaches: in view, and not under a modal or hidden.
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    if (cx < 0 || cy < 0 || cx >= innerWidth || cy >= innerHeight) continue;
    const top = document.elementFromPoint(cx, cy);
    if (!top || !el.contains(top) && !(top.closest('label') && top.closest('label').contains(el))) continue;
    const away = Math.hypot(Math.max(r.left - x, 0, x - r.right), Math.max(r.top - y, 0, y - r.bottom));
    if (away < distance) { best = el; distance = away; }
  }
  return best;
}
