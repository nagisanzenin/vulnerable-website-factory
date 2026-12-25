import { one } from '../db/pool';
import { REQUEST_COLUMNS, REQUEST_FROM } from './shared';
import { RequestRead, RequestRow } from './types';

const requestRead: RequestRead = async (db, { orgId, requestId }) => {
  if (!/^\d{1,18}$/.test(requestId)) return null;
  return one<RequestRow>(
    db,
    `SELECT ${REQUEST_COLUMNS} ${REQUEST_FROM} WHERE r.id = $1 AND r.org_id = $2`,
    [requestId, orgId],
  );
};

export default requestRead;
