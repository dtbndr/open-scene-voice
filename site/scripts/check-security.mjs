// Security gate for the static marketing site (`site/`):
// scans site/src for banned APIs/paths and site/build for missing 404.html, source maps,
// and external subresource loads while allowing outbound <a>, <link rel="canonical">, and og:* meta tags.
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, extname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const siteRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const sourceRoot = join(siteRoot, 'src');
const buildRoot = join(siteRoot, 'build');
const notFoundHtml = join(buildRoot, '404.html');

const BINARY_EXTENSIONS = new Set(['.mp3', '.mp4', '.jpg', '.jpeg', '.webp', '.woff', '.woff2', '.png', '.ico']);

const SOURCE_RULES = [
  ['{@html', /\{@html/],
  ['innerHTML', /innerHTML/],
  ['eval(', /\beval\s*\(/],
  ['new Function', /new\s+Function\b/],
  ['localStorage', /localStorage/],
  ['sessionStorage', /sessionStorage/],
  ['document.cookie', /document\.cookie/],
  ['turnstile', /turnstile/i],
  ['/api/intake', /\/api\/intake/i],
  ['/ops', /\/ops(?:\/|['"`\s?#]|$)/i]
];

const EXTERNAL_URL_RE = /^(?:https?:)?\/\/(?!\/)/i;
const EXTERNAL_SCRIPT_SRC_RE = /<script\b[^>]*\bsrc\s*=\s*["']?\s*(?:https?:)?\/\/(?!\/)/i;
const EXTERNAL_MEDIA_SRC_RE = /<(?:img|video|audio|source|iframe)\b[^>]*\bsrc\s*=\s*["']?\s*(?:https?:)?\/\/(?!\/)/i;
const EXTERNAL_CSS_RE = /(?:@import\s+(?:url\()?|\burl\()\s*["']?\s*(?:https?:)?\/\/(?!\/)/i;
const LINK_TAG_RE = /<link\b[^>]*>/gi;
const SUBRESOURCE_REL_RE = /\b(?:stylesheet|preconnect|dns-prefetch|preload|modulepreload)\b/i;

function walk(dir) {
  const files = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) files.push(...walk(path));
    else files.push(path);
  }
  return files;
}

function attrValue(tag, attr) {
  const match = tag.match(new RegExp(`\\b${attr}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i'));
  return match ? (match[1] ?? match[2] ?? match[3] ?? '').trim() : '';
}

function hasExternalSubresourceLink(html) {
  for (const match of html.matchAll(LINK_TAG_RE)) {
    const tag = match[0];
    const rel = attrValue(tag, 'rel');
    const href = attrValue(tag, 'href');
    if (SUBRESOURCE_REL_RE.test(rel) && EXTERNAL_URL_RE.test(href)) {
      return true;
    }
  }
  return false;
}

const problems = [];

for (const file of walk(sourceRoot)) {
  const lines = readFileSync(file, 'utf8').split('\n');
  lines.forEach((line, index) => {
    for (const [label, pattern] of SOURCE_RULES) {
      if (pattern.test(line)) {
        problems.push(`${relative(siteRoot, file)}:${index + 1}: banned ${label}`);
      }
    }
  });
}

if (!existsSync(buildRoot)) {
  problems.push(`build output missing: ${relative(siteRoot, buildRoot)} (run npm run build first)`);
} else {
  if (!existsSync(notFoundHtml)) {
    problems.push(`missing prerendered 404 page: ${relative(siteRoot, notFoundHtml)}`);
  }

  for (const file of walk(buildRoot)) {
    const shown = relative(siteRoot, file);
    if (file.endsWith('.map')) {
      problems.push(`${shown}: source map file`);
      continue;
    }
    if (BINARY_EXTENSIONS.has(extname(file).toLowerCase())) {
      continue;
    }

    const text = readFileSync(file, 'utf8');
    if (text.includes('sourceMappingURL')) {
      problems.push(`${shown}: sourceMappingURL`);
    }

    if (/\.(html|css)$/.test(file)) {
      if (EXTERNAL_CSS_RE.test(text)) {
        problems.push(`${shown}: external CSS @import or url(...) subresource`);
      }
      if (file.endsWith('.html')) {
        if (EXTERNAL_SCRIPT_SRC_RE.test(text)) {
          problems.push(`${shown}: external <script src> subresource`);
        }
        if (EXTERNAL_MEDIA_SRC_RE.test(text)) {
          problems.push(`${shown}: external media/iframe src subresource`);
        }
        if (hasExternalSubresourceLink(text)) {
          problems.push(`${shown}: external <link> subresource`);
        }
      }
    }
  }
}

if (problems.length) {
  console.error(`check:security failed (${problems.length}):\n${problems.join('\n')}`);
  process.exit(1);
}
console.log('check:security ok');
