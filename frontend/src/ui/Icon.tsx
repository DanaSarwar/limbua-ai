/** A small set of line icons drawn on a 24-pixel grid, so the app needs no icon library. */
const paths = {
  questionnaire: 'M9 3h6l1 2h3v16H5V5h3zM9 3v3h6V3M8.5 11h7M8.5 15h5',
  overview: 'M4 4h7v7H4zM13 4h7v4h-7zM13 10h7v10h-7zM4 13h7v7H4z',
  review: 'M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6zM8.5 12l2.5 2.5 4.5-5',
  company: 'M4 21V5l8-2v18M12 8h8v13M7.5 8h1.5M7.5 12h1.5M7.5 16h1.5M15.5 12h1.5M15.5 16h1.5M2 21h20',
  site: 'M12 21s-7-6.2-7-11.5a7 7 0 0114 0C19 14.8 12 21 12 21zM12 12a2.5 2.5 0 100-5 2.5 2.5 0 000 5z',
  product: 'M12 3l8 4.5v9L12 21l-8-4.5v-9zM4.5 7.7L12 12l7.5-4.3M12 12v9',
  certificate: 'M12 3l2.4 1.8 3 .1.9 2.9 2.4 1.8-1 2.8 1 2.8-2.4 1.8-.9 2.9-3 .1L12 21l-2.4-1.8-3-.1-.9-2.9-2.4-1.8 1-2.8-1-2.8 2.4-1.8.9-2.9 3-.1zM9 12l2 2 4-4',
  people: 'M9 11a3.5 3.5 0 100-7 3.5 3.5 0 000 7zM2.5 20a6.5 6.5 0 0113 0M16 4.3a3.5 3.5 0 010 6.4M18 14.2a6.5 6.5 0 013.5 5.8',
  document: 'M14 3H6v18h12V7zM14 3v4h4M9 12h6M9 16h6',
  advanced: 'M4 7h10M18 7h2M4 17h4M12 17h8M16 5v4M10 15v4',
  history: 'M3.5 12a8.5 8.5 0 102.5-6M3 3.5V8h4.5M12 7.5V12l3 2',
  settings: 'M12 15a3 3 0 100-6 3 3 0 000 6zM19.4 13.5l1.6 1.2-2 3.4-1.9-.7a7 7 0 01-2.3 1.3L14.5 21h-5l-.3-2.3a7 7 0 01-2.3-1.3l-1.9.7-2-3.4 1.6-1.2a7 7 0 010-2.9L3 9.4l2-3.4 1.9.7A7 7 0 019.2 5.4L9.5 3h5l.3 2.4a7 7 0 012.3 1.3l1.9-.7 2 3.4-1.6 1.2a7 7 0 010 2.9z',
  search: 'M11 18a7 7 0 100-14 7 7 0 000 14zM20 20l-4-4',
  plus: 'M12 5v14M5 12h14',
  edit: 'M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4',
  trash: 'M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3',
  external: 'M14 4h6v6M20 4l-9 9M18 14v6H4V6h6',
  close: 'M6 6l12 12M18 6L6 18',
  check: 'M5 12.5l4.5 4.5L19 7.5',
  chevronRight: 'M9 6l6 6-6 6',
  chevronDown: 'M6 9l6 6 6-6',
  arrowRight: 'M5 12h14M13 6l6 6-6 6',
  arrowLeft: 'M19 12H5M11 6l-6 6 6 6',
  collapse: 'M4 4h16v16H4zM9 4v16M15 10l-2 2 2 2',
  expand: 'M4 4h16v16H4zM9 4v16M13 10l2 2-2 2',
  alert: 'M12 4l9 16H3zM12 10v4M12 17v.5',
  lock: 'M6 11h12v10H6zM8.5 11V8a3.5 3.5 0 017 0v3',
  upload: 'M12 16V4M7 9l5-5 5 5M4 16v4h16v-4',
  file: 'M14 3H6v18h12V7zM14 3v4h4',
  skip: 'M5 12h11M12 7l5 5-5 5M19 6v12',
  retire: 'M12 21a9 9 0 100-18 9 9 0 000 18zM5.6 5.6l12.8 12.8',
  info: 'M12 21a9 9 0 100-18 9 9 0 000 18zM12 11v5.5M12 7.5v.5',
} as const

export type IconName = keyof typeof paths

export default function Icon({ name, size = 18, label }: { name: IconName; size?: number; label?: string }) {
  return <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}
    strokeLinecap="round" strokeLinejoin="round" role={label ? 'img' : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
    <path d={paths[name]} />
  </svg>
}
