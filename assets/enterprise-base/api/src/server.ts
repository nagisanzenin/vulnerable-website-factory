import crypto from 'crypto';
import { Server } from 'http';
import { createApp } from './app';
import { loadConfig } from './config';
import { createPool, migrate, one } from './db/pool';
import { seed } from './seed/seed';
import { loadSlots } from './slots';

const FLAG_SHAPE = /^FLAG\{[A-Za-z0-9_-]{24,}\}$/;

async function main(): Promise<void> {
  const config = loadConfig();
  const slots = loadSlots();
  const flag = process.env.LAB_FLAG || `FLAG{${crypto.randomBytes(24).toString('base64url')}}`;
  if (!FLAG_SHAPE.test(flag)) throw new Error('LAB_FLAG must look like FLAG{<24+ letters, digits, _ or ->}');

  const db = createPool(config.databaseUrl);
  let server: Server | null = null;
  let stopping = false;
  const stop = () => {
    if (stopping) return;
    stopping = true;
    const force = setTimeout(() => process.exit(1), 10_000);
    force.unref();
    const finish = () => {
      void db.end().finally(() => process.exit(0));
    };
    if (server) {
      server.close(finish);
      server.closeIdleConnections?.();
    } else {
      finish();
    }
  };
  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);

  for (let attempt = 1; ; attempt += 1) {
    if (stopping) return;
    try {
      await db.query('SELECT 1');
      break;
    } catch (error) {
      if (attempt >= 30) throw error;
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  }
  if (stopping) return;

  await migrate(db);
  const existing = await one<{ n: string }>(db, 'SELECT count(*) AS n FROM orgs');
  if (Number(existing?.n ?? 0) === 0) {
    const summary = await seed(db, { flag, playerPassword: process.env.LAB_PLAYER_PASSWORD, uploadDir: config.uploadDir });
    const digest = crypto.createHash('sha256').update(flag).digest('hex').slice(0, 12);
    console.log(`[seed] ${summary.orgs} workspaces, ${summary.users} users, ${summary.requests} requests; flag sha256 ${digest}…`);
    console.log(`[seed] player accounts: ${summary.players.join(', ')} (Halden baseline requester; Corvid cross-tenant outsider for chain labs)`);
    console.log(`[seed] pending contractor invite for ${summary.challengeInvite.email}; token: ${summary.challengeInvite.token}`);
    if (summary.generatedPassword) {
      console.log(`[seed] LAB_PLAYER_PASSWORD was not set; generated player password: ${summary.generatedPassword}`);
    }
  } else {
    console.log(`[boot] existing database with ${existing?.n} workspaces`);
  }
  if (stopping) return;

  const app = createApp({ db, config, slots });
  server = app.listen(config.port, () => {
    console.log(`[boot] ${config.productName} listening on :${config.port}`);
  });
}

main().catch((error) => {
  console.error('[boot] failed:', error instanceof Error ? error.message : error);
  process.exit(1);
});
