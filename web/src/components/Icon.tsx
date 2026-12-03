// One authored line-icon set: 24px grid, 1.5px stroke, round joins.
const P: Record<string, string> = {
  clip: "M15.5 6.5l-7.4 7.4a2.1 2.1 0 003 3l7.6-7.6a3.9 3.9 0 00-5.5-5.5L5.6 11.4a5.7 5.7 0 008 8l6.4-6.4",
  mic: "M12 3.5a3 3 0 00-3 3v5a3 3 0 006 0v-5a3 3 0 00-3-3zM6 11a6 6 0 0012 0M12 17v3.5M9 20.5h6",
  send: "M5 12h13M13 6l6 6-6 6",
  close: "M6 6l12 12M18 6L6 18",
  chev: "M6 9l6 6 6-6",
  search: "M10.5 17a6.5 6.5 0 110-13 6.5 6.5 0 010 13zM15.2 15.2L20 20",
  talk: "M5 6.5h14v9H10l-4 3v-3H5z",
  trace: "M3 12h4l2.5-6 4 12 2.5-6H21",
  memory: "M12 4c4.4 0 7 1.3 7 3s-2.6 3-7 3-7-1.3-7-3 2.6-3 7-3zM5 7v10c0 1.7 2.6 3 7 3s7-1.3 7-3V7M5 12c0 1.7 2.6 3 7 3s7-1.3 7-3",
  jobs: "M9 6.5h11M9 12h11M9 17.5h11M4.5 6.5h.01M4.5 12h.01M4.5 17.5h.01",
  settings: "M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4",
  sheet: "M7 3.5h7l4 4V20a.5.5 0 01-.5.5h-10.5a.5.5 0 01-.5-.5V4a.5.5 0 01.5-.5zM14 3.5V8h4M9 12.5h6M9 16h6",
  command: "M9 6a3 3 0 10-3 3h3V6zm0 0v12m0-9h6m-6 6h6m0-12a3 3 0 113 3h-3V6zm0 0v12m0 0a3 3 0 103-3h-3v3zm-6-3a3 3 0 103 3v-3H6z",
  bell: "M6 16V11a6 6 0 0112 0v5l1.5 2h-15zM10 20.5a2 2 0 004 0",
  core: "M12 3.5a8.5 8.5 0 100 17 8.5 8.5 0 000-17zM12 3.5c2.5 2.6 2.5 14.4 0 17M12 3.5c-2.5 2.6-2.5 14.4 0 17M3.5 12h17",
};

export function Icon({ name, title }: { name: keyof typeof P | string; title?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round"
      aria-hidden={title ? undefined : true} role={title ? "img" : undefined}>
      {title ? <title>{title}</title> : null}
      <path d={P[name] ?? ""} />
    </svg>
  );
}
