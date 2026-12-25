import { Router } from 'express';
import { z } from 'zod';
import { Deps } from '../deps';
import { many, one } from '../db/pool';
import { notFound, parse, route } from '../http/errors';
import { audit, Id, money, pageOf, viewerOf } from '../http/support';
import { requirePermission } from '../security/context';
import { visibility } from '../slots/shared';

const VendorInput = z.object({
  name: z.string().trim().min(2).max(120),
  category: z.string().trim().min(2).max(60),
  status: z.enum(['active', 'pending_review', 'blocked']).default('pending_review'),
  risk_tier: z.enum(['low', 'medium', 'high']).default('low'),
  contact_name: z.string().trim().max(80).default(''),
  contact_email: z.union([z.string().trim().toLowerCase().email().max(254), z.literal('')]).default(''),
  payment_terms: z.enum(['Net 15', 'Net 30', 'Net 45', 'Net 60', 'Due on receipt']).default('Net 30'),
  tax_id_last4: z.union([z.string().regex(/^\d{4}$/, 'Enter the last 4 digits'), z.literal('')]).default(''),
});

export function vendorRoutes({ db, slots }: Deps): Router {
  const router = Router();

  router.get(
    '/vendors',
    route(async (req, res) => {
      const p = requirePermission(req, 'vendors.view');
      const { q, status } = parse(
        z.object({ q: z.string().trim().max(80).optional(), status: z.enum(['active', 'pending_review', 'blocked']).optional() }),
        req.query,
      );
      const { page, pageSize, limit, offset } = pageOf(req.query);
      const params: unknown[] = [p.org.id];
      const where = ['v.org_id = $1'];
      if (q) {
        params.push(`%${q.replace(/[\\%_]/g, (c) => `\\${c}`)}%`);
        where.push(`(v.name ILIKE $${params.length} OR v.category ILIKE $${params.length})`);
      }
      if (status) {
        params.push(status);
        where.push(`v.status = $${params.length}`);
      }
      const clause = where.join(' AND ');
      const total = await one<{ n: string }>(db, `SELECT count(*) AS n FROM vendors v WHERE ${clause}`, params);
      const rowParams = [...params];
      const visible = visibility(viewerOf(p), rowParams);
      rowParams.push(limit, offset);
      const rows = await many<Record<string, unknown> & { spend_cents: string }>(
        db,
        `SELECT v.id, v.name, v.category, v.status, v.risk_tier, v.payment_terms, v.created_at,
                coalesce((SELECT sum(r.amount_cents) FROM requests r
                           WHERE r.vendor_id = v.id AND r.org_id = v.org_id AND r.status IN ('approved','ordered','received')
                             AND ${visible}), 0) AS spend_cents
           FROM vendors v WHERE ${clause} ORDER BY v.name LIMIT $${rowParams.length - 1} OFFSET $${rowParams.length}`,
        rowParams,
      );
      res.json({
        page,
        pageSize,
        total: Number(total?.n ?? 0),
        vendors: rows.map((v) => ({ ...v, spend_cents: money(v.spend_cents) })),
      });
    }),
  );

  router.get(
    '/vendors/:id',
    route(async (req, res) => {
      const p = requirePermission(req, 'vendors.view');
      const id = parse(Id, req.params.id);
      const vendor = await one(
        db,
        `SELECT id, name, category, status, risk_tier, contact_name, contact_email, payment_terms, tax_id_last4, created_at
           FROM vendors WHERE id = $1 AND org_id = $2`,
        [id, p.org.id],
      );
      if (!vendor) throw notFound('Vendor');
      const recent = await slots['request.search'](db, {
        orgId: p.org.id,
        viewer: viewerOf(p),
        vendorId: id,
        sort: 'created',
        dir: 'desc',
        limit: 10,
        offset: 0,
      });
      res.json({
        vendor,
        requests: recent.rows.map((r) => ({
          id: r.id, number: r.number, title: r.title, status: r.status, amount_cents: money(r.amount_cents), created_at: r.created_at,
        })),
        requestCount: recent.total,
      });
    }),
  );

  router.post(
    '/vendors',
    route(async (req, res) => {
      const p = requirePermission(req, 'vendors.manage');
      const body = parse(VendorInput, req.body);
      const row = await one<{ id: string }>(
        db,
        `INSERT INTO vendors (org_id, name, category, status, risk_tier, contact_name, contact_email, payment_terms, tax_id_last4)
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) RETURNING id`,
        [p.org.id, body.name, body.category, body.status, body.risk_tier, body.contact_name, body.contact_email, body.payment_terms, body.tax_id_last4],
      );
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'vendor.created', targetType: 'vendor', targetId: row!.id });
      res.status(201).json({ id: row!.id });
    }),
  );

  router.patch(
    '/vendors/:id',
    route(async (req, res) => {
      const p = requirePermission(req, 'vendors.manage');
      const id = parse(Id, req.params.id);
      const body = parse(VendorInput.partial().strict(), req.body);
      const sets: string[] = [];
      const params: unknown[] = [];
      for (const [column, value] of Object.entries(body)) {
        if (value === undefined) continue;
        params.push(value);
        sets.push(`${column} = $${params.length}`);
      }
      if (!sets.length) {
        res.json({ ok: true });
        return;
      }
      params.push(id, p.org.id);
      const row = await one(db, `UPDATE vendors SET ${sets.join(', ')} WHERE id = $${params.length - 1} AND org_id = $${params.length} RETURNING id`, params);
      if (!row) throw notFound('Vendor');
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'vendor.updated', targetType: 'vendor', targetId: id, metadata: { fields: Object.keys(body) } });
      res.json({ ok: true });
    }),
  );

  return router;
}
