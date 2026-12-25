import { one } from '../db/pool';
import { REQUEST_COLUMNS, REQUEST_FROM, visibility } from './shared';
import { RequestRead, RequestRow } from './types';

const requestRead: RequestRead = async (db, { orgId, viewer, requestId }) => {
  if (!/^\d{1,18}$/.test(requestId)) return null;
  const params: unknown[] = [requestId, orgId];
  const visible = visibility(viewer, params);
  return one<RequestRow>(
    db,
    `SELECT ${REQUEST_COLUMNS} ${REQUEST_FROM} WHERE r.id = $1 AND r.org_id = $2 AND ${visible}`,
    params,
  );
};

export default requestRead;
