import fs from 'fs';
import path from 'path';
import { SlotMap } from './types';

/** Slot id -> source file stem. Variants live next to the registry as `<stem>.<variant>.js`. */
export const SLOT_FILES: Record<keyof SlotMap, string> = {
  'request.read': 'request-read',
  'request.search': 'request-search',
  'member.update': 'member-update',
  'invite.accept': 'invite-accept',
  'approval.decide': 'approval-decide',
  'attachment.fetch': 'attachment-fetch',
  'password.reset': 'password-reset',
  'comment.render': 'comment-render',
};

/** Parse `LAB_SLOTS="request.read=vulnerable,approval.decide=secure"`. Unlisted slots are secure. */
export function parseSelection(raw: string | undefined): Map<string, string> {
  const selection = new Map<string, string>();
  for (const part of (raw ?? '').split(',')) {
    const item = part.trim();
    if (!item) continue;
    const parts = item.split('=').map((s) => s.trim());
    if (parts.length !== 2) throw new Error(`LAB_SLOTS has a malformed entry: ${item}`);
    const [slot, variant] = parts;
    if (!Object.hasOwn(SLOT_FILES, slot)) throw new Error(`LAB_SLOTS names an unknown slot: ${slot}`);
    if (!variant || !/^[a-z0-9_]+$/.test(variant)) throw new Error(`LAB_SLOTS has a bad variant for ${slot}`);
    selection.set(slot, variant);
  }
  return selection;
}

function load<K extends keyof SlotMap>(slot: K, selection: Map<string, string>): SlotMap[K] {
  const stem = SLOT_FILES[slot];
  // A pruned image keeps exactly one variant under the neutral name.
  const built = path.join(__dirname, `${stem}.js`);
  const file = fs.existsSync(built) ? built : path.join(__dirname, `${stem}.${selection.get(slot) ?? 'secure'}.js`);
  if (!fs.existsSync(file)) throw new Error(`slot ${slot} has no ${path.basename(file)}`);
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  return require(file).default as SlotMap[K];
}

export function loadSlots(raw = process.env.LAB_SLOTS): SlotMap {
  const selection = parseSelection(raw);
  const slots = {} as SlotMap;
  for (const slot of Object.keys(SLOT_FILES) as (keyof SlotMap)[]) {
    (slots as unknown as Record<string, unknown>)[slot] = load(slot, selection);
  }
  return slots;
}
