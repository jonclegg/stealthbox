() => {
  // What is in view: the window's scroll position and where the element at the centre sits,
  // which also moves when a page scrolls an inner container.
  const el = document.elementFromPoint(innerWidth / 2, innerHeight / 2);
  return [scrollY, el ? el.tagName : '', el ? Math.round(el.getBoundingClientRect().top) : 0];
}
