// Helpers for mixed English/Urdu text: right-to-left props for Urdu, and Mixed, which keeps English runs left-to-right.
import { isUrdu } from "./meta";

// Mixed English and Urdu text. An Urdu line is laid out right to left, but a run of English inside it (a case
// name such as "Kamran v. Mehwish", a number, "FIR") must keep its own left-to-right order and must not pull the
// punctuation or the neighbouring Urdu words out of place. Each Latin run is wrapped in a left-to-right <bdi> element
// (an isolate), which makes it behave as one unit inside the right-to-left line.
// A run starts and ends with a letter, digit or ")" and may contain spaces, dots, commas, hyphens, slashes,
// colons, brackets and apostrophes in between; the Urdu full stop (U+06D4) and Urdu words end it.
const LATIN_RUN = /[A-Za-z0-9](?:[A-Za-z0-9 .,'’&\-/:()]*[A-Za-z0-9)])?/g;

/** Props that lay a piece of text out in its own direction. */
export const dirProps = (text) => (isUrdu(text) ? { dir: "rtl", lang: "ur" } : {});

/**
 * The text to display. English text is returned unchanged. In an Urdu line every Latin run becomes its own
 * left-to-right <bdi> element (an isolate) with a little room on each side: the Nastaliq letters lean over
 * their neighbours, and without the room they touch the English word.
 */
export function Mixed({ text }) {
  if (!isUrdu(text)) return text;
  const out = [];
  let last = 0;
  for (const m of text.matchAll(LATIN_RUN)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(<bdi key={m.index} dir="ltr" className="px-1" data-latin="">{m[0]}</bdi>);
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}
