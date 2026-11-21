() => {
  // The page's own <iframe> elements, through open shadow roots, with whether each is in
  // view at a real size: a frame only an out-of-view one can hold is never asked for its box.
  const elements = [];
  const collect = (root) => {
    for (const element of root.querySelectorAll('*')) {
      if (element.shadowRoot) collect(element.shadowRoot);
      if (element.tagName !== 'IFRAME') continue;
      const box = element.getBoundingClientRect();
      elements.push({name: element.name, src: element.hasAttribute('srcdoc') ? 'about:srcdoc' : (element.src || 'about:blank'),
                     shown: box.width >= 4 && box.height >= 4 && box.right > 0 && box.bottom > 0
                            && box.left < innerWidth && box.top < innerHeight});
    }
  };
  collect(document);
  return [innerWidth, innerHeight, elements];
}
