([textLimit, linkLimit]) => {
  const main = document.querySelector('main');
  const scope = main && (main.innerText || '').trim().length > 200 ? main : document.body;
  const text = (scope.innerText || '').replace(/\n{3,}/g, '\n\n').slice(0, textLimit);
  const seen = new Set();
  const links = [];
  for (const a of document.querySelectorAll('a[href]')) {
    const label = (a.innerText || a.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ');
    if (!label || seen.has(a.href) || !a.href.startsWith('http')) continue;
    seen.add(a.href);
    // Tracking parameters make some hrefs kilobytes long; the path is what matters.
    links.push(label.slice(0, 80) + ' -> ' + a.href.slice(0, 200));
    if (links.length >= linkLimit) break;
  }
  return {text, links};
}
