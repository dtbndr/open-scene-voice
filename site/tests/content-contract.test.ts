import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  FAQ_ENTRIES,
  INSTALL_STEPS,
  LOCAL_COMPANION_CALLOUT,
  SITE_NOTICES
} from '../src/lib/content';
import {
  CONTACT_EMAIL,
  CONTACT_MAILTO_URL,
  GITHUB_INSTALL_GUIDE_URL,
  GITHUB_REPO_URL,
  SCENEVOICE_PACKAGE
} from '../src/lib/links';

const testsDir = dirname(fileURLToPath(import.meta.url));
const siteSrcDir = resolve(testsDir, '../src');
const siteStaticDir = resolve(testsDir, '../static');
const installDocPath = resolve(testsDir, '../../docs/install.md');

function extractSectionCodeBlocks(markdown: string, headingPrefix: string): string[] {
  const escaped = headingPrefix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const sectionRe = new RegExp(`^## ${escaped}[^\\n]*\\n([\\s\\S]*?)(?=^## |\\Z)`, 'm');
  const match = markdown.match(sectionRe);
  if (!match) {
    throw new Error(`Missing section "${headingPrefix}" in docs/install.md`);
  }
  const body = match[1];
  const blocks: string[] = [];
  for (const fence of body.matchAll(/```[^\n]*\n([\s\S]*?)```/g)) {
    blocks.push(fence[1].trim());
  }
  return blocks;
}

function walkFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      out.push(...walkFiles(full));
    } else {
      out.push(full);
    }
  }
  return out;
}

describe('P0/P1 landing page content contracts', () => {
  it('P0: matches all 4 core uv v0.10.1 install steps verbatim against docs/install.md for Mac/Linux and Windows PowerShell', () => {
    const doc = readFileSync(installDocPath, 'utf8');
    const step1Blocks = extractSectionCodeBlocks(doc, 'Step 1: Install uv');
    const step2Blocks = extractSectionCodeBlocks(doc, 'Step 2: Install SceneVoice');
    const step3Blocks = extractSectionCodeBlocks(doc, 'Step 3: Let your terminal find SceneVoice');
    const step4Blocks = extractSectionCodeBlocks(doc, 'Step 4: Start SceneVoice');

    expect(step1Blocks).toHaveLength(2);
    expect(step2Blocks).toHaveLength(1);
    expect(step3Blocks).toHaveLength(1);
    expect(step4Blocks).toHaveLength(1);

    expect(INSTALL_STEPS).toHaveLength(4);
    expect(INSTALL_STEPS.map((s) => s.number)).toEqual([1, 2, 3, 4]);

    // Step 1: Mac/Linux vs Windows PowerShell uv installer
    expect(INSTALL_STEPS[0]?.commands.unix).toBe(step1Blocks[0]);
    expect(INSTALL_STEPS[0]?.commands.windows).toBe(step1Blocks[1]);

    // Step 2: SceneVoice PyPI package interpolated from links.ts
    expect(INSTALL_STEPS[1]?.commands.unix).toBe(step2Blocks[0]);
    expect(INSTALL_STEPS[1]?.commands.windows).toBe(step2Blocks[0]);
    expect(INSTALL_STEPS[1]?.commands.unix).toBe(`uv tool install --python 3.12 ${SCENEVOICE_PACKAGE}`);

    // Step 3: uv tool update-shell
    expect(INSTALL_STEPS[2]?.commands.unix).toBe(step3Blocks[0]);
    expect(INSTALL_STEPS[2]?.commands.windows).toBe(step3Blocks[0]);

    // Step 4: scenevoice web
    expect(INSTALL_STEPS[3]?.commands.unix).toBe(step4Blocks[0]);
    expect(INSTALL_STEPS[3]?.commands.windows).toBe(step4Blocks[0]);
  });

  it('P0: exposes required MIT + brand/copy/media notice, GitHub, email, AI-voice disclosure, and favicon', () => {
    expect(SITE_NOTICES.licenseNotice).toMatch(/\bMIT\b/);
    expect(SITE_NOTICES.licenseNotice).toMatch(/brand|media/i);
    expect(SITE_NOTICES.aiVoiceDisclosure).toBe('Voices are AI-generated.');

    const licenseFaq = FAQ_ENTRIES.find((entry) => entry.id === 'license');
    expect(licenseFaq?.answer).toMatch(/\bMIT\b/);
    expect(licenseFaq?.answer).toMatch(/SceneVoice/);
    expect(licenseFaq?.answer).toMatch(/Voice Your Scenes/);
    expect(licenseFaq?.answer).toMatch(/brand|copy|media/i);

    expect(SITE_NOTICES.githubUrl).toBe(GITHUB_REPO_URL);
    expect(SITE_NOTICES.contactEmail).toBe(CONTACT_EMAIL);
    expect(SITE_NOTICES.contactMailtoUrl).toBe(CONTACT_MAILTO_URL);
    expect(LOCAL_COMPANION_CALLOUT.docsUrl).toBe(GITHUB_INSTALL_GUIDE_URL);

    expect(FAQ_ENTRIES.length).toBeGreaterThanOrEqual(6);
    expect(FAQ_ENTRIES.length).toBeLessThanOrEqual(7);
    const serviceFaq = FAQ_ENTRIES.find((entry) => entry.id === 'service');
    expect(serviceFaq?.answer).toContain(CONTACT_EMAIL);

    expect(existsSync(join(siteStaticDir, 'favicon.svg'))).toBe(true);
    const appHtml = readFileSync(join(siteSrcDir, 'app.html'), 'utf8');
    expect(appHtml).toContain('href="/favicon.svg"');
    expect(appHtml).not.toContain('href="data:,"');
  });

  it('P1: contains zero banned legacy claims, WhatsApp/phone links, or #paths references across site/src/', () => {
    const banned: Array<[string, RegExp]> = [
      ['Premiere Pro', /Premiere Pro/i],
      ['Final Cut Pro', /Final Cut Pro/i],
      ['/sample/', /\/sample\//i],
      ['/ops', /\/ops(?:\/|['"`\s?#]|$)/i],
      ['/api/intake', /\/api\/intake/i],
      ['WhatsApp', /whatsapp|wa\.me/i],
      ['Phone number', /72045|tel:/i],
      ['#paths anchor', /#paths\b/i]
    ];

    const hits: string[] = [];
    for (const file of walkFiles(siteSrcDir)) {
      const text = readFileSync(file, 'utf8');
      for (const [label, pattern] of banned) {
        if (pattern.test(text)) {
          hits.push(`${relative(siteSrcDir, file)}: ${label}`);
        }
      }
    }

    expect(hits).toEqual([]);
  });

  it('P1: follows OS prefers-color-scheme (no hardcoded dark class in app.html or @custom-variant dark override in app.css)', () => {
    const appHtml = readFileSync(join(siteSrcDir, 'app.html'), 'utf8');
    const appCss = readFileSync(join(siteSrcDir, 'app.css'), 'utf8');
    expect(appHtml).not.toMatch(/\bclass\s*=\s*["'][^"']*\bdark\b/);
    expect(appCss).not.toContain('@custom-variant dark');
  });
});
