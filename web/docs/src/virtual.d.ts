declare module 'virtual:docs-search' {
  /** Each written page, for search; built by `vite.config.ts`. */
  const pages: {
    route: string;
    title: string;
    headings: { depth: number; id: string; text: string }[];
    text: string;
    draft: boolean;
  }[];
  export default pages;
}

declare module 'virtual:docs-pages' {
  /** Each written page by its address: its title, and whether its front matter says `state: draft`. A built site
   * keeps a draft's address only, with no title. Built by `vite.config.ts`. */
  const pages: Record<string, { title: string; draft: boolean }>;
  export default pages;
}
