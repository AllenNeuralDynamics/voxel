export interface SearchPage {
  route: string;
  title: string;
  sections: SearchSection[];
}

export interface SearchSection {
  id: string;
  heading: string;
  blocks: { id: string; label?: string; text: string }[];
}

interface Hit {
  route: string;
  href: string;
  title: string;
  context: string[];
  detail: string;
  score: number;
}

/** Match within one destination. Page and section names can qualify a term, as in
 * "vxl setup --no-input" or "Problems.raise_if_any". */
export function search(pages: SearchPage[], query: string): Hit[] {
  const phrase = query.trim().toLowerCase().replace(/\s+/g, ' ');
  if (!phrase) return [];
  const words = phrase.split(' ');
  const hits: Hit[] = [];

  // Break exact ties in favor of a page title, then a heading, then a row label.
  function rank(name: string, scope = '', exact = 6): number {
    if (!name) return 0;
    if (name === phrase) return exact;
    if (name.startsWith(phrase)) return 5;
    if (name.includes(phrase)) return 4;
    if (words.every((word) => name.includes(word))) return 3;
    const qualified = `${scope}.${name}`;
    if (qualified.endsWith(`.${phrase}`)) return exact;
    return words.every((word) => qualified.includes(word)) && !words.every((word) => scope.includes(word)) ? 2 : 0;
  }

  function snippet(text: string): string {
    if (text.length <= 130) return text;
    const lower = text.toLowerCase();
    const word = lower.includes(phrase) ? phrase : words.find((part) => lower.includes(part));
    const start = word ? Math.min(text.length - 130, Math.max(0, lower.indexOf(word) - 36)) : 0;
    return (start ? '…' : '') + text.slice(start, start + 130) + (text.length > start + 130 ? '…' : '');
  }

  for (const { route, title, sections } of pages) {
    const page = title.toLowerCase();
    const pageScore = rank(page, '', 8);
    if (pageScore) {
      hits.push({ route, href: route, title, context: [], detail: '', score: pageScore });
    }
    for (const { id, heading, blocks } of sections) {
      const section = heading.toLowerCase();
      const headingScore = rank(section, page, 7);
      if (headingScore > pageScore) {
        hits.push({ route, href: `${route}#${id}`, title: heading, context: [title], detail: '', score: headingScore });
      }
      const scope = heading ? `${page}.${section}` : page;
      for (const block of blocks) {
        const { label, text } = block;
        const named = label ? rank(label.toLowerCase(), scope) : 0;
        // A mention in prose ranks below a named destination. Don't repeat the section
        // for every paragraph that also contains its name.
        const score = named || rank(text.toLowerCase(), scope) / 10;
        if (score <= Math.max(pageScore, headingScore)) continue;
        hits.push({
          route,
          href: `${route}#${block.id}`,
          title: label || heading || title,
          context: label ? [title, heading] : heading ? [title] : [],
          detail: snippet(label ? text.slice(label.length).replace(/^[: —]+/, '') : text),
          score
        });
      }
    }
  }
  return hits.sort((a, b) => b.score - a.score).slice(0, 8);
}
