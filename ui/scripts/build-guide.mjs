// Build-time guide generator: turns docs/script-format.md (the repo's one script guide) into ui/static/guide.json.
// Dependency-free. The output is data only (headings, paragraphs, bullets, code); the page renders it as text.
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

/**
 * @typedef {{ text: string; code?: boolean; bold?: boolean; italic?: boolean }} GuidePart
 * @typedef {{ parts: GuidePart[]; children?: GuidePart[][] }} GuideListItem
 * @typedef {{ kind: 'heading'; level: number; text: string; parts: GuidePart[] }} GuideHeadingBlock
 * @typedef {{ kind: 'paragraph'; parts: GuidePart[] }} GuideParagraphBlock
 * @typedef {{ kind: 'list'; items: GuideListItem[] }} GuideListBlock
 * @typedef {{ kind: 'code'; text: string }} GuideCodeBlock
 * @typedef {GuideHeadingBlock | GuideParagraphBlock | GuideListBlock | GuideCodeBlock} GuideBlock
 */

const thisFile = fileURLToPath(import.meta.url);
const uiRoot = resolve(dirname(thisFile), '..');
const source = join(uiRoot, '..', 'docs', 'script-format.md');
const target = join(uiRoot, 'static', 'guide.json');

/**
 * Split one line of text into plain, `code`, **bold**, and *italic* parts.
 * Code spans are split first so asterisks inside backticks stay literal.
 * @param {string} text
 * @returns {GuidePart[]}
 */
function inline(text) {
  /** @type {GuidePart[]} */
  const parts = [];
  for (const piece of text.split(/(`[^`]+`)/)) {
    if (piece === '') continue;
    if (piece.length > 2 && piece.startsWith('`') && piece.endsWith('`')) {
      parts.push({ text: piece.slice(1, -1), code: true });
      continue;
    }
    for (const seg of piece.split(/(\*\*[^*]+\*\*|\*[^*]+\*)/)) {
      if (seg === '') continue;
      if (seg.length > 4 && seg.startsWith('**') && seg.endsWith('**')) {
        parts.push({ text: seg.slice(2, -2), bold: true });
      } else if (seg.length > 2 && seg.startsWith('*') && seg.endsWith('*')) {
        parts.push({ text: seg.slice(1, -1), italic: true });
      } else {
        parts.push({ text: seg });
      }
    }
  }
  return parts;
}

/**
 * Parse docs/script-format.md into text-only structured guide blocks.
 * @param {string} markdown
 * @returns {{ blocks: GuideBlock[] }}
 */
export function parseGuide(markdown) {
  /** @type {GuideBlock[]} */
  const blocks = [];
  /** @type {string[]} */
  let paragraph = [];
  /** @type {{ text: string; children: string[] }[] | null} */
  let list = null;
  /** @type {string[] | null} */
  let fence = null;
  const flush = () => {
    if (paragraph.length) blocks.push({ kind: 'paragraph', parts: inline(paragraph.join(' ')) });
    if (list) {
      blocks.push({
        kind: 'list',
        items: list.map((item) =>
          item.children.length
            ? { parts: inline(item.text), children: item.children.map((child) => inline(child)) }
            : { parts: inline(item.text) }
        )
      });
    }
    paragraph = [];
    list = null;
  };
  for (const line of markdown.replace(/\r\n?/g, '\n').split('\n')) {
    if (fence !== null) {
      if (line.startsWith('```')) {
        blocks.push({ kind: 'code', text: fence.join('\n') });
        fence = null;
      } else fence.push(line);
      continue;
    }
    if (line.startsWith('```')) {
      flush();
      fence = []; // the info string (such as script-valid) is a test tag, not shown
      continue;
    }
    const heading = /^(#{1,6}) (.*)$/.exec(line);
    if (heading) {
      flush();
      const text = heading[2].trim();
      blocks.push({ kind: 'heading', level: heading[1].length, text, parts: inline(text) });
    } else if (/^[-*] /.test(line)) {
      if (paragraph.length) flush();
      (list ??= []).push({ text: line.slice(2).trim(), children: [] });
    } else if (list && /^\s+[-*] /.test(line)) {
      list[list.length - 1].children.push(line.replace(/^\s+[-*] /, '').trim());
    } else if (line.trim() === '') {
      flush();
    } else if (list && /^\s+\S/.test(line)) {
      const last = list[list.length - 1];
      if (last.children.length) last.children[last.children.length - 1] += ` ${line.trim()}`;
      else last.text += ` ${line.trim()}`;
    } else {
      if (list) flush();
      paragraph.push(line.trim());
    }
  }
  if (fence !== null) blocks.push({ kind: 'code', text: fence.join('\n') });
  flush();
  return { blocks };
}

if (process.argv[1] && resolve(process.argv[1]) === thisFile) {
  mkdirSync(dirname(target), { recursive: true });
  writeFileSync(target, `${JSON.stringify(parseGuide(readFileSync(source, 'utf8')))}\n`);
}
