import { many, one } from '../db/pool';
import { REQUEST_COLUMNS, REQUEST_FROM, visibility } from './shared';
import { RequestRow, RequestSearch } from './types';

const SORTS: Record<string, string> = {
  created: 'r.created_at',
  updated: 'r.updated_at',
  amount: 'r.amount_cents',
  number: 'r.id',
  needed_by: 'r.needed_by',
  title: 'lower(r.title)',
};

const requestSearch: RequestSearch = async (db, args) => {
  const params: unknown[] = [args.orgId];
  const where = ['r.org_id = $1', visibility(args.viewer, params)];
  if (args.q) {
    params.push(`%${args.q.replace(/[\\%_]/g, (c) => `\\${c}`)}%`);
    const p = `$${params.length}`;
    where.push(`(r.title ILIKE ${p} OR r.number ILIKE ${p} OR v.name ILIKE ${p} OR u.name ILIKE ${p})`);
  }
  if (args.status) {
    params.push(args.status);
    where.push(`r.status = $${params.length}`);
  }
  if (args.departmentId) {
    params.push(args.departmentId);
    where.push(`r.department_id = $${params.length}`);
  }
  if (args.vendorId) {
    params.push(args.vendorId);
    where.push(`r.vendor_id = $${params.length}`);
  }
  if (args.mine) {
    params.push(args.viewer.userId);
    where.push(`r.requester_id = $${params.length}`);
  }
  const sortKey = args.sort ?? '';
  const order = Object.hasOwn(SORTS, sortKey) ? SORTS[sortKey] : SORTS.created;
  const dir = args.dir === 'asc' ? 'ASC' : 'DESC';
  const clause = where.join(' AND ');
  const total = await one<{ n: string }>(db, `SELECT count(*) AS n ${REQUEST_FROM} WHERE ${clause}`, params);
  params.push(args.limit, args.offset);
  const rows = await many<RequestRow>(
    db,
    `SELECT ${REQUEST_COLUMNS} ${REQUEST_FROM} WHERE ${clause}
      ORDER BY ${order} ${dir} NULLS LAST, r.id DESC LIMIT $${params.length - 1} OFFSET $${params.length}`,
    params,
  );
  return { rows, total: Number(total?.n ?? 0) };
};

export default requestSearch;
