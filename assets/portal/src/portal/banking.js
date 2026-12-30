'use strict';

// The banking industry: its navigation, tables, customer records and business routes. Who may do what
// is declared in access.json, which composition writes from a specification.
const workflows = require('./workflows');
const staff = require('./staff');
const seedCustomers = require('./seed');
const access = require('./access.json');
const catalogue = require('./catalogue.json');

const SEED = '{{seed}}';
const CUSTOMER_NAV = [
  ['Banking', [['/overview', 'Overview'], ['/accounts', 'Accounts'], ['/statements', 'Statements'], ['/reports', 'Reports']]],
  ['Payments', [['/transfers', 'Transfers'], ['/payees', 'Payees'], ['/verification', 'Payee verification']]],
  ['Workspace', [['/activity', 'Activity'], ['/notifications', 'Notifications'], ['/support', 'Support'],
    ['/onboarding', 'Getting started'], ['/settings', 'Settings']]],
];
const STAFF_NAV = [
  ['Administration', [['users.manage', '/admin/users', 'Users'], ['audit.read', '/admin/audit', 'Audit log']]],
  ['Operations', [['queue.read', '/staff', 'Approval queue'], ['customers.read', '/staff/customers', 'Customers'],
    ['support.read', '/staff/support', 'Support cases']]],
];

// Staff see the pages their permissions open; no role is named here.
function navigation(role) {
  if (role.kind === 'customer') return CUSTOMER_NAV;
  return STAFF_NAV.map(([title, items]) => [title, items
    .filter(([permission]) => role.permissions.includes(permission)).map(([, href, label]) => [href, label])])
    .filter(([, items]) => items.length);
}

// Customer balances always equal the sum of their ledger.
function reconcile(db, orgId) {
  if (db.prepare('SELECT 1 FROM reconciled WHERE org_id = ?').get(orgId)) return;
  const accounts = db.prepare('SELECT id, balance_cents FROM accounts WHERE org_id = ?').all(orgId);
  if (!accounts.length) return;
  for (const account of accounts) {
    const sum = db.prepare('SELECT COALESCE(SUM(amount_cents), 0) AS n FROM ledger WHERE account_id = ?').get(account.id).n;
    db.prepare('INSERT INTO ledger (org_id, account_id, booked_on, description, amount_cents) VALUES (?, ?, ?, ?, ?)')
      .run(orgId, account.id, '2025-12-31', 'Opening balance', account.balance_cents - sum);
  }
  db.prepare('INSERT INTO reconciled (org_id) VALUES (?)').run(orgId);
}

module.exports = {
  organisation: access.organisation,
  roles: access.roles,
  permissions: { staff: catalogue.banking.permissions },
  staffAccounts: access.staffAccounts,
  nav: Object.fromEntries(access.roles.map((role) => [role.name, navigation(role)])),
  schema: `
    CREATE TABLE frozen (org_id INTEGER PRIMARY KEY, reason TEXT NOT NULL, at TEXT NOT NULL);
    CREATE TABLE verified_payees (payee_id INTEGER PRIMARY KEY);
    CREATE TABLE reconciled (org_id INTEGER PRIMARY KEY);
  `,
  seed: (tools) => seedCustomers(tools, SEED),
  onCustomer: reconcile,
  emailReason: 'Required before a transfer of $10,000 or more.',
  supportNotice(db, orgId) {
    const frozen = db.prepare('SELECT reason FROM frozen WHERE org_id = ?').get(orgId);
    return frozen ? 'Payments are frozen: ' + frozen.reason : '';
  },
  routes(shared) {
    workflows(shared);
    staff({ ...shared, barChart: require('../chart').barChart });
  },
};
