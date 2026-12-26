#!/usr/bin/env node
'use strict';

// Build-time: keep one variant per slot under a neutral <slot>.js name and delete the rest, so
// the other variant never reaches an image layer. A slot without the requested variant keeps its
// secure twin. Usage: select-variant.js <slot-dir> <variant>
const fs = require('fs');
const path = require('path');

const [dir, variant] = process.argv.slice(2);
if (!dir || !variant || !/^[a-z][a-z0-9_]*$/.test(variant)) {
  console.error('usage: select-variant.js <slot-dir> <variant>');
  process.exit(2);
}

let stat;
try {
  stat = fs.statSync(dir);
} catch (_) {
  console.error(`slot directory not found: ${dir}`);
  process.exit(1);
}
if (!stat.isDirectory()) {
  console.error(`not a directory: ${dir}`);
  process.exit(1);
}

const SLOT_FILE = /^([a-z0-9][a-z0-9_-]*)\.([a-z][a-z0-9_]*)\.js$/;
const BUILT_FILE = /^([a-z0-9][a-z0-9_-]*)\.js$/;
const slots = new Map();
for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
  if (!entry.isFile()) {
    console.error(`unexpected non-file entry in ${dir}: ${entry.name}`);
    process.exit(1);
  }
  const m = SLOT_FILE.exec(entry.name);
  if (!m) {
    console.error(`unrecognized file in ${dir}: ${entry.name}`);
    process.exit(1);
  }
  if (!slots.has(m[1])) slots.set(m[1], new Set());
  slots.get(m[1]).add(m[2]);
}

if (slots.size === 0) {
  console.error(`no slot files found in ${dir}`);
  process.exit(1);
}

let chosen = 0;
for (const [name, variants] of slots) {
  const pick = variants.has(variant) ? variant : 'secure';
  if (!variants.has(pick)) {
    console.error(`slot ${name}: no ${variant} or secure variant`);
    process.exit(1);
  }
  fs.renameSync(path.join(dir, `${name}.${pick}.js`), path.join(dir, `${name}.js`));
  for (const v of variants) {
    if (v !== pick) fs.rmSync(path.join(dir, `${name}.${v}.js`), { force: true });
  }
  if (pick === variant) chosen += 1;
}

if (variant !== 'secure' && !chosen) {
  console.error(`no slot has a ${variant} variant`);
  process.exit(1);
}

const leftover = fs.readdirSync(dir).filter((f) => !BUILT_FILE.test(f));
if (leftover.length > 0) {
  console.error(`leftover files in ${dir}: ${leftover.join(', ')}`);
  process.exit(1);
}

console.log(`slots: ${[...slots.keys()].join(', ')} (${variant})`);
