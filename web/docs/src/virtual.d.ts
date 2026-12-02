declare module 'virtual:docs-search' {
  /** Each written page, for search. */
  const pages: {
    route: string;
    title: string;
    headings: { depth: number; id: string; text: string; outline?: string }[];
    text: string;
    draft: boolean;
  }[];
  export default pages;
}

declare module 'virtual:docs-pages' {
  /** Each written page by its address: its title, and whether its front matter says `state: draft`. */
  const pages: Record<string, { title: string; draft: boolean }>;
  export default pages;
}

declare module 'virtual:docs-loaders' {
  interface Page {
    title: string;
    html: string;
    headings: { depth: number; id: string; text: string; outline?: string }[];
  }
  const loaders: Partial<Record<string, () => Promise<Page>>>;
  export default loaders;
}
