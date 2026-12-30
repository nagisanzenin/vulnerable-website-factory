'use strict';

// Roles and permissions. Every portal route names one permission; which roles hold it comes from the
// industry's configuration and is resolved once, when the routes are registered.
const catalogue = require('./catalogue.json');

const NAME = /^[a-z][a-z_]{0,31}$/;
const RESERVED = ['public', 'constructor', 'prototype'];

function createPolicy(roles, extra = {}) {
  const fail = (message) => { throw new Error('access policy: ' + message); };
  const allowed = {
    customer: new Set([...catalogue.permissions.customer, ...(extra.customer || [])]),
    staff: new Set([...catalogue.permissions.staff, ...(extra.staff || [])]),
  };
  const known = new Set([catalogue.implicit.all, catalogue.implicit.customer, ...allowed.customer, ...allowed.staff]);
  const byName = new Map();

  if (!Array.isArray(roles)) fail('roles must be a list');
  for (const role of roles) {
    const { name, label, kind, permissions } = role || {};
    if (typeof name !== 'string' || !NAME.test(name) || RESERVED.includes(name)) fail('invalid role name ' + JSON.stringify(name));
    if (byName.has(name)) fail('role ' + name + ' is declared twice');
    if (typeof label !== 'string' || !label) fail(name + ' needs a label');
    if (kind !== 'customer' && kind !== 'staff') fail(name + ' must be of kind customer or staff');
    if (!Array.isArray(permissions)) fail(name + ' needs a permissions list');
    for (const permission of permissions) {
      if (allowed[kind].has(permission)) continue;
      if (kind === 'customer' && allowed.staff.has(permission)) fail(name + ' is a customer and cannot hold the staff permission ' + permission);
      fail(name + ' has an unknown permission ' + permission);
    }
    const held = [catalogue.implicit.all, ...(kind === 'customer' ? [catalogue.implicit.customer] : []), ...permissions];
    byName.set(name, { name, label, kind, held: new Set(held) });
  }
  // Self-registration in the chassis creates this role, so it is the one customer role.
  const customers = [...byName.values()].filter((role) => role.kind === 'customer');
  if (customers.length !== 1 || customers[0].name !== catalogue.customer_role) {
    fail('there must be exactly one customer role, named ' + catalogue.customer_role);
  }

  const rolesWith = (permission) => {
    if (!known.has(permission)) fail('unknown permission ' + permission);
    return [...byName.values()].filter((role) => role.held.has(permission)).map((role) => role.name);
  };
  for (const permission of catalogue.required_permissions) {
    if (!rolesWith(permission).length) fail('a staff role must hold ' + permission);
  }

  const kindOf = (name) => (byName.has(name) ? byName.get(name).kind : '');
  return {
    can: (name, permission) => byName.has(name) && byName.get(name).held.has(permission),
    rolesWith,
    isCustomer: (name) => kindOf(name) === 'customer',
    isStaff: (name) => kindOf(name) === 'staff',
    staffRoles: () => [...byName.values()].filter((role) => role.kind === 'staff').map((role) => role.name),
    label: (name) => (byName.has(name) ? byName.get(name).label : ''),
  };
}

module.exports = { createPolicy };
