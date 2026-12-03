import {
  ApplicationConfig,
  CSP_NONCE,
  DOCUMENT,
  REQUEST,
  inject,
  provideBrowserGlobalErrorListeners,
} from '@angular/core';
import { provideClientHydration, withNoIncrementalHydration } from '@angular/platform-browser';
import { provideAnimationsAsync } from '@angular/platform-browser/animations/async';
import { provideRouter } from '@angular/router';
import { en_US, provideNzI18n } from 'ng-zorro-antd/i18n';
import { routes } from './app.routes';

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideRouter(routes),
    provideClientHydration(withNoIncrementalHydration()),
    provideAnimationsAsync(),
    provideNzI18n(en_US),
    {
      provide: CSP_NONCE,
      useFactory: () => {
        const document = inject(DOCUMENT);
        const request = inject(REQUEST, { optional: true });
        const requestNonce = request?.headers.get('x-prototype-csp-nonce');
        if (requestNonce) {
          // The browser provider reads this outside Angular's hydrated component subtree.
          document.documentElement.setAttribute('data-csp-nonce', requestNonce);
        }
        return requestNonce ?? document.documentElement.getAttribute('data-csp-nonce');
      },
    },
  ],
};
