/**
 * Letter-by-letter conversion of Hebrew-script spellings of Arabic names into Arabic script.
 *
 * The legacy reference file writes Arabic names with Hebrew letters (e.g. "ג'סאן" for جسان). This is a
 * display aid only: it is lossy (Hebrew has no distinct letters for ص/س, ط/ت, ض/د ...), so the result is
 * always presented as an automatic suggestion that a person must check against the stone. It is never
 * stored by itself; the original Hebrew stays in the database.
 */

const BASE: Record<string, string> = {
  א: "ا", ב: "ب", ג: "ج", ד: "د", ה: "ه", ו: "و", ז: "ز", ח: "ح", ט: "ط", י: "ي",
  כ: "ك", ך: "ك", ל: "ل", מ: "م", ם: "م", נ: "ن", ן: "ن", ס: "س", ע: "ع", פ: "ف",
  ף: "ف", צ: "ص", ץ: "ص", ק: "ق", ר: "ر", ש: "ش", ת: "ت",
};
/** Letter + geresh (ג' ח' ...) is how Hebrew spelling marks the extra Arabic letters. */
const WITH_GERESH: Record<string, string> = {
  ג: "ج", ח: "خ", ד: "ذ", ט: "ظ", ז: "ظ", צ: "ض", ץ: "ض", ע: "غ", ת: "ث", כ: "خ", ך: "خ", פ: "ب", ף: "ب",
};
const GERESH = /['’׳`]/;
const HEBREW_LETTER = /[א-ת]/;
const POINTS = /[֑-ׇ]/g; // niqqud and cantillation marks

export const containsHebrew = (s: string) => HEBREW_LETTER.test(s);

export function hebrewToArabic(text: string): string {
  const src = text.normalize("NFC").replace(POINTS, "");
  let out = "";
  for (let i = 0; i < src.length; i++) {
    const ch = src[i];
    if (ch === "ײ" || ch === "װ") {
      out += ch === "ײ" ? "يي" : "و"; // rare ligatures
      continue;
    }
    const base = BASE[ch];
    if (!base) {
      out += ch === "־" ? "-" : ch; // maqaf, spaces, punctuation, Latin and digits stay as typed
      continue;
    }
    if (i + 1 < src.length && GERESH.test(src[i + 1])) {
      out += WITH_GERESH[ch] ?? base;
      i++;
    } else {
      out += base;
    }
  }
  return out;
}

/** Items that are people's names (the only ones converted: places, epitaphs and dates are not). */
export function isNameItem(label: string, target: string): boolean {
  return target === "full_name" || /\b(name|father|mother|maiden|nickname)\b/i.test(label);
}
