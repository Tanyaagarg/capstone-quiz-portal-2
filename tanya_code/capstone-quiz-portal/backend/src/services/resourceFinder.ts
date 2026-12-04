/**
 * Finds REAL study videos and articles for a concept.
 *
 * An LLM cannot be trusted with URLs (it invents video IDs), so nothing here is
 * generated: results come straight from search APIs, which only return pages
 * that exist.
 *
 *   YouTube Data API v3     (YOUTUBE_API_KEY)  free key, ~100 searches/day
 *   Google Programmable Search (GOOGLE_CSE_KEY + GOOGLE_CSE_ID)  free 100/day;
 *       point the engine at the sites you trust (ncert.nic.in, khanacademy.org…)
 *
 * Both are optional. Without a key that source returns nothing and the portal
 * keeps its plain "search YouTube" link. Results are cached per query so each
 * concept costs one API call per week, not one per student.
 */
import axios from 'axios';

export interface FoundResource {
  kind: 'video' | 'article';
  title: string;
  creator: string; // channel or site
  href: string;
}

type Http = { get: (url: string, cfg?: any) => Promise<{ data: any }> };

const TIMEOUT_MS = 4000;
const TTL_MS = 7 * 24 * 60 * 60 * 1000;
const FAIL_TTL_MS = 60 * 60 * 1000; // quota/network errors: don't hammer the API
const cache = new Map<string, { at: number; ttl: number; value: FoundResource[] }>();

const decode = (s: string) =>
  String(s || '')
    .replace(/&amp;/g, '&').replace(/&quot;/g, '"').replace(/&#0?39;|&apos;/g, "'")
    .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/\s+/g, ' ').trim();

/** YouTube search response -> up to `max` videos, one per channel. */
export function parseYouTube(data: any, max = 2): FoundResource[] {
  const out: FoundResource[] = [];
  const channels = new Set<string>();
  for (const item of data?.items ?? []) {
    const id = item?.id?.videoId;
    const channel = decode(item?.snippet?.channelTitle);
    if (!id || !/^[\w-]{11}$/.test(id) || channels.has(channel)) continue;
    channels.add(channel);
    out.push({
      kind: 'video',
      title: decode(item.snippet.title),
      creator: channel,
      href: `https://www.youtube.com/watch?v=${id}`
    });
    if (out.length >= max) break;
  }
  return out;
}

/** Programmable Search response -> up to `max` https articles. */
export function parseCse(data: any, max = 2): FoundResource[] {
  const out: FoundResource[] = [];
  for (const item of data?.items ?? []) {
    let u: URL;
    try { u = new URL(item?.link); } catch { continue; }
    if (u.protocol !== 'https:' || /\.pdf$/i.test(u.pathname) || /youtube\.com|youtu\.be/.test(u.hostname)) continue;
    out.push({
      kind: 'article',
      title: decode(item.title),
      creator: u.hostname.replace(/^www\./, ''),
      href: u.href
    });
    if (out.length >= max) break;
  }
  return out;
}

async function cached(key: string, run: () => Promise<FoundResource[]>): Promise<FoundResource[]> {
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < hit.ttl) return hit.value;
  try {
    const value = await run();
    cache.set(key, { at: Date.now(), ttl: TTL_MS, value });
    return value;
  } catch (err: any) {
    console.warn(`Resource search failed (${key.split(':')[0]}):`, err?.response?.data?.error?.message || err?.message);
    cache.set(key, { at: Date.now(), ttl: FAIL_TTL_MS, value: [] });
    return [];
  }
}

export function clearResourceCache() { cache.clear(); }

/** Videos and articles for one search query. Never throws. */
export async function findResources(query: string, http: Http = axios): Promise<FoundResource[]> {
  const ytKey = process.env.YOUTUBE_API_KEY;
  const cseKey = process.env.GOOGLE_CSE_KEY;
  const cseId = process.env.GOOGLE_CSE_ID;

  const [videos, articles] = await Promise.all([
    ytKey
      ? cached(`yt:${query}`, async () => parseYouTube((await http.get('https://www.googleapis.com/youtube/v3/search', {
          timeout: TIMEOUT_MS,
          params: { key: ytKey, q: query, part: 'snippet', type: 'video', maxResults: 6,
                    videoEmbeddable: 'true', videoCategoryId: '27', relevanceLanguage: 'en', safeSearch: 'strict' }
        })).data))
      : Promise.resolve([] as FoundResource[]),
    cseKey && cseId
      ? cached(`cse:${query}`, async () => parseCse((await http.get('https://www.googleapis.com/customsearch/v1', {
          timeout: TIMEOUT_MS,
          params: { key: cseKey, cx: cseId, q: query, num: 5, safe: 'active' }
        })).data))
      : Promise.resolve([] as FoundResource[])
  ]);
  return [...videos, ...articles];
}
