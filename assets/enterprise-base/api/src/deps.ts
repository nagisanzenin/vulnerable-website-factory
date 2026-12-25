import { Pool } from 'pg';
import { Config } from './config';
import { SlotMap } from './slots/types';

export interface Deps {
  db: Pool;
  config: Config;
  slots: SlotMap;
}
