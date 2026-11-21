() => ({
  width: innerWidth,
  height: innerHeight,
  ratio: devicePixelRatio,
  platform: navigator.platform,
  visibility: document.visibilityState,
  now: performance.now(),
  // The browser's own local date: its timezone is the exit address's, and a site's calendar
  // counts from it. Read in this helper world, where Date is not the page's.
  today: ((date) => [date.getFullYear(), date.getMonth() + 1, date.getDate()])(new Date()),
})
