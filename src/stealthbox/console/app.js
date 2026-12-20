// The console: which browser the address asks for.
//   /console               the open browsers: the newest one large, every one as a tab in the bar
//   /console#<browser id>  that browser large
//   /console#/settings     the console with Settings open (a browser id never holds a "/")
// Settings is a dialog over the console, opened by its button; it has no screen of its own.
// New browser is a dialog too: the owner opens a browser of their own.

import { Browsers } from './browsers.js';
import { NewBrowser } from './newbrowser.js';
import { Settings } from './settings.js';
import './viewport.js';

const settings = new Settings();
const browsers = new Browsers();
new NewBrowser((browser) => browsers.opened(browser), (proxies) => browsers.setProxies(proxies));

// The sign-in page's "you were signed out" flag has done its job once the console is open.
if (location.search) history.replaceState(null, '', `/console${location.hash}`);

function route(moved) {
  const hash = decodeURIComponent(location.hash.slice(1));
  if (hash === '/settings') {
    history.replaceState(null, '', '/console');
    browsers.pick(null, false);
    settings.open();
    return;
  }
  browsers.pick(hash || null, moved);
}

addEventListener('hashchange', () => route(true));
route(false);
browsers.start();
