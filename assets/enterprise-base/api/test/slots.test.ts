import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { describe, it } from 'node:test';
import render from '../src/slots/comment-render.secure';
import { loadSlots, parseSelection, SLOT_FILES } from '../src/slots';

describe('LAB_SLOTS selection', () => {
  it('defaults every slot to secure', () => {
    assert.equal(parseSelection('').size, 0);
    assert.equal(Object.keys(loadSlots('')).length, Object.keys(SLOT_FILES).length);
  });

  it('parses slot=variant pairs', () => {
    assert.deepEqual([...parseSelection(' request.read=secure , comment.render=secure ')], [
      ['request.read', 'secure'],
      ['comment.render', 'secure'],
    ]);
  });

  it('rejects unknown slots and unsafe variant names', () => {
    assert.throws(() => parseSelection('request.delete=secure'), /unknown slot/);
    assert.throws(() => parseSelection('toString=secure'), /unknown slot/);
    assert.throws(() => parseSelection('request.read=secure=extra'), /malformed/);
    assert.throws(() => parseSelection('request.read=../../etc'), /bad variant/);
    assert.throws(() => parseSelection('request.read='), /bad variant/);
  });

  it('fails loudly when a variant file is missing', () => {
    assert.throws(() => loadSlots('request.read=nonexistent'), /has no request-read\.nonexistent\.js/);
  });

  it('ships a secure twin for every slot', () => {
    const dir = path.join(__dirname, '..', 'src', 'slots');
    for (const stem of Object.values(SLOT_FILES)) {
      assert.ok(fs.existsSync(path.join(dir, `${stem}.secure.js`)), stem);
    }
  });

  it('prunes a build to one neutral file per slot', () => {
    const src = path.join(__dirname, '..', 'src', 'slots');
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'slots-'));
    try {
      for (const file of fs.readdirSync(src)) fs.copyFileSync(path.join(src, file), path.join(dir, file));
      fs.writeFileSync(path.join(dir, 'request-read.alt.js'), '// alt\nexports.default = () => null;\n');
      const script = path.join(__dirname, '..', '..', '..', 'scripts', 'select-slots.cjs');
      execFileSync(process.execPath, [script, 'request.read=alt', dir], { stdio: 'pipe' });
      const left = fs.readdirSync(dir);
      for (const stem of Object.values(SLOT_FILES)) {
        assert.deepEqual(left.filter((f) => f.startsWith(`${stem}.`)), [`${stem}.js`], stem);
      }
      assert.match(fs.readFileSync(path.join(dir, 'request-read.js'), 'utf8'), /^\/\/ alt/);
      assert.throws(() => execFileSync(process.execPath, [script, 'request.read=missing', dir], { stdio: 'pipe' }));
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it('pruned slot files contain no tell-tale comments', () => {
    const src = path.join(__dirname, '..', 'src', 'slots');
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'slots-clean-'));
    try {
      for (const file of fs.readdirSync(src)) fs.copyFileSync(path.join(src, file), path.join(dir, file));
      const script = path.join(__dirname, '..', '..', '..', 'scripts', 'select-slots.cjs');
      execFileSync(process.execPath, [script, 'invite.accept=unbound_email,attachment.fetch=any_member', dir], { stdio: 'pipe' });
      for (const file of fs.readdirSync(dir)) {
        if (!file.endsWith('.js')) continue;
        const text = fs.readFileSync(path.join(dir, file), 'utf8');
        const comments = text.match(/\/\/[^\n]*|\/\*[\s\S]*?\*\//g) ?? [];
        for (const comment of comments) {
          assert.doesNotMatch(comment, /Vulnerable variant|LAB_SLOTS|exploit/i, `${file}: ${comment}`);
        }
        assert.doesNotMatch(text, /Vulnerable variant/i, file);
      }
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });
});

describe('secure comment renderer', () => {
  it('escapes markup and keeps the small markdown set', () => {
    const html = render('<b>hi</b> **bold** _it_ `code` @dana.lee [spec](https://example.com/x?a=1&b=2)');
    assert.match(html, /&lt;b&gt;hi&lt;\/b&gt;/);
    assert.match(html, /<strong>bold<\/strong>/);
    assert.match(html, /<em>it<\/em>/);
    assert.match(html, /<code>code<\/code>/);
    assert.match(html, /class="mention"/);
    assert.match(html, /rel="noopener noreferrer nofollow"/);
  });

  it('never emits a script-capable link', () => {
    for (const input of ['[x](javascript:alert(1))', '[x](data:text/html,1)', '[x](" onmouseover="alert(1))', 'javascript:alert(1)']) {
      assert.doesNotMatch(render(input), /href="(?!https?:)/i, input);
      assert.doesNotMatch(render(input), /onmouseover="/i, input);
    }
  });

  it('preserves markdown-like tokens inside link URLs and inline code', () => {
    const html = render('[doc](https://example.com/**a**/`b`) `**raw**`');
    assert.match(html, /href="https:\/\/example\.com\/\*\*a\*\*\/`b`"/);
    assert.match(html, /<code>\*\*raw\*\*<\/code>/);
  });
});
