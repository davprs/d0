// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { PLATFORM_ID } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { NavigationEnd, Router } from '@angular/router';
import { Subject } from 'rxjs';
import { afterEach, vi } from 'vitest';
import { Analytics } from './analytics';

type TestCommand = [string, ...unknown[]];
type TestWindow = Window & { _paq?: TestCommand[] };

describe('Analytics', () => {
  let navigations: Subject<NavigationEnd>;
  let siteId: HTMLMetaElement;

  const routerProvider = () => ({
    provide: Router,
    useValue: { events: navigations.asObservable() },
  });

  beforeEach(() => {
    navigations = new Subject<NavigationEnd>();
    window.history.replaceState({}, '', '/');
    siteId = document.createElement('meta');
    siteId.name = 'd0-matomo-site-id';
    siteId.content = '1';
    document.head.appendChild(siteId);
    TestBed.configureTestingModule({ providers: [routerProvider()] });
  });

  afterEach(() => {
    document.querySelectorAll('#matomo-tracker').forEach((script) => script.remove());
    delete (window as TestWindow)._paq;
    siteId.remove();
    window.history.replaceState({}, '', '/');
    vi.restoreAllMocks();
  });

  it('creates no tracker queue, script, or DOM access side effects before explicit opt-in', () => {
    const createElement = vi.spyOn(document, 'createElement');
    TestBed.inject(Analytics);

    expect(createElement).not.toHaveBeenCalled();
    expect((window as TestWindow)._paq).toBeUndefined();
    expect(document.querySelector('#matomo-tracker')).toBeNull();
  });

  it('loads the standard tracker after opt-in and collects only path-only page URLs', () => {
    window.history.replaceState({}, '', '/deep/link?private=value#private-fragment');
    const analytics = TestBed.inject(Analytics);
    analytics.optIn();

    const script = document.querySelector<HTMLScriptElement>('#matomo-tracker');
    expect(script?.getAttribute('src')).toBe('/matomo.js');
    expect(script?.async).toBe(true);
    const queue = (window as TestWindow)._paq;
    expect(queue).toContainEqual(['setTrackerUrl', '/matomo.php']);
    expect(queue).toContainEqual(['setSiteId', '1']);
    expect(queue).toContainEqual(['trackPageView']);
    expect(JSON.stringify(queue)).toContain(`${window.location.origin}/deep/link`);
    expect(JSON.stringify(queue)).not.toContain('private=value');
    expect(JSON.stringify(queue)).not.toContain('private-fragment');

    window.history.replaceState({}, '', '/next?another=secret#fragment');
    navigations.next(new NavigationEnd(1, '/next?another=secret', '/next?another=secret'));
    expect(queue?.filter(([command]) => command === 'trackPageView')).toHaveLength(2);
    expect(JSON.stringify(queue)).toContain(`${window.location.origin}/next`);
    expect(JSON.stringify(queue)).not.toContain('another=secret');
  });

  it('uses the overlay-provided site ID instead of assuming the initial site', () => {
    siteId.content = '2';
    const analytics = TestBed.inject(Analytics);
    analytics.optIn();

    expect((window as TestWindow)._paq).toContainEqual(['setSiteId', '2']);
    expect((window as TestWindow)._paq).not.toContainEqual(['setSiteId', '1']);
  });

  it.each([undefined, '0', 'not-numeric', '2147483648'])(
    'rejects invalid runtime site ID %s without consenting or creating tracker state',
    (invalidSiteId) => {
      if (invalidSiteId === undefined) siteId.remove();
      else siteId.content = invalidSiteId;
      const analytics = TestBed.inject(Analytics);

      expect(() => analytics.optIn()).toThrow('Matomo runtime site ID is missing or invalid');
      expect(analytics.consented()).toBe(false);
      expect((window as TestWindow)._paq).toBeUndefined();
      expect(document.querySelector('#matomo-tracker')).toBeNull();
    },
  );

  it('unsubscribes, drains pending page views, removes the script, and deletes cookies on withdrawal', () => {
    const analytics = TestBed.inject(Analytics);
    analytics.optIn();
    analytics.withdraw();

    expect(document.querySelector('#matomo-tracker')).toBeNull();
    const queue = (window as TestWindow)._paq ?? [];
    expect(queue.some(([command]) => command === 'trackPageView')).toBe(false);
    expect(queue).toContainEqual(['setTrackerUrl', '/matomo.php']);
    expect(queue).toContainEqual(['setSiteId', '1']);
    expect(queue).toContainEqual(['forgetConsentGiven']);
    expect(queue).toContainEqual(['deleteCookies']);

    const commandCount = queue.length;
    navigations.next(new NavigationEnd(1, '/next', '/next'));
    expect(queue).toHaveLength(commandCount);
  });

  it('delivers cleanup commands through an already loaded tracker queue', () => {
    const analytics = TestBed.inject(Analytics);
    analytics.optIn();
    const script = document.querySelector<HTMLScriptElement>('#matomo-tracker');
    script?.dispatchEvent(new Event('load'));
    const queue = (window as TestWindow)._paq;
    const executed: TestCommand[] = [];
    if (queue) {
      queue.splice(0, queue.length);
      queue.push = (...commands: TestCommand[]) => {
        executed.push(...commands);
        return 0;
      };
    }

    analytics.withdraw();
    expect(executed).toEqual([['forgetConsentGiven'], ['deleteCookies']]);
  });

  it('does not access browser tracking APIs when rendered on the server', () => {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [routerProvider(), { provide: PLATFORM_ID, useValue: 'server' }],
    });
    const createElement = vi.spyOn(document, 'createElement');
    const analytics = TestBed.inject(Analytics);

    analytics.optIn();
    analytics.withdraw();
    expect(createElement).not.toHaveBeenCalled();
    expect((window as TestWindow)._paq).toBeUndefined();
  });
});
