import { Routes } from '@angular/router';
import { Probe } from './probe';

export const routes: Routes = [
  { path: '', component: Probe },
  { path: 'forms/deep', component: Probe },
  { path: '**', redirectTo: '' },
];
