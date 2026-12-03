// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { Component, input, output } from '@angular/core';
import { NzButtonModule } from 'ng-zorro-antd/button';

@Component({
  selector: 'app-ui-button',
  imports: [NzButtonModule],
  template: `<button nz-button nzType="primary" class="d0-button" type="button" [disabled]="disabled()" (click)="pressed.emit()"><ng-content /></button>`,
})
export class UiButton {
  readonly disabled = input(false);
  readonly pressed = output<void>();
}
