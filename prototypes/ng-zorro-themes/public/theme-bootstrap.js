// PROTOTYPE: parser-blocking, same-origin theme initialization. No inline script/style.
(() => {
  const root = document.documentElement;
  const storageKey = 'prototype.theme';
  const valid = new Set(['system', 'light', 'dark']);
  let preference = 'system';
  let systemDark = false;

  try {
    const stored = window.localStorage.getItem(storageKey);
    if (stored !== null && valid.has(stored)) {
      preference = stored;
    }
  } catch {
    // Missing, corrupt, and blocked storage all retain the system fallback.
  }

  try {
    systemDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
  } catch {
    // A missing/blocked media API retains the stable light fallback.
  }

  root.setAttribute(
    'data-theme',
    preference === 'system' ? (systemDark ? 'dark' : 'light') : preference,
  );
  root.setAttribute('data-theme-preference', preference);
  root.setAttribute('data-theme-ready', 'true');
})();
