import { one } from '../db/pool';
import { sha256 } from '../security/crypto';
import { PasswordReset } from './types';

const passwordReset: PasswordReset = async (db, { token, passwordHash }) => {
  const reset = await one<{ user_id: string }>(
    db,
    `UPDATE password_resets SET used_at = now()
      WHERE token_hash = $1 AND used_at IS NULL AND expires_at > now()
      RETURNING user_id`,
    [sha256(token)],
  );
  if (!reset) return null;
  await db.query('UPDATE users SET password_hash = $1 WHERE id = $2', [passwordHash, reset.user_id]);
  await db.query('UPDATE password_resets SET used_at = now() WHERE user_id = $1 AND used_at IS NULL', [reset.user_id]);
  await db.query('DELETE FROM sessions WHERE user_id = $1', [reset.user_id]);
  return { userId: reset.user_id };
};

export default passwordReset;
