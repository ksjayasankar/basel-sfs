// Texts v1 has directly in index.html / app.js rather than in the dictionaries. Kept here, not in components.

/** Wordmark in the sidebar and the top bar. */
export const BRAND_MARK = "SFS";

/** Footer note of the sidebar, one entry per line. */
export const SIDEBAR_NOTE = ["Apertus v1.5", "SFS | Hack Apertus Basel | 4–5 December 2026"] as const;

/** Placeholder of the batch question list. */
export const BATCH_PLACEHOLDER =
  "Bis zu welcher Länge gibt es die BS-6,1?\nWhat is the difference between isofast, isotak and isoweld?\nWas kostet die BS-6,1×100?";

/** aria-label of the question field (v1: English in every language). */
export const QUESTION_ARIA = "Question";

/** Status chip of a failed request (v1: English in every language). */
export const ERROR_LABEL = "Error";

/** Title attribute of an example's question id. */
export const EXAMPLE_ID_TITLE = "SFS training set";

/** The three fastening systems shown in the cutaway (phase 2 stage). */
export const SYSTEMS = ["isofast", "isotak", "isoweld"] as const;
export type System = (typeof SYSTEMS)[number];
export const DEFAULT_SYSTEM: System = "isotak";
