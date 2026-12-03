// The icons of the length buttons of the editor: notes, and the rests of the same values.

/** A note from whole (0) to 32nd (5). */
export function noteIcon(kind: number): string {
  const hollow = kind < 2;
  const head = `<ellipse cx="7" cy="19" rx="4.6" ry="3.3" transform="rotate(-20 7 19)" ${hollow ? 'fill="none" stroke="currentColor" stroke-width="1.8"' : 'fill="currentColor"'}/>`;
  const stem = kind > 0 ? '<path d="M11.2 18V3" stroke="currentColor" stroke-width="1.5" fill="none"/>' : "";
  let flags = "";
  for (let f = 0; f < kind - 2; f++) flags += `<path d="M11.2 ${3 + f * 4.2}c.4 3 4.6 3.6 3.8 7.4" stroke="currentColor" stroke-width="1.6" fill="none"/>`;
  return `<svg viewBox="0 0 18 24" aria-hidden="true">${head}${stem}${flags}</svg>`;
}

/** Rests from whole to 32nd, drawn like the notes' icons. */
export function restIcon(kind: number): string {
  const ink = 'fill="currentColor"';
  let body: string;
  if (kind === 0) body = `<path d="M2 8h14" stroke="currentColor" stroke-width="1.2"/><rect x="5" y="8" width="8" height="4" ${ink}/>`;
  else if (kind === 1) body = `<path d="M2 14h14" stroke="currentColor" stroke-width="1.2"/><rect x="5" y="10" width="8" height="4" ${ink}/>`;
  else if (kind === 2) body = '<path d="M7 3l4.5 5-3 3.6 4 4.4c-2.4-1-4.6-.4-3.5 3.6-3.2-2.6-1.4-6 1.6-4.5L6.4 11l3.2-3.8z" fill="currentColor"/>';
  else {
    body = "";
    const flags = kind - 2;
    for (let f = 0; f < flags; f++) {
      const y = 4 + f * 5;
      body += `<circle cx="${7 - f * 1.2}" cy="${y + 1.4}" r="1.9" ${ink}/><path d="M${7 - f * 1.2} ${y + 3}c2 .6 4 .2 5.6-${f ? 1.8 : 2}" stroke="currentColor" stroke-width="1.4" fill="none"/>`;
    }
    body += `<path d="M13 3 ${8 - flags} 21" stroke="currentColor" stroke-width="1.5" fill="none"/>`;
  }
  return `<svg viewBox="0 0 18 24" aria-hidden="true">${body}</svg>`;
}
