// Example questions on the welcome screen, unchanged from src/ui/mock.js (window.EXAMPLES).
// `group`: "answer" = answered from the documents, "edge" = not documented, out of scope or clarify.

export interface Example {
  id?: string;
  group: "answer" | "edge";
  lang: string;
  q: string;
}

export const EXAMPLES: readonly Example[] = [
  { id: "FS-003", group: "answer", lang: "de", q: "Bis zu welcher Länge gibt es die BS-6,1 und welche Materialnummer hat die 300 mm?" },
  { id: "FS-004", group: "answer", lang: "en", q: "What is the difference between isofast, isotak and isoweld?" },
  { group: "answer", lang: "en", q: "Which sleeves and screws are used on steel deck, concrete and timber?" },
  { group: "answer", lang: "de", q: "Welche Materialnummer hat die BS-6,1×320?" },
  { id: "FS-017", group: "edge", lang: "de", q: "Was kostet die BS-6,1×100 pro 100 Stück?" },
  { group: "edge", lang: "de", q: "Passt die Tülle auf unsere Schraube?" },
  { group: "edge", lang: "en", q: "Does SFS supply insulation boards?" },
  { group: "edge", lang: "en", q: "Can you calculate the wind load for my roof?" },
];
