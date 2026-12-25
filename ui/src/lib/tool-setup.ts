// Pure helpers over the single-source local tool setup recipes (ui/src/lib/tool-recipes.json).
import type { ToolPlatform } from './api/types';
import rawRecipes from './tool-recipes.json';

export type OsKey = 'macos-arm64' | 'macos-x64' | 'linux' | 'windows';

export interface OsOption {
  key: OsKey;
  label: string;
}

export interface RecipeStep {
  text: string;
  command?: string;
}

export interface OsRecipe {
  steps: readonly RecipeStep[];
  webSaveHint?: string;
  cliLabel?: string;
  cliCommands: readonly string[];
}

export interface ToolRecipeVariant {
  id: string;
  label: string;
  summary: string;
  byOs: Record<OsKey, OsRecipe>;
}

export interface ToolRecipe {
  title: string;
  section?: 'starter' | 'advanced';
  summary: string;
  setting: string;
  note?: string;
  footerNote?: string;
  byOs?: Record<OsKey, OsRecipe>;
  variants?: readonly ToolRecipeVariant[];
}

interface RecipesFile {
  osOptions: readonly OsOption[];
  tools: Record<string, ToolRecipe>;
}

const RECIPES = rawRecipes as unknown as RecipesFile;

export const OS_OPTIONS: readonly OsOption[] = RECIPES.osOptions;

export function osKeyFromPlatform(platform: ToolPlatform | null | undefined): OsKey {
  if (!platform) return 'linux';
  if (platform.os === 'macos') {
    return platform.arch === 'arm64' ? 'macos-arm64' : 'macos-x64';
  }
  if (platform.os === 'windows') return 'windows';
  return 'linux';
}

export function resolveVersion(text: string, version: string): string {
  const effective = version.trim() || '0.10.0';
  return text.replaceAll('{version}', effective);
}

export function recipeForTool(toolName: string): ToolRecipe | null {
  return RECIPES.tools[toolName] ?? null;
}

export function osRecipeFor(
  recipe: ToolRecipe,
  osKey: OsKey,
  variantId?: string
): { osRecipe: OsRecipe; variant: ToolRecipeVariant | null } | null {
  if (recipe.variants && recipe.variants.length > 0) {
    const variant = recipe.variants.find((item) => item.id === variantId) ?? recipe.variants[0];
    const osRecipe = variant.byOs[osKey];
    return osRecipe ? { osRecipe, variant } : null;
  }
  const osRecipe = recipe.byOs?.[osKey];
  return osRecipe ? { osRecipe, variant: null } : null;
}
