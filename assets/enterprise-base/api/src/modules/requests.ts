import crypto from 'crypto';
import fs from 'fs';
import path from 'path';
import { Router } from 'express';
import multer from 'multer';
import { z } from 'zod';
import { Deps } from '../deps';
import { many, one, Queryable, tx } from '../db/pool';
import { badRequest, conflict, forbidden, notFound, parse, route } from '../http/errors';
import { audit, Id, money, notify, pageOf, viewerOf } from '../http/support';
import { OrgPrincipal, requireOrg, requirePermission } from '../security/context';
import { RequestRow } from '../slots/types';

export const CATEGORIES = ['Software', 'Hardware', 'Professional services', 'Facilities', 'Marketing', 'Travel', 'Training', 'Logistics', 'Office supplies'] as const;
const STATUSES = ['draft', 'submitted', 'changes_requested', 'approved', 'rejected', 'ordered', 'received', 'cancelled'] as const;
const EDITABLE = new Set(['draft', 'changes_requested']);
const MAX_ATTACHMENTS_PER_REQUEST = 20;
const ALLOWED_TYPES: Record<string, string> = {
  'application/pdf': '.pdf',
  'image/png': '.png',
  'image/jpeg': '.jpg',
  'text/csv': '.csv',
  'text/plain': '.txt',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': '.xlsx',
};

const Line = z.object({
  description: z.string().trim().min(2).max(200),
  quantity: z.number().int().min(1).max(100_000),
  unit_cents: z.number().int().min(0).max(1_000_000_00),
});

const RequestInput = z.object({
  title: z.string().trim().min(4, 'Use at least 4 characters').max(140),
  description: z.string().trim().max(4000).default(''),
  category: z.enum(CATEGORIES),
  department_id: Id.optional(),
  vendor_id: Id.nullable().optional(),
  needed_by: z.string().date().nullable().optional(),
  confidential: z.boolean().default(false),
  lines: z.array(Line).min(1, 'Add at least one line item').max(50),
});

function serialize(r: RequestRow) {
  return { ...r, amount_cents: money(r.amount_cents) };
}

function total(lines: z.infer<typeof Line>[]): number {
  return lines.reduce((sum, l) => sum + l.quantity * l.unit_cents, 0);
}

export function requestRoutes({ db, config, slots }: Deps): Router {
  const router = Router();
  const upload = multer({
    storage: multer.memoryStorage(),
    limits: { fileSize: config.maxUploadBytes, files: 1, fields: 5 },
  });

  const read = (p: OrgPrincipal, id: string, q: Queryable = db) =>
    slots['request.read'](q, { orgId: p.org.id, viewer: viewerOf(p), requestId: id });

  async function resolveDepartment(p: OrgPrincipal, requested: string | undefined): Promise<{ id: string; restricted: boolean }> {
    const wide = p.permissions.has('requests.view_all');
    const departmentId = requested ?? p.membership.department_id;
    if (!departmentId) throw badRequest('Choose a department for this request.', { department_id: 'Required' });
    if (!wide && departmentId !== p.membership.department_id) {
      throw forbidden('You can only raise requests for your own department.');
    }
    const dept = await one<{ restricted: boolean }>(db, 'SELECT restricted FROM departments WHERE id = $1 AND org_id = $2', [departmentId, p.org.id]);
    if (!dept) throw badRequest('Choose a department from this workspace.', { department_id: 'Unknown department' });
    return { id: departmentId, restricted: dept.restricted };
  }

  async function checkVendor(p: OrgPrincipal, vendorId: string | null | undefined): Promise<void> {
    if (!vendorId) return;
    const vendor = await one<{ status: string }>(db, 'SELECT status FROM vendors WHERE id = $1 AND org_id = $2', [vendorId, p.org.id]);
    if (!vendor) throw badRequest('Choose a vendor from this workspace.', { vendor_id: 'Unknown vendor' });
    if (vendor.status === 'blocked') throw badRequest('This vendor is blocked. Choose another vendor.', { vendor_id: 'Blocked vendor' });
  }

  async function approversFor(orgId: string, confidential: boolean): Promise<string[]> {
    const roles = confidential ? ['owner', 'admin'] : ['owner', 'admin', 'approver'];
    const rows = await many<{ user_id: string }>(
      db,
      "SELECT user_id FROM memberships WHERE org_id = $1 AND status = 'active' AND role = ANY($2)",
      [orgId, roles],
    );
    return rows.map((r) => r.user_id);
  }

  router.get(
    '/requests',
    route(async (req, res) => {
      const p = requireOrg(req);
      const query = parse(
        z.object({
          q: z.string().trim().max(100).optional(),
          status: z.enum(STATUSES).optional(),
          department: Id.optional(),
          vendor: Id.optional(),
          mine: z.enum(['1', 'true']).optional(),
          sort: z.enum(['created', 'updated', 'amount', 'number', 'needed_by', 'title']).optional(),
          dir: z.enum(['asc', 'desc']).optional(),
        }),
        req.query,
      );
      const { page, pageSize, limit, offset } = pageOf(req.query);
      const result = await slots['request.search'](db, {
        orgId: p.org.id,
        viewer: viewerOf(p),
        q: query.q,
        status: query.status,
        departmentId: query.department,
        vendorId: query.vendor,
        mine: Boolean(query.mine),
        sort: query.sort,
        dir: query.dir,
        limit,
        offset,
      });
      res.json({ page, pageSize, total: result.total, requests: result.rows.map((r) => {
        const { description: _d, ...rest } = serialize(r);
        return rest;
      }) });
    }),
  );

  router.post(
    '/requests',
    route(async (req, res) => {
      const p = requirePermission(req, 'requests.create');
      const body = parse(RequestInput.extend({ submit: z.boolean().default(false) }), req.body);
      const department = await resolveDepartment(p, body.department_id);
      await checkVendor(p, body.vendor_id);
      const amount = total(body.lines);
      const confidential = body.confidential || department.restricted;
      const created = await tx(db, async (client) => {
        const seq = await one<{ request_seq: number }>(client, 'UPDATE orgs SET request_seq = request_seq + 1 WHERE id = $1 RETURNING request_seq', [p.org.id]);
        const row = await one<{ id: string; number: string }>(
          client,
          `INSERT INTO requests (org_id, number, title, description, requester_id, department_id, vendor_id, category,
                                 amount_cents, currency, needed_by, status, confidential, submitted_at)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, CASE WHEN $12 = 'submitted' THEN now() END)
           RETURNING id, number`,
          [
            p.org.id, `PR-${seq!.request_seq}`, body.title, body.description, p.user.id, department.id, body.vendor_id ?? null,
            body.category, amount, p.org.currency, body.needed_by ?? null, body.submit ? 'submitted' : 'draft', confidential,
          ],
        );
        for (const [index, line] of body.lines.entries()) {
          await client.query(
            'INSERT INTO request_lines (request_id, position, description, quantity, unit_cents) VALUES ($1, $2, $3, $4, $5)',
            [row!.id, index + 1, line.description, line.quantity, line.unit_cents],
          );
        }
        return row!;
      });
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: body.submit ? 'request.submitted' : 'request.created', targetType: 'request', targetId: created.id, metadata: { amount_cents: amount } });
      if (body.submit) {
        const approvers = (await approversFor(p.org.id, confidential)).filter((id) => id !== p.user.id);
        await notify(db, p.org.id, approvers, { title: `${created.number} needs approval`, body: body.title, link: `/requests/${created.id}` });
      }
      res.status(201).json(created);
    }),
  );

  router.get(
    '/requests/:id',
    route(async (req, res) => {
      const p = requireOrg(req);
      const request = await read(p, req.params.id);
      if (!request) throw notFound('Request');
      const [lines, approvals, comments, attachments, history] = await Promise.all([
        many(db, 'SELECT id, position, description, quantity, unit_cents FROM request_lines WHERE request_id = $1 ORDER BY position', [request.id]),
        many<{
          id: string;
          approver_id: string;
          decision: string;
          note: string;
          created_at: Date;
          approver_name: string;
          approver_title: string;
        }>(
          db,
          `SELECT a.id, a.approver_id, a.decision, a.note, a.created_at, u.name AS approver_name, u.title AS approver_title
             FROM approvals a JOIN users u ON u.id = a.approver_id WHERE a.request_id = $1 ORDER BY a.created_at`,
          [request.id],
        ),
        many<{ id: string; body: string; created_at: Date; author_name: string; author_id: string }>(
          db,
          `SELECT c.id, c.body, c.created_at, u.name AS author_name, u.id AS author_id
             FROM comments c JOIN users u ON u.id = c.author_id WHERE c.request_id = $1 ORDER BY c.created_at`,
          [request.id],
        ),
        many(
          db,
          `SELECT a.id, a.filename, a.content_type, a.size_bytes, a.created_at, u.name AS uploader_name
             FROM attachments a JOIN users u ON u.id = a.uploader_id WHERE a.request_id = $1 AND a.org_id = $2 ORDER BY a.created_at`,
          [request.id, p.org.id],
        ),
        many(
          db,
          `SELECT e.action, e.created_at, u.name AS actor_name FROM audit_events e LEFT JOIN users u ON u.id = e.actor_id
            WHERE e.org_id = $1 AND e.target_type = 'request' AND e.target_id = $2 ORDER BY e.created_at`,
          [p.org.id, request.id],
        ),
      ]);
      const mine = request.requester_id === p.user.id;
      const canWrite = p.kind !== 'api_key' || p.apiKeyScope === 'write';
      const approvalsHave = approvals.filter((a) => a.decision === 'approved').length;
      const alreadyApproved = approvals.some((a) => a.decision === 'approved' && a.approver_id === p.user.id);
      const canApproveConfidential = !request.confidential || ['owner', 'admin'].includes(p.membership.role);
      const canApprove =
        canWrite &&
        p.permissions.has('requests.approve') &&
        request.status === 'submitted' &&
        !mine &&
        !alreadyApproved &&
        canApproveConfidential &&
        (p.membership.role === 'owner' || BigInt(request.amount_cents) <= BigInt(p.membership.approval_limit_cents));
      res.json({
        request: serialize(request),
        lines: (lines as { unit_cents: string }[]).map((l) => ({ ...l, unit_cents: money(l.unit_cents) })),
        approvals,
        approvalsNeeded: BigInt(request.amount_cents) >= BigInt(p.org.dual_approval_cents) ? 2 : 1,
        approvalsHave,
        comments: comments.map((c) => ({ ...c, html: slots['comment.render'](c.body) })),
        attachments,
        history,
        can: {
          edit: canWrite && mine && EDITABLE.has(request.status),
          submit: canWrite && mine && EDITABLE.has(request.status),
          cancel: canWrite && (mine || p.permissions.has('settings.manage')) && ['draft', 'submitted', 'changes_requested'].includes(request.status),
          decide: canApprove,
          fulfil: canWrite && p.permissions.has('settings.manage') && ['approved', 'ordered'].includes(request.status),
          comment: canWrite,
          attach: canWrite && (mine || p.permissions.has('requests.approve')),
        },
      });
    }),
  );

  router.patch(
    '/requests/:id',
    route(async (req, res) => {
      const p = requireOrg(req);
      const request = await read(p, req.params.id);
      if (!request) throw notFound('Request');
      if (request.requester_id !== p.user.id) throw forbidden('Only the requester can edit this request.');
      if (!EDITABLE.has(request.status)) throw conflict('Only drafts and requests with changes requested can be edited.');
      const body = parse(RequestInput, req.body);
      const department = await resolveDepartment(p, body.department_id);
      await checkVendor(p, body.vendor_id);
      await tx(db, async (client) => {
        const locked = await one<{ status: string; department_id: string }>(
          client,
          'SELECT status, department_id FROM requests WHERE id = $1 AND org_id = $2 FOR UPDATE',
          [request.id, p.org.id],
        );
        if (!locked) throw notFound('Request');
        if (!EDITABLE.has(locked.status)) {
          throw conflict('Only drafts and requests with changes requested can be edited.');
        }
        const updated = await one<{ id: string }>(
          client,
          `UPDATE requests SET title = $1, description = $2, category = $3, department_id = $4, vendor_id = $5, needed_by = $6,
                  confidential = $7, amount_cents = $8, updated_at = now()
            WHERE id = $9 AND org_id = $10 AND status IN ('draft', 'changes_requested') RETURNING id`,
          [body.title, body.description, body.category, department.id, body.vendor_id ?? null, body.needed_by ?? null, body.confidential || department.restricted, total(body.lines), request.id, p.org.id],
        );
        if (!updated) throw conflict('Only drafts and requests with changes requested can be edited.');
        await client.query('DELETE FROM request_lines WHERE request_id = $1', [request.id]);
        for (const [index, line] of body.lines.entries()) {
          await client.query(
            'INSERT INTO request_lines (request_id, position, description, quantity, unit_cents) VALUES ($1, $2, $3, $4, $5)',
            [request.id, index + 1, line.description, line.quantity, line.unit_cents],
          );
        }
      });
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'request.updated', targetType: 'request', targetId: request.id });
      res.json({ ok: true });
    }),
  );

  router.post(
    '/requests/:id/submit',
    route(async (req, res) => {
      const p = requireOrg(req);
      const request = await read(p, req.params.id);
      if (!request) throw notFound('Request');
      if (request.requester_id !== p.user.id) throw forbidden('Only the requester can submit this request.');
      const row = await tx(db, async (client) => {
        const updated = await one<{ id: string }>(
          client,
          `UPDATE requests SET status = 'submitted', submitted_at = now(), updated_at = now()
            WHERE id = $1 AND org_id = $2 AND status IN ('draft', 'changes_requested') RETURNING id`,
          [request.id, p.org.id],
        );
        if (!updated) return null;
        await client.query('DELETE FROM approvals WHERE request_id = $1', [request.id]);
        return updated;
      });
      if (!row) throw conflict('This request has already been submitted.');
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'request.submitted', targetType: 'request', targetId: request.id });
      const approvers = (await approversFor(p.org.id, request.confidential)).filter((id) => id !== p.user.id);
      await notify(db, p.org.id, approvers, { title: `${request.number} needs approval`, body: request.title, link: `/requests/${request.id}` });
      res.json({ ok: true });
    }),
  );

  router.post(
    '/requests/:id/cancel',
    route(async (req, res) => {
      const p = requireOrg(req);
      const request = await read(p, req.params.id);
      if (!request) throw notFound('Request');
      if (request.requester_id !== p.user.id && !p.permissions.has('settings.manage')) throw forbidden();
      const row = await one(
        db,
        `UPDATE requests SET status = 'cancelled', updated_at = now()
          WHERE id = $1 AND org_id = $2 AND status IN ('draft', 'submitted', 'changes_requested') RETURNING id`,
        [request.id, p.org.id],
      );
      if (!row) throw conflict('This request can no longer be cancelled.');
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'request.cancelled', targetType: 'request', targetId: request.id });
      res.json({ ok: true });
    }),
  );

  router.post(
    '/requests/:id/decision',
    route(async (req, res) => {
      const p = requirePermission(req, 'requests.approve');
      const body = parse(
        z.object({ decision: z.enum(['approved', 'rejected', 'changes_requested']), note: z.string().trim().max(1000).default('') }),
        req.body,
      );
      if (body.decision !== 'approved' && body.note.length < 3) {
        throw badRequest('Add a short note so the requester knows what to change.', { note: 'Required' });
      }
      const visible = await read(p, req.params.id);
      if (!visible) throw notFound('Request');
      const result = await tx(db, (client) =>
        slots['approval.decide'](client, {
          orgId: p.org.id,
          requestId: visible.id,
          approver: {
            userId: p.user.id,
            role: p.membership.role,
            limitCents: BigInt(p.membership.approval_limit_cents),
            departmentId: p.membership.department_id,
          },
          decision: body.decision,
          note: body.note,
        }),
      );
      await audit(db, req, {
        orgId: p.org.id,
        actorId: p.user.id,
        action: `request.${body.decision}`,
        targetType: 'request',
        targetId: visible.id,
        metadata: body.note ? { status: result.status, note: body.note } : { status: result.status },
      });
      const labels = { approved: 'approved', rejected: 'rejected', changes_requested: 'sent back for changes' } as const;
      if (result.status !== 'submitted') {
        await notify(db, p.org.id, [visible.requester_id], {
          title: `${visible.number} was ${labels[body.decision]}`,
          body: body.note || visible.title,
          link: `/requests/${visible.id}`,
        });
      }
      res.json(result);
    }),
  );

  router.post(
    '/requests/:id/fulfilment',
    route(async (req, res) => {
      const p = requirePermission(req, 'settings.manage');
      const { step } = parse(z.object({ step: z.enum(['ordered', 'received']) }), req.body);
      const request = await read(p, req.params.id);
      if (!request) throw notFound('Request');
      const from = step === 'ordered' ? 'approved' : 'ordered';
      const row = await one(
        db,
        'UPDATE requests SET status = $1, updated_at = now() WHERE id = $2 AND org_id = $3 AND status = $4 RETURNING id',
        [step, request.id, p.org.id, from],
      );
      if (!row) throw conflict(`Only ${from} requests can be marked ${step}.`);
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: `request.${step}`, targetType: 'request', targetId: request.id });
      res.json({ ok: true });
    }),
  );

  router.post(
    '/requests/:id/comments',
    route(async (req, res) => {
      const p = requireOrg(req);
      const { body } = parse(z.object({ body: z.string().trim().min(1, 'Write a comment').max(4000) }), req.body);
      const request = await read(p, req.params.id);
      if (!request) throw notFound('Request');
      const row = await one<{ id: string }>(
        db,
        'INSERT INTO comments (request_id, author_id, body) VALUES ($1, $2, $3) RETURNING id',
        [request.id, p.user.id, body],
      );
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'request.commented', targetType: 'request', targetId: request.id });
      if (request.requester_id !== p.user.id) {
        await notify(db, p.org.id, [request.requester_id], {
          title: `${p.user.name} commented on ${request.number}`,
          body: body.slice(0, 140),
          link: `/requests/${request.id}`,
        });
      }
      res.status(201).json({ id: row!.id, html: slots['comment.render'](body) });
    }),
  );

  router.post(
    '/requests/:id/attachments',
    route(async (req, _res, next) => {
      const p = requireOrg(req);
      const request = await read(p, req.params.id);
      if (!request) throw notFound('Request');
      if (request.requester_id !== p.user.id && !p.permissions.has('requests.approve')) throw forbidden();
      const count = await one<{ n: string }>(
        db,
        'SELECT count(*) AS n FROM attachments WHERE request_id = $1 AND org_id = $2',
        [request.id, p.org.id],
      );
      if (Number(count?.n ?? 0) >= MAX_ATTACHMENTS_PER_REQUEST) {
        throw badRequest(`A request can have at most ${MAX_ATTACHMENTS_PER_REQUEST} attachments.`);
      }
      next();
    }),
    upload.single('file'),
    route(async (req, res) => {
      const p = requireOrg(req);
      const request = await read(p, req.params.id);
      if (!request) throw notFound('Request');
      if (request.requester_id !== p.user.id && !p.permissions.has('requests.approve')) throw forbidden();
      const file = req.file;
      if (!file) throw badRequest('Choose a file to upload.', { file: 'Required' });
      const extension = ALLOWED_TYPES[file.mimetype];
      if (!extension || path.extname(file.originalname).toLowerCase().replace('.jpeg', '.jpg') !== extension) {
        throw badRequest('Upload a PDF, PNG, JPEG, CSV, TXT or XLSX file.', { file: 'Unsupported file type' });
      }
      const filename = path.basename(file.originalname).replace(/[^\w.\- ()]/g, '_').slice(0, 120);
      const storageKey = crypto.randomBytes(16).toString('hex');
      const filePath = path.join(config.uploadDir, storageKey);
      await fs.promises.mkdir(config.uploadDir, { recursive: true });
      await fs.promises.writeFile(filePath, file.buffer, { flag: 'wx', mode: 0o600 });
      let row: { id: string } | null;
      try {
        row = await tx(db, async (client) => {
          await client.query('SELECT id FROM requests WHERE id = $1 AND org_id = $2 FOR UPDATE', [request.id, p.org.id]);
          const count = await one<{ n: string }>(
            client,
            'SELECT count(*) AS n FROM attachments WHERE request_id = $1 AND org_id = $2',
            [request.id, p.org.id],
          );
          if (Number(count?.n ?? 0) >= MAX_ATTACHMENTS_PER_REQUEST) {
            throw badRequest(`A request can have at most ${MAX_ATTACHMENTS_PER_REQUEST} attachments.`);
          }
          return one<{ id: string }>(
            client,
            `INSERT INTO attachments (org_id, request_id, uploader_id, filename, content_type, size_bytes, storage_key)
             VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id`,
            [p.org.id, request.id, p.user.id, filename, file.mimetype, file.size, storageKey],
          );
        });
      } catch (error) {
        await fs.promises.unlink(filePath).catch(() => undefined);
        throw error;
      }
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'request.attachment_added', targetType: 'request', targetId: request.id, metadata: { filename } });
      res.status(201).json({ id: row!.id, filename });
    }),
  );

  router.get(
    '/attachments/:id/download',
    route(async (req, res) => {
      const p = requireOrg(req);
      const found = await slots['attachment.fetch'](db, {
        orgId: p.org.id,
        viewer: viewerOf(p),
        attachmentId: req.params.id,
        uploadDir: config.uploadDir,
      });
      if (!found) throw notFound('Attachment');
      res.setHeader('Content-Type', found.row.content_type);
      res.setHeader('Content-Disposition', `attachment; filename="${found.row.filename.replace(/["\\]/g, '_')}"`);
      res.setHeader('Cache-Control', 'private, no-store');
      res.sendFile(found.path, (error) => {
        if (error && !res.headersSent) res.status(404).json({ error: { code: 'not_found', message: 'Attachment not found.' } });
      });
    }),
  );

  router.get(
    '/approvals/queue',
    route(async (req, res) => {
      const p = requirePermission(req, 'requests.approve');
      const result = await slots['request.search'](db, {
        orgId: p.org.id,
        viewer: viewerOf(p),
        status: 'submitted',
        sort: 'created',
        dir: 'asc',
        limit: 100,
        offset: 0,
      });
      const decided = await many<{ request_id: string }>(
        db,
        "SELECT request_id FROM approvals WHERE approver_id = $1 AND decision = 'approved'",
        [p.user.id],
      );
      const done = new Set(decided.map((d) => d.request_id));
      const limit = BigInt(p.membership.approval_limit_cents);
      const rows = result.rows
        .filter((r) => r.requester_id !== p.user.id && !done.has(r.id))
        .map((r) => ({
          ...serialize(r),
          description: undefined,
          within_limit: p.membership.role === 'owner' || BigInt(r.amount_cents) <= limit,
          needs_two: BigInt(r.amount_cents) >= BigInt(p.org.dual_approval_cents),
        }));
      res.json({ requests: rows, limit_cents: money(p.membership.approval_limit_cents) });
    }),
  );

  router.get('/meta/categories', (_req, res) => {
    res.json({ categories: CATEGORIES });
  });

  return router;
}
