/**
 * A lab's web page, made safe to show inside the app.
 *
 * Pages are written by students and teachers, and a shared lab brings someone
 * else's.  They must never run code here (the app's sign-in is in this
 * browser) or reach the real Internet.  Three layers do that:
 *
 * 1. WebBrowser.tsx shows the page in an iframe sandboxed without
 *    "allow-scripts": no script, event handler or javascript: address runs,
 *    no form is sent and no window opens.
 * 2. The policy below lets the page load nothing: only its own inline styles
 *    and pictures written into it as data: addresses.
 * 3. Elements that load or navigate are removed, and links lose their
 *    address: it is kept in data-href, and the browser opens it through the
 *    lab's network.
 */

const POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'none'; base-uri 'none'";

const REMOVED = "script, noscript, iframe, frame, frameset, object, embed, applet, portal, base, meta, link, template";

/** The attribute that keeps where a link goes. */
export const LINK = "data-href";

export function safePage(html: string, styles: Record<string, string>): string {
  const doc = new DOMParser().parseFromString(html, "text/html");

  // Style sheets came with the page: put each where its link was.
  for (const link of Array.from(doc.querySelectorAll("link"))) {
    const css = styles[link.getAttribute("href") ?? ""];
    if (css === undefined || !/(^|\s)stylesheet(\s|$)/i.test(link.getAttribute("rel") ?? "")) continue;
    const style = doc.createElement("style");
    style.textContent = css;
    link.replaceWith(style);
  }
  doc.querySelectorAll(REMOVED).forEach((el) => el.remove());
  for (const style of Array.from(doc.querySelectorAll("style"))) {
    // A style's text is written out as it is: it must not close its element.
    style.textContent = (style.textContent ?? "").replace(/<\//g, "<\\/");
  }

  for (const el of Array.from(doc.querySelectorAll("*"))) {
    for (const { name } of Array.from(el.attributes)) {
      if (/^on/i.test(name) || name.toLowerCase() === LINK) el.removeAttribute(name);
    }
    const href = el.getAttribute("href") ?? el.getAttribute("xlink:href");
    if (href === null) continue;
    el.removeAttribute("href");
    el.removeAttribute("xlink:href");
    if (!/^(a|area)$/i.test(el.localName)) continue;
    el.removeAttribute("target");
    el.setAttribute(LINK, href.trim());
    el.setAttribute("role", "link");
    el.setAttribute("tabindex", "0");
  }

  const policy = doc.createElement("meta");
  policy.setAttribute("http-equiv", "Content-Security-Policy");
  policy.setAttribute("content", POLICY);
  // How a browser shows a link; the page's own styles come later and win.
  const look = doc.createElement("style");
  look.textContent = `:where([${LINK}]) { color: LinkText; text-decoration: underline; cursor: pointer; }`;
  doc.head.prepend(policy, look);
  return `${doc.doctype ? "<!DOCTYPE html>\n" : ""}${doc.documentElement.outerHTML}`;
}

/** A page's title, or "" (what the browser writes beside the address). */
export function pageTitle(html: string): string {
  return new DOMParser().parseFromString(html, "text/html").title.trim();
}

/** Where a link on the page *base* goes, or null when it isn't a web address. */
export function linkTarget(href: string, base: string): string | null {
  try {
    const url = new URL(href, base);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}
