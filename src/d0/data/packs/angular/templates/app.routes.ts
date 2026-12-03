// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { Routes } from '@angular/router';
import { Home } from './home';
import { NotFound } from './not-found';

export const routes: Routes = [
  { path: '', component: Home },
  { path: 'deep/link', component: Home },
  { path: '404', component: NotFound },
  { path: '**', component: NotFound },
];
