'use strict';

const fs = require('fs');
const path = require('path');

const PROFILED_FILE = /^([a-z0-9][a-z0-9_-]*)\.([a-z][a-z0-9_]*)\.js$/;
const MODULE_FILE = /^([a-z0-9][a-z0-9_-]*)\.js$/;

function camel(name) {
  return name.replace(/[-_]([a-z0-9])/g, (_, c) => c.toUpperCase());
}

// Loads feature modules from dir, keyed by camelCased module name.
function loadSlots(dir) {
  const out = {};
  if (!fs.existsSync(dir)) return out;
  const profile = process.env.LAB_VARIANT || 'secure';
  if (!/^[a-z][a-z0-9_]*$/.test(profile)) {
    throw new Error(`invalid LAB_VARIANT ${JSON.stringify(profile)}`);
  }
  const names = new Set();
  for (const file of fs.readdirSync(dir)) {
    const m = PROFILED_FILE.exec(file) || MODULE_FILE.exec(file);
    if (m) names.add(m[1]);
  }
  for (const name of names) {
    const candidates = [`${name}.js`, `${name}.${profile}.js`, `${name}.secure.js`];
    const file = candidates.find((f) => fs.existsSync(path.join(dir, f)));
    if (!file) throw new Error(`missing module for ${name}`);
    out[camel(name)] = require(path.join(dir, file));
  }
  return out;
}

module.exports = { loadSlots, camel };
