import test from 'node:test';
import assert from 'node:assert/strict';
import { bindNavigation } from '../frontend/src/app/navigation.js';
import { loginWithPassword, logout, getCurrentRole } from '../frontend/src/auth/auth-service.js';
import { roleCanViewSection } from '../frontend/src/auth/auth-roles.js';

test('guest opens observations and gate lookup, staff-only panels stay hidden, only the selected section shows', async () => {
  const previous = { window: globalThis.window, document: globalThis.document, location: globalThis.location,
    sessionStorage: globalThis.sessionStorage, fetch: globalThis.fetch, CustomEvent: globalThis.CustomEvent };
  const events = new EventTarget();
  const staffOnly = new Set(['overview', 'tien-analysis', 'data-explorer', 'forecasts', 'data-quality']);
  const elements = ['overview', 'observations', 'tien-analysis', 'data-explorer', 'forecasts', 'data-quality', 'gates'].map(view => ({
    dataset: { view, ...(staffOnly.has(view) ? { visibleForRoles: 'FIELD_STAFF INSPECTOR' } : {}) },
    hidden: false, scrollIntoView() {},
  }));
  const links = elements.map(element => ({ hash: '#' + element.dataset.view, textContent: element.dataset.view,
    dataset: { ...element.dataset }, hidden: false,
    setAttribute(name, value) { this[name] = value; }, removeAttribute(name) { delete this[name]; } }));
  globalThis.window = events;
  globalThis.location = { hash: '#data-quality' };
  globalThis.document = {
    title: '', querySelectorAll(selector) {
      // body[data-view] carries the current screen for CSS: a plain '[data-view]' query would return it and the loop would hide the whole page
      if (selector === '[data-view]') return [...elements, document.body];
      if (selector === '[data-view]:not(body)') return elements;
      if (selector === 'nav a') return links;
      if (selector === '[data-visible-for-roles]') return [...elements, ...links].filter(item => item.dataset.visibleForRoles);
      return [];
    },
    querySelector() { return links.find(link => link['aria-current'] === 'page'); },
    body: { dataset: { view: 'overview' }, hidden: false },
    getElementById(view) { return elements.find(item => item.dataset.view === view); },
  };
  const store = new Map();
  globalThis.sessionStorage = { setItem: (key, value) => store.set(key, value), getItem: key => store.get(key) || null,
    removeItem: key => store.delete(key) };
  globalThis.CustomEvent = class extends Event { constructor(type, options) { super(type); this.detail = options.detail; } };
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ access_token: 'test-token',
    user: { username: 'canbo', display_name: 'Cán bộ đo', role: 'FIELD_STAFF' } }) });
  try {
    bindNavigation(view => roleCanViewSection(getCurrentRole(), view));
    assert.equal(location.hash, '#observations');
    assert.equal(elements.find(item => item.dataset.view === 'data-quality').hidden, true);
    for (const restricted of ['overview', 'data-explorer', 'tien-analysis', 'forecasts']) {
      location.hash = '#' + restricted; events.dispatchEvent(new Event('hashchange'));
      assert.equal(location.hash, '#observations');
      assert.equal(links.find(link => link.hash === '#' + restricted).hidden, true);
      assert.equal(elements.find(item => item.dataset.view === restricted).hidden, true);
    }
    location.hash = '#gates'; events.dispatchEvent(new Event('hashchange'));
    assert.equal(location.hash, '#gates');
    assert.equal(elements.find(item => item.dataset.view === 'gates').hidden, false);
    await loginWithPassword('canbo', 'test-password');
    location.hash = '#data-quality'; events.dispatchEvent(new Event('hashchange'));
    assert.equal(elements.find(item => item.dataset.view === 'data-quality').hidden, false);
    location.hash = '#forecasts'; events.dispatchEvent(new Event('hashchange'));
    assert.equal(elements.find(item => item.dataset.view === 'data-quality').hidden, true);
    assert.equal(elements.find(item => item.dataset.view === 'forecasts').hidden, false);
    location.hash = '#data-explorer'; events.dispatchEvent(new Event('hashchange'));
    assert.equal(elements.find(item => item.dataset.view === 'data-explorer').hidden, false);
    assert.equal(document.body.hidden, false, 'switching screens must never hide the page body');
    assert.equal(document.body.dataset.view, 'data-explorer');
  } finally {
    logout();
    Object.assign(globalThis, previous);
  }
});
