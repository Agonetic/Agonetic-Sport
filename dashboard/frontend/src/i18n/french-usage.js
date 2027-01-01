/** A written date as French says the first of a month, « 1er janvier », where Intl writes « 1 janvier ». */
export const firstOfMonth = (text, locale) =>
  locale.startsWith("fr") ? text.replace(/(^|\s)1(?=\s\p{L})/u, "$11er") : text;

/** « de » before a club's name, as French joins them: « du Havre », « d’Auxerre », « du Paris Saint-Germain ». */
export const joinedDe = (text, locale) =>
  locale.startsWith("fr")
    ? text
        .replace(/\bde Le /, "du ")
        .replace(/\bde Les /, "des ")
        .replace(/\bde (?=Paris Saint-Germain)/, "du ")
        .replace(/\bde (?=[AEIOUÉÈ])/, "d’")
    : text;
