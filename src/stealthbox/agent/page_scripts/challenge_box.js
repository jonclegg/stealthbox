() => {
  const viewportWidth = window.innerWidth;
  const viewportHeight = window.innerHeight;
  const centerX = viewportWidth / 2;
  const centerY = viewportHeight / 2;

  const isVisible = (element) => {
    const style = getComputedStyle(element);
    return style.visibility !== 'hidden' && style.display !== 'none' && parseFloat(style.opacity) > 0.05;
  };

  const isCompactInViewport = (rect) => (
    rect.width >= 180 && rect.width <= 820
    && rect.height >= 140 && rect.height <= 820
    && rect.right > 20 && rect.bottom > 20
    && rect.left < viewportWidth - 20 && rect.top < viewportHeight - 20
  );

  const climbToWidget = (seed) => {
    let best = null;
    let current = seed;
    for (let depth = 0; depth < 8 && current && current !== document.body; depth += 1) {
      if (!isVisible(current)) break;
      const rect = current.getBoundingClientRect();
      if (rect.width > 820 || rect.height > 820) break;
      if (isCompactInViewport(rect)) {
        best = {element: current, rect};
      }
      current = current.parentElement;
    }
    return best;
  };

  const scoreCandidate = (element, rect) => {
    let score = 0;
    const tagAndAttributes = `${element.id || ''} ${typeof element.className === 'string' ? element.className : ''} ${element.getAttribute('role') || ''}`.toLowerCase();
    if (/captcha|verify|challenge|slider|puzzle|dialog|modal|popup|widget/.test(tagAndAttributes)) score += 4;
    let walker = element;
    for (let depth = 0; depth < 5 && walker && walker !== document.body; depth += 1) {
      const style = getComputedStyle(walker);
      const zIndex = parseInt(style.zIndex, 10) || 0;
      if ((style.position === 'fixed' || style.position === 'absolute') && zIndex >= 10) {
        score += 3;
        break;
      }
      walker = walker.parentElement;
    }
    const distanceToCenter = Math.hypot(
      (rect.left + rect.width / 2) - centerX,
      (rect.top + rect.height / 2) - centerY,
    );
    if (distanceToCenter < Math.min(viewportWidth, viewportHeight) * 0.35) score += 2;
    return score;
  };

  const seen = new Set();
  const candidates = [];

  const considerSeed = (seed) => {
    if (!isVisible(seed)) return;
    const seedRect = seed.getBoundingClientRect();
    if (seedRect.width < 140 || seedRect.height < 90) return;
    if (seedRect.width > 820 || seedRect.height > 820) return;
    const climbed = climbToWidget(seed);
    if (!climbed || seen.has(climbed.element)) return;
    seen.add(climbed.element);
    candidates.push({
      x: climbed.rect.left,
      y: climbed.rect.top,
      width: climbed.rect.width,
      height: climbed.rect.height,
      score: scoreCandidate(climbed.element, climbed.rect),
      area: climbed.rect.width * climbed.rect.height,
    });
  };

  for (const seed of document.querySelectorAll('img, canvas, iframe')) {
    considerSeed(seed);
  }
  for (const element of document.querySelectorAll('div, section')) {
    const rect = element.getBoundingClientRect();
    if (rect.width < 140 || rect.height < 90 || rect.width > 760 || rect.height > 720) continue;
    const style = getComputedStyle(element);
    if (style.backgroundImage && style.backgroundImage !== 'none' && style.backgroundImage.includes('url(')) {
      considerSeed(element);
    }
  }

  if (!candidates.length) return null;
  candidates.sort((first, second) => (second.score - first.score) || (second.area - first.area));
  const chosen = candidates[0];
  return {x: chosen.x, y: chosen.y, width: chosen.width, height: chosen.height};
}
