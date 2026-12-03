import { DOCUMENT, Injectable, afterNextRender, inject, signal } from '@angular/core';

export type ThemePreference = 'system' | 'light' | 'dark';
type EffectiveTheme = 'light' | 'dark';

const STORAGE_KEY = 'prototype.theme';
const preferences = new Set<ThemePreference>(['system', 'light', 'dark']);

@Injectable({ providedIn: 'root' })
export class Theme {
  private readonly document = inject(DOCUMENT);
  private media: MediaQueryList | undefined;
  private listening = false;

  // SSR and the first client render both stay neutral. Reconciliation is post-hydration.
  readonly preference = signal<ThemePreference>('system');
  readonly effective = signal<EffectiveTheme>('light');
  readonly bootstrapReady = signal(false);

  private readonly mediaChanged = () => {
    if (this.preference() === 'system') {
      this.apply('system');
    }
  };

  private readonly storageChanged = (event: StorageEvent) => {
    if (event.key === STORAGE_KEY || event.key === null) {
      const preference = this.validPreference(event.newValue);
      this.preference.set(preference);
      this.apply(preference);
    }
  };

  constructor() {
    afterNextRender(() => this.initialize());
  }

  select(preference: ThemePreference): void {
    this.preference.set(preference);
    try {
      window.localStorage.setItem(STORAGE_KEY, preference);
    } catch {
      // The in-memory choice still works when persistence is blocked.
    }
    this.apply(preference);
    this.listen();
  }

  toggleEffective(): void {
    this.select(this.effective() === 'dark' ? 'light' : 'dark');
  }

  private initialize(): void {
    const root = this.document.documentElement;
    const ready = root.getAttribute('data-theme-ready') === 'true';
    const preference = ready
      ? this.validPreference(root.getAttribute('data-theme-preference'))
      : 'system';
    const effective = ready && root.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';

    this.preference.set(preference);
    this.effective.set(effective);
    this.bootstrapReady.set(ready);

    if (!ready) {
      root.setAttribute('data-theme', 'light');
      root.setAttribute('data-theme-preference', 'system');
    } else {
      this.listen();
    }
  }

  private apply(preference: ThemePreference): void {
    let systemDark = false;
    try {
      systemDark = this.media?.matches ?? window.matchMedia('(prefers-color-scheme: dark)').matches;
    } catch {
      // Light remains the fallback if matchMedia itself is unavailable.
    }
    const effective = preference === 'system' ? (systemDark ? 'dark' : 'light') : preference;
    const root = this.document.documentElement;

    // This single visual mutation switches local rules for app and overlay DOM together.
    root.setAttribute('data-theme', effective);
    root.setAttribute('data-theme-preference', preference);
    root.setAttribute('data-theme-ready', 'true');
    this.effective.set(effective);
    this.bootstrapReady.set(true);
  }

  private listen(): void {
    if (this.listening) {
      return;
    }
    this.listening = true;
    try {
      this.media = window.matchMedia('(prefers-color-scheme: dark)');
      this.media.addEventListener('change', this.mediaChanged);
    } catch {
      this.media = undefined;
    }
    window.addEventListener('storage', this.storageChanged);
  }

  private validPreference(value: string | null): ThemePreference {
    return value !== null && preferences.has(value as ThemePreference)
      ? (value as ThemePreference)
      : 'system';
  }
}
