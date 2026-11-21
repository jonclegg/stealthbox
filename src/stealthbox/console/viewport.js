// Keeps the console the height of what the person can see.
//
// iOS Safari does not shrink the page for the on-screen keyboard (100dvh ignores it); it
// shrinks the visual viewport and scrolls it. The console takes that height and moves to
// where the visual viewport is, so the live view stays in sight while typing into it.
// Chrome on Android resizes the page itself (interactive-widget=resizes-content in the
// viewport tag). While the page is pinch-zoomed the visual viewport is the zoomed part,
// not the screen, so the console keeps its full height then.

const viewport = window.visualViewport;
const root = document.documentElement;

function fit() {
  if (Math.abs(viewport.scale - 1) > 0.01) {
    root.style.removeProperty('--app-height');
    document.body.style.transform = '';
    return;
  }
  root.style.setProperty('--app-height', `${viewport.height}px`);
  document.body.style.transform = viewport.offsetTop ? `translateY(${viewport.offsetTop}px)` : '';
}

viewport.addEventListener('resize', fit);
viewport.addEventListener('scroll', fit);
fit();
