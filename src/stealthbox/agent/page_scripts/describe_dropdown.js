(dropdown) => {
  const box = dropdown.getBoundingClientRect();
  const described = {native: dropdown.tagName === 'SELECT', x: Math.round(box.left + box.width / 2),
                     y: Math.round(box.top + box.height / 2), box: [box.left, box.top, box.right, box.bottom]};
  if (described.native) {
    described.options = [...dropdown.options].map((option) => (option.label || option.text).trim());
    described.selected = dropdown.selectedIndex;
    described.focused = dropdown === document.activeElement;
  }
  return described;
}
