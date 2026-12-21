import adapter from '@sveltejs/adapter-static';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';

/** @type {import('@sveltejs/kit').Config} */
const config = {
  preprocess: vitePreprocess(),
  kit: {
    adapter: adapter({
      pages: 'build',
      assets: 'build',
      fallback: undefined,
      precompress: false,
      strict: true
    }),
    paths: { relative: false },
    prerender: {
      entries: ['*', '/404']
    },
    typescript: {
      config: (config) => {
        config.include = [...(config.include ?? []), '../worker/**/*.ts'];
        return config;
      }
    }
  }
};

export default config;
