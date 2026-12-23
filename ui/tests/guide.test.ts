// P1 Script guide formatting rules: safe text-only inline bold/italic/code spans,
// nested sub-bullets, heading inline parts, and side-effect-free import of parseGuide.
import { execFileSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { describe, expect, it } from 'vitest';
import { parseGuide } from '../scripts/build-guide.mjs';

const testsDir = dirname(fileURLToPath(import.meta.url));
const uiRoot = resolve(testsDir, '..');
const scriptFormatPath = resolve(uiRoot, '..', 'docs', 'script-format.md');
const buildGuideScriptPath = join(uiRoot, 'scripts', 'build-guide.mjs');
const scriptFormatMd = readFileSync(scriptFormatPath, 'utf8');

describe('P1: build-guide parseGuide formatting and import safety', () => {
  it('P1: parses **bold** and *italic* runs in docs/script-format.md with no raw ** left and preserves asterisks inside backticks', () => {
    const { blocks } = parseGuide(scriptFormatMd);
    const listItems = blocks.flatMap((block) => (block.kind === 'list' ? block.items : []));
    const allParts = listItems.flatMap((item) => [
      ...(item.parts ?? []),
      ...(item.children ?? []).flat()
    ]);

    const boldTexts = allParts.filter((part) => part.bold).map((part) => part.text);
    expect(boldTexts).toContain('Pauses:');
    expect(boldTexts).toContain('Vocal cues:');
    expect(boldTexts).toContain('Supported spans:');

    const italicTexts = allParts.filter((part) => part.italic).map((part) => part.text);
    expect(italicTexts).toContain('Tip:');

    const nonCodeTexts = allParts.filter((part) => !part.code).map((part) => part.text);
    expect(nonCodeTexts.some((text) => text.includes('**'))).toBe(false);

    const inlineCheck = parseGuide('Use `a * b` and `**raw**` with **bold** and *italic*.');
    const paragraph = inlineCheck.blocks.find((block) => block.kind === 'paragraph');
    expect(paragraph?.parts).toEqual([
      { text: 'Use ' },
      { text: 'a * b', code: true },
      { text: ' and ' },
      { text: '**raw**', code: true },
      { text: ' with ' },
      { text: 'bold', bold: true },
      { text: ' and ' },
      { text: 'italic', italic: true },
      { text: '.' }
    ]);
  });

  it('P1: preserves nested sub-bullets in docs/script-format.md instead of flattening them into parent items', () => {
    const { blocks } = parseGuide(scriptFormatMd);
    const listItems = blocks.flatMap((block) => (block.kind === 'list' ? block.items : []));
    const pausesItem = listItems.find((item) =>
      (item.parts ?? []).some((part) => part.bold && part.text === 'Pauses:')
    );

    expect(pausesItem).toBeDefined();
    expect(pausesItem?.children?.length ?? 0).toBe(1);
    const tipChild = pausesItem?.children?.[0] ?? [];
    expect(tipChild[0]).toEqual({ text: 'Tip:', italic: true });
    expect((pausesItem?.parts ?? []).map((part) => part.text).join('')).not.toContain('Tip:');
  });

  it('P1: parses heading inline parts so Portable markup heading yields a code span instead of literal backticks', () => {
    const { blocks } = parseGuide(scriptFormatMd);
    const heading = blocks.find(
      (block) => block.kind === 'heading' && block.text === 'Portable markup (`{{...}}`)'
    );

    expect(heading?.kind).toBe('heading');
    const headingParts = heading?.kind === 'heading' ? heading.parts : undefined;
    expect(headingParts).toEqual([
      { text: 'Portable markup (' },
      { text: '{{...}}', code: true },
      { text: ')' }
    ]);
  });

  it('P1: assigns unique URL-safe id slugs to every level-2 heading and deduplicates collisions', () => {
    const { blocks } = parseGuide(scriptFormatMd);
    const h2Blocks = blocks.filter((block) => block.kind === 'heading' && block.level === 2);
    const ids = h2Blocks.map((block) => (block.kind === 'heading' ? block.id : undefined));

    expect(ids.length).toBeGreaterThan(0);
    expect(ids.every((id) => typeof id === 'string' && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(id))).toBe(true);
    expect(new Set(ids).size).toBe(ids.length);
    expect(ids).toContain('portable-markup');

    const dup = parseGuide('## Same\nFirst.\n\n## Same\nSecond.\n');
    const dupIds = dup.blocks
      .filter((block) => block.kind === 'heading' && block.level === 2)
      .map((block) => (block.kind === 'heading' ? block.id : undefined));
    expect(dupIds).toEqual(['same', 'same-2']);
  });

  it('P1: importing parseGuide from build-guide.mjs does not write static/guide.json as a side effect', () => {
    const tempRoot = mkdtempSync(join(tmpdir(), 'scenevoice-guide-test-'));
    try {
      const tempScriptsDir = join(tempRoot, 'ui', 'scripts');
      const tempDocsDir = join(tempRoot, 'docs');
      mkdirSync(tempScriptsDir, { recursive: true });
      mkdirSync(tempDocsDir, { recursive: true });
      const tempScriptPath = join(tempScriptsDir, 'build-guide.mjs');
      copyFileSync(buildGuideScriptPath, tempScriptPath);
      writeFileSync(join(tempDocsDir, 'script-format.md'), '# Temp\nHello.\n');

      const moduleUrl = pathToFileURL(tempScriptPath).href;
      const stdout = execFileSync(
        process.execPath,
        [
          '--input-type=module',
          '-e',
          `import { parseGuide } from ${JSON.stringify(moduleUrl)}; console.log(JSON.stringify(parseGuide('# Title')));`,
          'not-build-guide.mjs'
        ],
        { encoding: 'utf8' }
      );
      const parsed = JSON.parse(stdout.trim());
      expect(parsed.blocks[0].kind).toBe('heading');
      expect(existsSync(join(tempRoot, 'ui', 'static', 'guide.json'))).toBe(false);
    } finally {
      rmSync(tempRoot, { recursive: true, force: true });
    }
  });
});
