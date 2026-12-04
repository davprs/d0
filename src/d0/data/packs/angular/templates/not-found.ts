// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { Component, RESPONSE_INIT, inject } from '@angular/core';

@Component({
  selector: 'app-not-found',
  templateUrl: './not-found.html',
})
export class NotFound {
  constructor() {
    const response = inject(RESPONSE_INIT, { optional: true });
    if (response) {
      response.status = 404;
    }
  }
}
