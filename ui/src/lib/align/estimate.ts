// The align card's call count and price estimate (pure). The count is an upper bound (`listen_scenes`), and so is the price
// (every voiced scene); the server's echo check stays the authority. Rule 17: the price is rounded up to the cent, "under
// 1 cent" below one cent, and the call count stands alone when either field is missing.
import type { ProjectDetail } from '../api/types';
import { PRICE_WORDS, listenCount } from './words';

/** "3 scenes to listen to, about $0.02"; just the count when the seconds or the price is unknown; '' when nothing would be listened to. */
export function estimateLine(markers: ProjectDetail['line_markers']): string {
  const count = markers?.listen_scenes;
  if (typeof count !== 'number' || count <= 0) return '';
  const seconds = markers?.audio_seconds;
  const price = markers?.hosted_price_usd_per_second;
  if (typeof seconds !== 'number' || typeof price !== 'number') return listenCount(count);
  // Whole micro-dollars first: 100 s at $0.0007 is 7 cents, not 7.000000000000001 rounded up to 8.
  const micros = Math.round(seconds * price * 1e6);
  if (micros < 10_000) return `${listenCount(count)}, ${PRICE_WORDS.under}`;
  const cents = Math.ceil(micros / 10_000);
  return `${listenCount(count)}, ${PRICE_WORDS.about((cents / 100).toFixed(2))}`;
}
