import crypto from 'crypto';
import fs from 'fs';
import { loadConfig } from '../config';
import { createPool, migrate } from '../db/pool';
import { seed } from './seed';

/** Wipes the database and reseeds it. Development only: `npm run seed -- --yes`. */
async function main(): Promise<void> {
  if (!process.argv.includes('--yes')) {
    console.error('This drops every table in DATABASE_URL. Re-run with --yes to continue.');
    process.exit(2);
  }
  const config = loadConfig();
  const db = createPool(config.databaseUrl);
  try {
    await db.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public;');
    fs.rmSync(config.uploadDir, { recursive: true, force: true });
    fs.mkdirSync(config.uploadDir, { recursive: true, mode: 0o700 });
    await migrate(db);
    const flag = process.env.LAB_FLAG || `FLAG{${crypto.randomBytes(24).toString('base64url')}}`;
    const summary = await seed(db, { flag, playerPassword: process.env.LAB_PLAYER_PASSWORD, uploadDir: config.uploadDir });
    console.log(`seeded ${summary.orgs} workspaces, ${summary.users} users, ${summary.requests} requests`);
    if (summary.generatedPassword) console.log(`player password: ${summary.generatedPassword}`);
  } finally {
    await db.end();
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
