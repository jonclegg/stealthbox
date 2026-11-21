() => {
  // The list items in view, taken before a custom dropdown is clicked, so the items its
  // click showed can be told apart when they are plain <li>s with no role=option
  // (a shop's phone country codes, 16.11.2026).
  return new Set([...document.querySelectorAll('li,[role=menuitem],[role=menuitemradio]')]
    .filter((el) => el.getBoundingClientRect().height > 0));
}
