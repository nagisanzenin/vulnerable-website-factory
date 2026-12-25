import path from 'path';

function bool(name: string, fallback: boolean): boolean {
  const raw = process.env[name];
  if (raw === undefined || raw === '') return fallback;
  return raw === '1' || raw.toLowerCase() === 'true';
}

function int(name: string, fallback: number): number {
  const raw = process.env[name];
  if (raw === undefined || raw === '') return fallback;
  if (!/^\d+$/.test(raw)) throw new Error(`${name} must be a positive integer`);
  const value = Number.parseInt(raw, 10);
  if (!Number.isSafeInteger(value) || value <= 0) throw new Error(`${name} must be a positive integer`);
  return value;
}

export interface Config {
  port: number;
  databaseUrl: string;
  cookieSecure: boolean;
  trustProxy: boolean;
  allowSignup: boolean;
  sessionTtlHours: number;
  uploadDir: string;
  maxUploadBytes: number;
  webDir: string;
  productName: string;
}

export function loadConfig(): Config {
  const databaseUrl = process.env.DATABASE_URL;
  if (!databaseUrl) throw new Error('DATABASE_URL is required');
  return {
    port: int('APP_PORT', 3000),
    databaseUrl,
    cookieSecure: bool('COOKIE_SECURE', false),
    trustProxy: bool('TRUST_PROXY', false),
    allowSignup: bool('ALLOW_SIGNUP', true),
    sessionTtlHours: int('SESSION_TTL_HOURS', 12),
    uploadDir: path.resolve(process.env.UPLOAD_DIR || 'data/uploads'),
    maxUploadBytes: int('MAX_UPLOAD_BYTES', 5 * 1024 * 1024),
    webDir: path.resolve(process.env.WEB_DIR || 'dist/web'),
    productName: process.env.PRODUCT_NAME || 'Keystone Procure',
  };
}
