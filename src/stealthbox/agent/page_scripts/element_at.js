([x, y]) => {
  // Through open shadow roots: from the document, a field in one is only its host element.
  const atPoint = (root) => {
    const el = root.elementFromPoint(x, y);
    return el && el.shadowRoot && el.shadowRoot !== root ? atPoint(el.shadowRoot) || el : el;
  };
  return atPoint(document);
}
