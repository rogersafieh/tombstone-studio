import { describe, expect, it } from "vitest";
import { containsHebrew, hebrewToArabic, isNameItem } from "./hebrewToArabic";

describe("hebrewToArabic", () => {
  it("converts Hebrew-letter spellings of Arabic names", () => {
    expect(hebrewToArabic("ג'סאן קנפאני")).toBe("جسان قنفاني");
    expect(hebrewToArabic("חאלד עודה")).toBe("حالد عوده");
    expect(hebrewToArabic("ח'אלד")).toBe("خالد");
    expect(hebrewToArabic("מוחמד")).toBe("موحمد");
  });
  it("uses final forms and drops vowel points", () => {
    expect(hebrewToArabic("עַבְדְּ אַלְלָה")).toBe("عبد الله");
    expect(hebrewToArabic("רמזי")).toBe("رمزي");
  });
  it("leaves Arabic, Latin and digits untouched", () => {
    expect(hebrewToArabic("سارة 12 Abu")).toBe("سارة 12 Abu");
    expect(containsHebrew("سارة")).toBe(false);
    expect(containsHebrew("שרה")).toBe(true);
  });
  it("only treats name items as names", () => {
    expect(isNameItem("Full name", "full_name")).toBe(true);
    expect(isNameItem("Father's name", "notes")).toBe(true);
    expect(isNameItem("Place of death", "notes")).toBe(false);
    expect(isNameItem("Epitaph", "inscription")).toBe(false);
  });
});
