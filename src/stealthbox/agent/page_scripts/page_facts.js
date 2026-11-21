() => ({
  width: innerWidth,
  height: innerHeight,
  ratio: devicePixelRatio,
  platform: navigator.platform,
  visibility: document.visibilityState,
  now: performance.now(),
})
