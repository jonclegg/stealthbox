// The console: which screen the address asks for.
//   /console               the open browsers: the newest one large, every one in the strip
//   /console#<browser id>  that browser large
//   /console#/settings     settings (a browser id never holds a "/")

import { Browsers } from './browsers.js';
import { byId } from './dom.js';
import { Settings } from './settings.js';
import './viewport.js';

const app = byId('app');
const settings = new Settings();
const browsers = new Browsers();

// The sign-in page's "you were signed out" flag has done its job once the console is open.
if (location.search) history.replaceState(null, '', `/console${location.hash}`);

function route(moved) {
  const hash = decodeURIComponent(location.hash.slice(1));
  if (hash === '/settings') {
    app.dataset.screen = 'settings';
    byId('settings-link').setAttribute('aria-current', 'page');
    browsers.hide();
    byId('settings-screen').hidden = false;
    document.title = 'Settings · Stealthbox console';
    settings.open();
    if (moved) byId('settings-title').focus();
    return;
  }
  app.dataset.screen = 'browser';
  byId('settings-link').removeAttribute('aria-current');
  byId('settings-screen').hidden = true;
  browsers.pick(hash || null, moved);
}

addEventListener('hashchange', () => route(true));
route(false);
browsers.start();
