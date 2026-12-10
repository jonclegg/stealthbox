() => {
  const width = window.innerWidth, height = window.innerHeight;
  const shown = (node) => {
    const style = getComputedStyle(node);
    return style.visibility !== 'hidden' && style.display !== 'none' && parseFloat(style.opacity) > 0.05;
  };
  const nodes = [...document.querySelectorAll('[id*="captcha" i], [id*="challenge" i]')];
  return nodes.map((node) => {
    const iframes = [...node.querySelectorAll('iframe')];
    if (!iframes.length) return null;
    const wrapperRect = node.getBoundingClientRect();
    const wrapperVisible = shown(node);
    const visible = wrapperVisible ? iframes.map((frame) => {
      const rect = frame.getBoundingClientRect();
      if (rect.width < 60 || rect.width > 420 || rect.height < 30 || rect.height > 90) return null;
      if (rect.right <= 0 || rect.bottom <= 0 || rect.left >= width || rect.top >= height) return null;
      if (!shown(frame)) return null;
      return {x: rect.x, y: rect.y, width: rect.width, height: rect.height};
    }).filter(Boolean) : [];
    return {
      wrapper: {x: wrapperRect.x, y: wrapperRect.y, width: wrapperRect.width, height: wrapperRect.height},
      visible,
    };
  }).filter(Boolean);
}
