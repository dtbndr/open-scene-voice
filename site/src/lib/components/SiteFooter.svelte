<script lang="ts">
  import { SITE_NOTICES } from '$lib/content';
  import { GITHUB_INSTALL_GUIDE_URL } from '$lib/links';
</script>

<footer class="border-t border-surface-800 bg-surface-950/90">
  <div class="mx-auto max-w-6xl space-y-6 px-4 py-12 sm:px-6">
    <div class="flex flex-col gap-6 md:flex-row md:items-start md:justify-between">
      <div class="max-w-xl space-y-2">
        <p class="text-base font-semibold text-surface-50">VoiceYourScenes · SceneVoice</p>
        <p class="text-sm leading-relaxed text-surface-300">
          {SITE_NOTICES.licenseNotice}
        </p>
        <p class="font-mono text-xs text-surface-400">
          {SITE_NOTICES.aiVoiceDisclosure}
        </p>
      </div>

      <nav aria-label="Footer links" class="flex flex-wrap gap-x-6 gap-y-2 text-sm">
        <a
          href={SITE_NOTICES.githubUrl}
          target="_blank"
          rel="noopener noreferrer"
          class="text-surface-300 underline-offset-4 transition hover:text-surface-50 hover:underline"
        >
          GitHub
        </a>
        <a
          href={GITHUB_INSTALL_GUIDE_URL}
          target="_blank"
          rel="noopener noreferrer"
          class="text-surface-300 underline-offset-4 transition hover:text-surface-50 hover:underline"
        >
          Install guide
        </a>
        <a
          href={SITE_NOTICES.whatsappUrl}
          target="_blank"
          rel="noopener noreferrer"
          class="text-surface-300 underline-offset-4 transition hover:text-surface-50 hover:underline"
        >
          WhatsApp {SITE_NOTICES.phoneDisplay}
        </a>
        <a
          href={SITE_NOTICES.contactMailtoUrl}
          class="text-surface-300 underline-offset-4 transition hover:text-surface-50 hover:underline"
        >
          {SITE_NOTICES.contactEmail}
        </a>
      </nav>
    </div>
  </div>
</footer>
