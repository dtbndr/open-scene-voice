// Shared surface classes, kept in one .ts file under src so Tailwind scans them (WS57 slice C). Screens and dialogs use
// these instead of rules (`<hr>`, border-t sections) so every page reads as one app. Applied per screen in slices D to G.
//
// Contrast (measured 2026-12-01, fennec, WCAG): the darker `surface-100` drops `text-error-950-50` to 4.47:1 and
// `text-success-950-50` to 3.74:1 in light mode, so it is NOT used under text. A white tint lifts the panel instead:
// white/40 over surface-50 gives error 7.34, success 6.15, primary link 7.62. Dark mode uses surface-900 over the
// surface-950 page (error 13.8, success 12.4, primary 10.9).

/** A content section on the page: lighter than the page in light mode, one step up in dark mode. */
export const PANEL = 'card bg-white/40 dark:bg-surface-900 border border-surface-200-800 p-5 space-y-3';

/**
 * The Pack done card (WS57 slice I): PANEL's shape with a success border so it stands out. Contrast measured 2026-12-01
 * (fennec, WCAG, tint composited over the page): light body text and file names 7.91, headings 18.95, check icon
 * (`text-success-800-200`) 3.98; dark body, headings and file names 7.91, icon 6.50. `text-success-700-300` gave only 2.90 in light.
 */
export const DONE_PANEL = 'card preset-tonal-success border-2 border-success-500 p-5 space-y-3';

/** The dimmed page behind a dialog. */
export const DIALOG_BACKDROP = 'fixed inset-0 z-40 bg-surface-950/60 backdrop-blur-[2px]';

/** Centres the dialog panel in the viewport. */
export const DIALOG_POSITIONER = 'fixed inset-0 z-50 flex items-center justify-center p-4';

/**
 * The raised dialog panel: opaque (no tint, so the dimmed page never shows through), set off from the dimmed page by
 * its own light surface, a border and a deep shadow; surface-900 in dark mode. Text contrast equals the page's.
 * Pattern (WS55): controlled `open`, `initialFocusEl` on Back, `onOpenChange={(d) => { if (!d.open && open) ondismiss(); }}`,
 * only the confirm button posts.
 */
export const DIALOG_PANEL =
  'card bg-surface-50 dark:bg-surface-900 border border-surface-300-700 max-h-full w-full max-w-lg space-y-4 overflow-auto p-6 shadow-2xl';

/** The dialog title. */
export const DIALOG_TITLE = 'h4';

/** The action row at the foot of a dialog: Back first, the one primary last. */
export const DIALOG_ACTIONS = 'flex justify-end gap-2 pt-2';

/** The label-and-field grid in a key card (WS57 slice D): one label column, one field column, actions under the field. */
export const KEY_FIELDS = 'grid grid-cols-[7rem_minmax(0,22rem)] items-center gap-x-3 gap-y-2';

/**
 * The theme focus ring (WS57 slice E). Skeleton's `btn` sets no focus style, so a button that gets focus back from a
 * closed dialog (Escape) showed the browser's blue ring. Add this to such buttons: same ring shape, theme colour.
 */
export const FOCUS_RING = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500';
