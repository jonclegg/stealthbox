() => {
  // The page's own <iframe> elements, through open shadow roots, with whether each is in
  // view at a real size and its viewport box: a frame only an out-of-view one can hold is
  // never asked for its box, and a visible one with a unique name or address reuses this box.
  const elements = [];
  const collect = (root) => {
    for (const element of root.querySelectorAll('*')) {
      if (element.shadowRoot) collect(element.shadowRoot);
      if (element.tagName !== 'IFRAME') continue;
      const box = element.getBoundingClientRect();
      const shown = box.width >= 4 && box.height >= 4 && box.right > 0 && box.bottom > 0
                    && box.left < innerWidth && box.top < innerHeight;
      elements.push({name: element.name, src: element.hasAttribute('srcdoc') ? 'about:srcdoc' : (element.src || 'about:blank'),
                     shown, box: shown ? {x: box.x, y: box.y, width: box.width, height: box.height} : null});
    }
  };
  collect(document);
  return [innerWidth, innerHeight, elements];
}
