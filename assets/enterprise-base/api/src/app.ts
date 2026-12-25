import fs from 'fs';
import path from 'path';
import express, { Express } from 'express';
import { Deps } from './deps';
import { errorHandler, notFound } from './http/errors';
import { accountRoutes } from './modules/account';
import { authRoutes } from './modules/auth';
import { orgRoutes } from './modules/org';
import { requestRoutes } from './modules/requests';
import { vendorRoutes } from './modules/vendors';
import { workspaceRoutes } from './modules/workspace';
import { authenticate } from './security/context';
import { securityHeaders } from './security/limits';

export function createApp(deps: Deps): Express {
  const app = express();
  app.disable('x-powered-by');
  app.set('trust proxy', deps.config.trustProxy ? 1 : false);
  app.use(securityHeaders(deps.config.cookieSecure));

  app.get('/healthz', (_req, res) => {
    res.type('text/plain').send('ok');
  });
  app.get('/robots.txt', (_req, res) => {
    res.type('text/plain').send('User-agent: *\nDisallow: /\n');
  });

  const api = express.Router();
  api.use(express.json({ limit: '100kb' }));
  api.use((_req, res, next) => {
    res.setHeader('Cache-Control', 'no-store');
    next();
  });
  api.use(authenticate(deps.db));
  api.use(authRoutes(deps));
  api.use(accountRoutes(deps));
  api.use(orgRoutes(deps));
  api.use(vendorRoutes(deps));
  api.use(requestRoutes(deps));
  api.use(workspaceRoutes(deps));
  api.use((_req, _res, next) => next(notFound('Endpoint')));
  app.use('/api', api);

  const index = path.join(deps.config.webDir, 'index.html');
  if (fs.existsSync(index)) {
    app.use(
      '/assets',
      express.static(path.join(deps.config.webDir, 'assets'), { immutable: true, maxAge: '365d', index: false }),
      (_req, _res, next) => next(notFound('Asset')),
    );
    app.use(express.static(deps.config.webDir, { index: false, maxAge: '1h' }));
    app.get('*', (_req, res) => {
      res.setHeader('Cache-Control', 'no-cache');
      res.sendFile(index);
    });
  }

  app.use(errorHandler);
  return app;
}
