#!/usr/bin/env node
// Build-time slot selection: keep exactly one compiled variant per slot under its neutral
// name (`<stem>.js`) and delete every other variant, so the shipped image carries no
// trace of which variants exist or which one was chosen.
'use strict';

const fs = require('fs');
const path = require('path');

const slotsDir = path.resolve(process.argv[3] || 'dist/api/src/slots');
const { SLOT_FILES, parseSelection } = require(path.join(slotsDir, 'index.js'));
const selection = parseSelection(process.argv[2] ?? process.env.LAB_SLOTS);

for (const [slot, stem] of Object.entries(SLOT_FILES)) {
  const variant = selection.get(slot) ?? 'secure';
  const chosen = path.join(slotsDir, `${stem}.${variant}.js`);
  if (!fs.existsSync(chosen)) {
    console.error(`slot ${slot} has no variant "${variant}"`);
    process.exit(1);
  }
  fs.copyFileSync(chosen, path.join(slotsDir, `${stem}.js`));
  for (const file of fs.readdirSync(slotsDir)) {
    if (file.startsWith(`${stem}.`) && file !== `${stem}.js`) fs.rmSync(path.join(slotsDir, file));
  }
}
console.log(`selected ${Object.keys(SLOT_FILES).length} slots`);
