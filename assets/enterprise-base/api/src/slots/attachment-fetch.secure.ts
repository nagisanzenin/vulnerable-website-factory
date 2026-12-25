import path from 'path';
import { one } from '../db/pool';
import { visibility } from './shared';
import { AttachmentFetch, AttachmentRow } from './types';

const STORAGE_KEY = /^[a-f0-9]{32}$/;

const attachmentFetch: AttachmentFetch = async (db, { orgId, viewer, attachmentId, uploadDir }) => {
  if (!/^\d{1,18}$/.test(attachmentId)) return null;
  const params: unknown[] = [attachmentId, orgId];
  const visible = visibility(viewer, params);
  const row = await one<AttachmentRow>(
    db,
    `SELECT a.id, a.request_id, a.filename, a.content_type, a.size_bytes, a.storage_key
       FROM attachments a JOIN requests r ON r.id = a.request_id AND r.org_id = a.org_id
      WHERE a.id = $1 AND a.org_id = $2 AND ${visible}`,
    params,
  );
  if (!row || !STORAGE_KEY.test(row.storage_key)) return null;
  const root = path.resolve(uploadDir);
  const file = path.resolve(root, row.storage_key);
  if (path.dirname(file) !== root) return null;
  return { row, path: file };
};

export default attachmentFetch;
