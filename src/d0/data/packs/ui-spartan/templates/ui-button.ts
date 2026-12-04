// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { Component, ElementRef, ViewChild, input, output } from '@angular/core';
import { BrnButtonImports } from '@spartan-ng/brain/button';

@Component({
  selector: 'app-ui-button',
  imports: [BrnButtonImports],
  template: `<button #button brnButton class="d0-button" type="button" [disabled]="disabled()" (click)="pressed.emit()"><ng-content /></button>`,
})
export class UiButton {
  @ViewChild('button', { static: true }) private button?: ElementRef<HTMLButtonElement>;
  readonly disabled = input(false);
  readonly pressed = output<void>();

  focus(): void {
    this.button?.nativeElement.focus();
  }
}
