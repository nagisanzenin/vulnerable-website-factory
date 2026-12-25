import fs from 'fs';
import path from 'path';
import { Pool, PoolClient, QueryResultRow } from 'pg';

export type Queryable = Pool | PoolClient;

export function createPool(databaseUrl: string): Pool {
  const pool = new Pool({ connectionString: databaseUrl, max: 10, idleTimeoutMillis: 30_000, connectionTimeoutMillis: 5_000 });
  pool.on('error', (err) => {
    console.error('[db] idle client error:', err.message);
  });
  return pool;
}

export async function one<T extends QueryResultRow>(
  db: Queryable,
  sql: string,
  params: unknown[] = [],
): Promise<T | null> {
  const result = await db.query<T>(sql, params);
  return result.rows[0] ?? null;
}

export async function many<T extends QueryResultRow>(
  db: Queryable,
  sql: string,
  params: unknown[] = [],
): Promise<T[]> {
  const result = await db.query<T>(sql, params);
  return result.rows;
}

export async function tx<T>(pool: Pool, work: (client: PoolClient) => Promise<T>): Promise<T> {
  const client = await pool.connect();
  let rollbackErr: Error | undefined;
  try {
    await client.query('BEGIN');
    const value = await work(client);
    await client.query('COMMIT');
    return value;
  } catch (error) {
    try {
      await client.query('ROLLBACK');
    } catch (err) {
      rollbackErr = err instanceof Error ? err : new Error(String(err));
    }
    throw error;
  } finally {
    client.release(rollbackErr);
  }
}

export async function migrate(pool: Pool): Promise<boolean> {
  const exists = await one<{ present: boolean }>(
    pool,
    "SELECT to_regclass('public.schema_version') IS NOT NULL AS present",
  );
  if (exists?.present) return false;
  const sql = fs.readFileSync(path.join(__dirname, 'schema.sql'), 'utf8');
  await tx(pool, async (client) => {
    await client.query(sql);
  });
  return true;
}
