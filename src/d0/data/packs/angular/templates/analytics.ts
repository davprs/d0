// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { DOCUMENT, isPlatformBrowser } from '@angular/common';
import { Injectable, PLATFORM_ID, inject, signal } from '@angular/core';
import { NavigationEnd, Router } from '@angular/router';
import { Subscription } from 'rxjs';

type MatomoCommand = [string, ...unknown[]];
type MatomoWindow = Window & { _paq?: MatomoCommand[] };

@Injectable({ providedIn: 'root' })
export class Analytics {
  readonly consented = signal(false);

  private readonly browser = isPlatformBrowser(inject(PLATFORM_ID));
  private readonly document = inject(DOCUMENT);
  private readonly router = inject(Router);
  private navigation?: Subscription;
  private script?: HTMLScriptElement;
  private trackerLoaded = false;
  private session = 0;

  optIn(): void {
    if (!this.browser || this.consented()) return;

    const siteId = this.document
      .querySelector('meta[name="d0-matomo-site-id"]')
      ?.getAttribute('content');
    if (!siteId || !/^[1-9][0-9]{0,9}$/.test(siteId) || Number(siteId) > 2147483647) {
      throw new Error('Matomo runtime site ID is missing or invalid');
    }
    this.consented.set(true);
    const session = ++this.session;
    const queue = this.queue();
    queue.push(['setTrackerUrl', '/matomo.php'], ['setSiteId', siteId]);
    this.trackPageView();
    this.navigation = this.router.events.subscribe((event) => {
      if (event instanceof NavigationEnd && this.consented()) this.trackPageView();
    });
    if (!this.trackerLoaded) this.loadTracker(session);
  }

  withdraw(): void {
    if (!this.browser || !this.consented()) return;

    this.consented.set(false);
    ++this.session;
    this.navigation?.unsubscribe();
    this.navigation = undefined;
    this.removeScript();

    const queue = (window as MatomoWindow)._paq;
    if (!queue) return;

    // Keep only tracker setup from commands that have not executed yet. In
    // particular, a late script load must never drain a pre-withdrawal page view.
    const setup = queue
      .splice(0, queue.length)
      .filter(([command]) => command === 'setTrackerUrl' || command === 'setSiteId');
    queue.push(...setup, ['forgetConsentGiven'], ['deleteCookies']);
  }

  private queue(): MatomoCommand[] {
    const target = window as MatomoWindow;
    return (target._paq ??= []);
  }

  private trackPageView(): void {
    const location = this.document.location;
    const pathOnlyUrl = location ? `${location.origin}${location.pathname}` : '/';
    this.queue().push(['setCustomUrl', pathOnlyUrl], ['trackPageView']);
  }

  private loadTracker(session: number): void {
    const document = this.document;
    const script = document.createElement('script');
    script.id = 'matomo-tracker';
    script.async = true;
    script.defer = true;
    script.src = '/matomo.js';
    script.onload = () => {
      if (session === this.session) this.trackerLoaded = true;
    };
    script.onerror = () => {
      script.remove();
      if (session === this.session && this.script === script) this.script = undefined;
    };
    this.script = script;
    document.head.appendChild(script);
  }

  private removeScript(): void {
    if (!this.script) return;
    this.script.onload = null;
    this.script.onerror = null;
    this.script.remove();
    this.script = undefined;
  }
}
