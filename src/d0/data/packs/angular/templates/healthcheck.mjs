// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { request as httpRequest } from 'node:http';
import { request as httpsRequest } from 'node:https';

const tls = process.env.D0_TLS_ENABLED === 'true';
const origins = JSON.parse(process.env.D0_PUBLIC_ORIGINS || '[]');
const host = origins.length ? new URL(origins[0]).host : `127.0.0.1:${process.env.PORT || 8080}`;
const request = tls ? httpsRequest : httpRequest;
const probe = request(
  {
    hostname: '127.0.0.1',
    port: Number(process.env.PORT || 8080),
    path: '/healthz',
    headers: { host },
    rejectUnauthorized: false,
    timeout: 5000,
  },
  (response) => {
    response.resume();
    response.on('end', () => process.exit(response.statusCode === 200 ? 0 : 1));
  },
);
probe.on('timeout', () => probe.destroy(new Error('health check timed out')));
probe.on('error', () => process.exit(1));
probe.end();
