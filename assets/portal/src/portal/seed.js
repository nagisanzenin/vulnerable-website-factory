'use strict';

// Synthetic customers so staff pages have work to do. Same seed, same names and amounts.
const PEOPLE = ['Imani Okafor', 'Jonas Lindqvist', 'Mei Tanaka', 'Rafael Duarte', 'Sana Qureshi', 'Tobias Brenner'];
const FIRMS = ['Alder & Finch Joinery', 'Brackenridge Foods', 'Cobalt Survey Co', 'Delmar Textiles', 'Eastgate Optics', 'Fernhill Labs'];
const SUBJECTS = ['Statement totals look wrong', 'Add a second signatory', 'Payment reference missing', 'Card fee query'];

function generator(seed) {
  let state = 2166136261;
  for (const char of String(seed)) state = Math.imul(state ^ char.charCodeAt(0), 16777619) >>> 0;
  return (below) => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return Math.floor((state / 4294967296) * below);
  };
}

module.exports = function seedCustomers({ db, createOrg, createUser }, seed) {
  const pick = generator(seed);
  const rotate = pick(FIRMS.length);
  for (let i = 0; i < 3; i += 1) {
    const firm = FIRMS[(rotate + i) % FIRMS.length];
    const orgId = createOrg(db, firm);
    const userId = createUser(db, { orgId, email: 'owner' + (i + 1) + '@customer.example', name: PEOPLE[(rotate + i) % PEOPLE.length], role: 'owner' });
    db.prepare('INSERT INTO portal_users (user_id, verified) VALUES (?, 1)').run(userId);
    const balance = 2000000 + pick(8000000);
    const account = db.prepare('INSERT INTO accounts (org_id, name, number, kind, balance_cents) VALUES (?, ?, ?, ?, ?)')
      .run(orgId, 'Operating', '0421883' + String(2000 + i), 'checking', balance).lastInsertRowid;
    db.prepare('INSERT INTO ledger (org_id, account_id, booked_on, description, amount_cents) VALUES (?, ?, ?, ?, ?)')
      .run(orgId, account, '2026-01-02', 'Opening balance', balance);
    db.prepare('INSERT INTO settings (org_id, display_name, default_account_id) VALUES (?, ?, ?)').run(orgId, firm, account);
    const payee = db.prepare('INSERT INTO payees (org_id, name, bank, account_number) VALUES (?, ?, ?, ?)')
      .run(orgId, 'Quarry Lane Plant Hire', 'Northline Clearing', '88' + String(300000 + i)).lastInsertRowid;
    db.prepare('INSERT INTO verified_payees (payee_id) VALUES (?)').run(payee);
    db.prepare("INSERT INTO transfers (org_id, account_id, payee_id, amount_cents, memo, status, created_at) VALUES (?, ?, ?, ?, ?, 'awaiting approval', ?)")
      .run(orgId, account, payee, 1000000 + pick(900000), 'Plant hire deposit', '2026-03-1' + i + ' 10:0' + i);
    const caseId = db.prepare("INSERT INTO cases (org_id, subject, status, opened_at) VALUES (?, ?, ?, ?)")
      .run(orgId, SUBJECTS[(pick(SUBJECTS.length) + i) % SUBJECTS.length], i === 2 ? 'closed' : 'open', '2026-03-0' + (i + 2) + ' 09:15').lastInsertRowid;
    db.prepare('INSERT INTO messages (case_id, author, staff, body, at) VALUES (?, ?, 0, ?, ?)')
      .run(caseId, PEOPLE[(rotate + i) % PEOPLE.length], 'Could someone take a look when there is time?', '2026-03-0' + (i + 2) + ' 09:15');
  }
};
