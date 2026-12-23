<script lang="ts">
  import { SITE_NOTICES } from '$lib/content';
  import { GITHUB_INSTALL_GUIDE_URL } from '$lib/links';
</script>

<footer class="border-t border-surface-200-800 bg-surface-50/90 dark:bg-surface-950/90">
  <div class="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-6">
    <div class="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
      <div class="max-w-2xl">
        <p class="text-xs leading-relaxed text-surface-700 dark:text-surface-400">
          <span class="font-medium text-surface-950 dark:text-surface-200">SceneVoice</span> · {SITE_NOTICES.licenseNotice} · {SITE_NOTICES.aiVoiceDisclosure}
        </p>
      </div>

      <nav aria-label="Footer links" class="flex flex-wrap gap-x-6 gap-y-2 text-sm">
        <a
          href={SITE_NOTICES.githubUrl}
          target="_blank"
          rel="noopener noreferrer"
          class="text-surface-800 underline-offset-4 transition hover:text-surface-950 hover:underline dark:text-surface-300 dark:hover:text-surface-50"
        >
          GitHub
        </a>
        <a
          href={GITHUB_INSTALL_GUIDE_URL}
          target="_blank"
          rel="noopener noreferrer"
          class="text-surface-800 underline-offset-4 transition hover:text-surface-950 hover:underline dark:text-surface-300 dark:hover:text-surface-50"
        >
          Install guide
        </a>
        <a
          href={SITE_NOTICES.contactMailtoUrl}
          class="text-surface-800 underline-offset-4 transition hover:text-surface-950 hover:underline dark:text-surface-300 dark:hover:text-surface-50"
        >
          {SITE_NOTICES.contactEmail}
        </a>
      </nav>
    </div>
  </div>
</footer>
