() => {
  const viewportWidth = window.innerWidth;
  const viewportHeight = window.innerHeight;
  const centerX = viewportWidth / 2;
  const centerY = viewportHeight / 2;

  const isVisible = (element) => {
    const style = getComputedStyle(element);
    return style.visibility !== 'hidden' && style.display !== 'none' && parseFloat(style.opacity) > 0.05;
  };

  const hasVisibleAncestors = (element) => {
    let current = element;
    while (current && current !== document.documentElement) {
      if (!isVisible(current)) return false;
      current = current.parentElement;
    }
    return true;
  };

  const isCompactInViewport = (rect) => {
    if (rect.width < 180 || rect.width > 820 || rect.height < 140 || rect.height > 820) return false;
    const visibleWidth = Math.min(rect.right, viewportWidth) - Math.max(rect.left, 0);
    const visibleHeight = Math.min(rect.bottom, viewportHeight) - Math.max(rect.top, 0);
    return visibleWidth >= 120 && visibleHeight >= 100;
  };

  const climbToWidget = (seed) => {
    if (!hasVisibleAncestors(seed)) return null;
    let best = null;
    let current = seed;
    for (let depth = 0; depth < 8 && current && current !== document.body; depth += 1) {
      if (!isVisible(current)) return null;
      const rect = current.getBoundingClientRect();
      if (rect.width > 820 || rect.height > 820) break;
      if (isCompactInViewport(rect)) {
        best = {element: current, rect};
      }
      current = current.parentElement;
    }
    return best;
  };

  const scoreCandidate = (seed, element, rect) => {
    let score = 0;
    const keywordPattern = /captcha|verify|challenge|slider|puzzle|dialog|modal|popup|widget/;
    let walker = seed;
    for (let depth = 0; depth < 10 && walker && walker !== document.body; depth += 1) {
      const descriptor = `${walker.id || ''} ${typeof walker.className === 'string' ? walker.className : ''} ${walker.getAttribute('role') || ''}`.toLowerCase();
      if (keywordPattern.test(descriptor)) {
        score += 4;
        break;
      }
      if (walker === element) break;
      walker = walker.parentElement;
    }
    walker = element;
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
    const seedRect = seed.getBoundingClientRect();
    if (seedRect.width < 140 || seedRect.height < 90) return;
    if (seedRect.width > 820 || seedRect.height > 820) return;
    if (seedRect.right <= 0 || seedRect.left >= viewportWidth || seedRect.bottom <= 0 || seedRect.top >= viewportHeight) return;
    const climbed = climbToWidget(seed);
    if (!climbed || seen.has(climbed.element)) return;
    seen.add(climbed.element);
    const score = scoreCandidate(seed, climbed.element, climbed.rect);
    if (score < 2) return;
    candidates.push({
      x: climbed.rect.left,
      y: climbed.rect.top,
      width: climbed.rect.width,
      height: climbed.rect.height,
      score,
      area: climbed.rect.width * climbed.rect.height,
    });
  };

  for (const seed of document.querySelectorAll('img, canvas, iframe')) {
    considerSeed(seed);
  }
  for (const element of document.querySelectorAll('div, section')) {
    const rect = element.getBoundingClientRect();
    if (rect.width < 140 || rect.height < 90 || rect.width > 760 || rect.height > 720) continue;
    if (rect.right <= 0 || rect.left >= viewportWidth || rect.bottom <= 0 || rect.top >= viewportHeight) continue;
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
