/* Links built from data, made safe to click.
 *
 * Several panels turn an address into a link: the issuer's record page, a page the
 * research engine read a fee from, a link the student wrote in their note, a portal
 * the discovery agent found. Every one of those strings came from outside this
 * code - a document, a web page, a student - and an <a href> will run whatever
 * scheme it is given. A "javascript:" address clicked by a reviewer runs in the
 * portal's own origin, with the reviewer's session.
 *
 * So only web addresses become links. Anything else - javascript:, data:, a
 * relative path, a string that is not an address at all - gets no href, and the
 * text stays on the screen as text. */

const WEB_SCHEMES = new Set(["https:", "http:"]);

export function safeHref(address: string | null | undefined): string | undefined {
  if (!address) return undefined;
  const trimmed = address.trim();
  /* An absolute address only. A relative one would resolve against this portal. */
  if (!/^https?:\/\//i.test(trimmed)) return undefined;
  try {
    const parsed = new URL(trimmed);
    if (!WEB_SCHEMES.has(parsed.protocol)) return undefined;
    /* user:password@host is how a link hides where it really goes. */
    if (parsed.username || parsed.password) return undefined;
    return parsed.href;
  } catch {
    return undefined;
  }
}
