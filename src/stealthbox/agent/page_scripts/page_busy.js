(since) => {
  // Whether the page is still loading or has had a network response since `since`
  // (performance.now() then). A full resource buffer (250 entries by default) records
  // nothing new, so it counts as busy.
  const entries = performance.getEntriesByType('resource');
  const busy = document.readyState !== 'complete' || entries.length >= 250
    || entries.some((entry) => entry.responseEnd > since);
  return [performance.now(), busy];
}
