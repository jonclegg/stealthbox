([x, y, minImages]) => {
  const largest = (srcset) => {
    let best = null, bestSize = -1;
    for (const part of (srcset || '').split(',')) {
      const [url, size] = part.trim().split(/\s+/);
      if (!url) continue;
      const n = parseFloat(size || '1') || 1;
      if (n > bestSize) { best = url; bestSize = n; }
    }
    return best;
  };
  const absolute = (url) => {
    try { return new URL(url, location.href).href; } catch (e) { return null; }
  };
  const imgUrls = (img) => [
    largest(img.getAttribute('srcset')) || largest(img.dataset.srcset),
    ...['data-src', 'data-lazy-src', 'data-original', 'data-zoom-image', 'data-full'].map((name) => img.getAttribute(name)),
    img.currentSrc || img.getAttribute('src'),
  ];
  const collect = (scope) => {
    const urls = [];
    const add = (url) => {
      const abs = url && absolute(url);
      if (abs && abs.startsWith('http') && !urls.includes(abs)) urls.push(abs);
    };
    for (const img of scope.querySelectorAll('img')) imgUrls(img).forEach(add);
    for (const source of scope.querySelectorAll('source')) {
      add(largest(source.getAttribute('srcset')) || largest(source.dataset.srcset));
    }
    for (const link of scope.querySelectorAll('a[href]')) {
      if (/\.(jpe?g|png|webp|avif)(\?|$)/i.test(link.getAttribute('href'))) add(link.getAttribute('href'));
    }
    return urls;
  };

  // The photos the page shows (rendered at least 100 px each way, so not icons),
  // as host + path: the page's data holds the same photo without the size query.
  const photoPath = (url) => { const parsed = new URL(url); return parsed.host + parsed.pathname; };
  const shownPaths = (scope) => {
    const paths = new Set();
    for (const img of scope.querySelectorAll('img')) {
      const box = img.getBoundingClientRect();
      if (box.width < 100 || box.height < 100) continue;
      for (const url of imgUrls(img)) {
        const abs = url && absolute(url);
        if (abs && abs.startsWith('http')) paths.add(photoPath(abs));
      }
    }
    return paths;
  };
  const imageValue = /^(https?:)?\/?\/[^\s"'<>]+\.(jpe?g|png|webp|avif|gif)(\?[^\s"'<>]*)?$/i;
  const fromData = (paths) => {
    const urls = [];
    const names = [...paths].map((path) => path.slice(path.lastIndexOf('/') + 1)).filter(Boolean);
    const mentions = (text) => names.some((name) => text.includes(name));
    // Walk JSON-like text, tracking which containers enclose each image URL; a
    // string that is itself JSON (a script string, a flight-data chunk) is walked
    // on its own. Then take the URLs in the smallest container holding every shown photo.
    const scan = (text) => {
      const stack = [];
      const found = [];
      let next = 0;
      for (let i = 0; i < text.length; i++) {
        const c = text[i];
        if (c === '{' || c === '[') { stack.push(next++); continue; }
        if (c === '}' || c === ']') { stack.pop(); continue; }
        if (c !== '"' && c !== "'") continue;
        let end = i + 1;
        while (end < text.length && text[end] !== c) end += text[end] === '\\' ? 2 : 1;
        const literal = text.slice(i, end + 1);
        i = end;
        let value = literal.slice(1, -1);
        if (c === '"') { try { value = JSON.parse(literal); } catch (e) {} }
        if (imageValue.test(value)) {
          const abs = absolute(value);
          if (abs) found.push({url: abs, within: stack.slice()});
        } else if (value.length > 200 && /[{[]/.test(value) && mentions(value)) {
          scan(value);
        }
      }
      const anchors = found.filter((item) => paths.has(photoPath(item.url)));
      if (!anchors.length) return;
      let common = anchors[0].within;
      for (const anchor of anchors) {
        let depth = 0;
        while (depth < common.length && common[depth] === anchor.within[depth]) depth++;
        common = common.slice(0, depth);
      }
      // Sharing only the outermost container means the whole page's data, not one item's.
      if (common.length < 2) return;
      const container = common[common.length - 1];
      const hosts = new Set(anchors.map((anchor) => new URL(anchor.url).host));
      for (const item of found) {
        if (item.within.includes(container) && hosts.has(new URL(item.url).host) && !urls.includes(item.url)) urls.push(item.url);
      }
    };
    if (!names.length) return urls;
    for (const script of document.querySelectorAll('script:not([src])')) {
      if (mentions(script.textContent)) scan(script.textContent);
    }
    return urls;
  };
  const withData = (urls, scope) => urls.concat(fromData(shownPaths(scope)).filter((url) => !urls.includes(url)));

  if (x !== null && y !== null) {
    let el = document.elementFromPoint(x, y);
    while (el && el !== document.documentElement) {
      if (collect(el).length >= minImages) return {scope: el.tagName.toLowerCase(), urls: withData(collect(el), el)};
      el = el.parentElement;
    }
  }

  const structured = [];
  const walk = (node) => {
    if (!node || typeof node !== 'object') return;
    if (Array.isArray(node)) { node.forEach(walk); return; }
    for (const value of [].concat(node.image || [])) {
      const url = typeof value === 'string' ? value : (value && (value.contentUrl || value.url));
      const abs = url && absolute(url);
      if (abs && !structured.includes(abs)) structured.push(abs);
    }
    for (const key of Object.keys(node)) if (key !== 'image') walk(node[key]);
  };
  for (const script of document.querySelectorAll('script[type="application/ld+json"]')) {
    try { walk(JSON.parse(script.textContent)); } catch (e) {}
  }
  const page = collect(document);
  return {scope: 'page', urls: withData(structured.concat(page.filter((url) => !structured.includes(url))), document)};
}
