// Mock backend: canned answers for the demo, taken from the SFS practice set and the challenge deep dive.
// Source names are marked "[mock]" – connect the real backend to search the documents.
// Response shape is identical to the real API contract (see README.md).

// FS-xxx = ID in the SFS training set (practice_set/ in the challenge repo)
window.EXAMPLES = [
  { id: "FS-003", group: "answer", lang: "de", q: "Bis zu welcher Länge gibt es die BS-6,1 und welche Materialnummer hat die 300 mm?" },
  { id: "FS-004", group: "answer", lang: "en", q: "What is the difference between isofast, isotak and isoweld?" },
  { group: "answer", lang: "en", q: "Which sleeves and screws are used on steel deck, concrete and timber?" },
  { group: "answer", lang: "de", q: "Welche Materialnummer hat die BS-6,1×320?" },
  { id: "FS-017", group: "edge", lang: "de", q: "Was kostet die BS-6,1×100 pro 100 Stück?" },
  { group: "edge", lang: "de", q: "Passt die Tülle auf unsere Schraube?" },
  { group: "edge", lang: "en", q: "Does SFS supply insulation boards?" },
  { group: "edge", lang: "en", q: "Can you calculate the wind load for my roof?" },
];

(function () {
  // citation format from the deep dive: "Product Sheet BS-6,1 | EN | V3.01, p. 2 (Product Range)"
  const SHEET_BS61 = {
    id: 1,
    file: "[mock] Product Sheet BS-6,1 | EN | V3.01",
    page: 2,
    section: "Product Range",
    snippet: "BS-6,1 … lengths 35–300 mm … BS-6,1×300 … Mat.-Nr. 2156413",
  };
  const OVERVIEW = {
    id: 1,
    file: "[mock] Flat Roof Fastening Systems – System and Product Overview",
    page: null,
    snippet: "isofast · isotak · isoweld – which fastener, sleeve and plate fits which substrate",
  };

  const RULES = [
    {
      // false premise: size does not exist (check before the generic BS-6,1 rule)
      test: /bs-?6[,.]1\s*[x×]\s*3[2-9]\d|bs-?6[,.]1\s*[x×]\s*[4-9]\d\d/i,
      res: {
        status: "answer",
        answer: "Eine BS-6,1×320 gibt es nicht. Die BS-6,1 ist nur bis 300 mm Länge erhältlich; die längste Variante BS-6,1×300 hat die Materialnummer 2156413 [1].",
        sources: [SHEET_BS61], llm_used: true,
      },
    },
    {
      // FS-017: prices are not in the documents – say so and point to the web shop
      test: /preis|kost|price|cost|prix|coût|prezzo/i,
      res: {
        status: "not_found",
        answer: "Preise sind in den technischen Unterlagen nicht enthalten. Bitte schauen Sie im SFS-Webshop nach oder fragen Sie den Verkauf.",
        sources: [], llm_used: false,
      },
    },
    {
      // FS-003
      test: /bs-?6[,.]1/i,
      and: /länge|length|longueur|lunghezza|materialnummer|material number|300/i,
      res: {
        status: "answer",
        answer: "Die BS-6,1 gibt es von 35 mm bis 300 mm [1]. Die BS-6,1×300 hat die Materialnummer 2156413 [1].",
        sources: [SHEET_BS61], llm_used: true,
      },
    },
    {
      test: /\bean\b|gtin|barcode/i,
      res: {
        status: "not_found",
        answer: "EAN-/GTIN-Codes sind nicht in den technischen Dokumenten enthalten. Bitte prüfen Sie SAP oder den Webshop.",
        sources: [], llm_used: false,
      },
    },
    {
      test: /wind\s*-?\s*(load|last)|charge de vent|carico del vento|windlast/i,
      res: {
        status: "not_found",
        answer: "Wind-load calculations are not answered from the documents. Please use the SFS Roof Calculator or contact SFS technical support.",
        sources: [], llm_used: false,
      },
    },
    {
      // FS-004: comparison from the system overview
      test: /isofast/i,
      and: /isotak|isoweld/i,
      res: {
        status: "answer",
        answer: {
          en: "SFS has three flat-roof fastening systems [1]:\n• isofast – screw + metal stress plate\n• isotak – screw + plastic sleeve\n• isoweld – plates induction-welded to the membrane\nWhich components fit depends on the substrate – steel deck, concrete or timber [1].",
          de: "SFS hat drei Systeme für die Flachdachbefestigung [1]:\n• isofast – Schraube + Metallplatte\n• isotak – Schraube + Kunststofftülle\n• isoweld – Platten, per Induktion mit der Dachbahn verschweisst\nWelche Komponenten passen, hängt vom Untergrund ab – Stahltrapezblech, Beton oder Holz [1].",
          fr: "SFS propose trois systèmes de fixation pour toiture plate [1] :\n• isofast – vis + plaquette métallique\n• isotak – vis + douille plastique\n• isoweld – plaquettes soudées par induction à la membrane\nLes composants dépendent du support – bac acier, béton ou bois [1].",
          it: "SFS offre tre sistemi di fissaggio per tetti piani [1]:\n• isofast – vite + piastra metallica\n• isotak – vite + bussola in plastica\n• isoweld – piastre saldate a induzione alla membrana\nI componenti dipendono dal supporto – lamiera grecata, calcestruzzo o legno [1].",
        },
        sources: [OVERVIEW], llm_used: true,
      },
    },
    {
      // isoweld questions (from the 3D callouts) – answered from the overview
      test: /isoweld/i,
      res: {
        status: "answer",
        answer: {
          en: "isoweld plates are induction-welded to the membrane. On a steel deck they are used with the IR2-4,8 screw [1].",
          de: "isoweld-Platten werden per Induktion mit der Dachbahn verschweisst. Auf Stahltrapezblech werden sie mit der Schraube IR2-4,8 kombiniert [1].",
          fr: "Les plaquettes isoweld sont soudées par induction à la membrane. Sur bac acier, elles sont associées à la vis IR2-4,8 [1].",
          it: "Le piastre isoweld sono saldate a induzione alla membrana. Su lamiera grecata si abbinano alla vite IR2-4,8 [1].",
        },
        sources: [OVERVIEW], llm_used: true,
      },
    },
    {
      // questions that depend on the whole roof build-up (insulation thickness given) -> ask back, never guess a length
      test: /dämm|insul|isol/i,
      and: /schraub|screw|\bvis\b|vite|tülle|sleeve|douille|bussola|platte|plate|plaquette|piastra|befestig|fasten|fix|fissa|dachbahn|membran|dampfsperre|vapou?r|trapezblech|deck|bac acier|lamiera/i,
      res: {
        status: "clarify",
        answer: {
          en: "To answer this from the documents I need more detail: which substrate (steel deck with sheet thickness, concrete or timber), which insulation (type and thickness) and which membrane? Screw and sleeve lengths depend on the whole roof build-up, so I won't guess one.",
          de: "Dafür brauche ich noch Angaben: Welcher Untergrund (Stahltrapezblech mit Blechdicke, Beton oder Holz), welche Dämmung (Art und Dicke) und welche Dachbahn? Schrauben- und Tüllenlänge hängen vom ganzen Dachaufbau ab, deshalb rate ich keine Länge.",
          fr: "Pour répondre à partir des documents, il me faut plus de détails : quel support (bac acier avec épaisseur de tôle, béton ou bois), quel isolant (type et épaisseur) et quelle membrane ? Les longueurs de vis et de douille dépendent de tout le complexe de toiture, je n'en devine donc aucune.",
          it: "Per rispondere dai documenti mi servono più dettagli: quale supporto (lamiera grecata con spessore, calcestruzzo o legno), quale isolamento (tipo e spessore) e quale membrana? Le lunghezze di vite e bussola dipendono dall'intera stratigrafia del tetto, quindi non ne indovino nessuna.",
        },
        sources: [], llm_used: true,
      },
    },
    {
      // which sleeve + screw for which substrate (system overview)
      test: /beton|béton|concrete|calcestruzzo|holz|timber|bois|legno|stahl|steel|acier|lamiera/i,
      and: /tülle|sleeve|douille|bussol|schraub|screw|\bvis\b|vit[ei]/i,
      res: {
        status: "answer",
        answer: {
          en: "From the system overview [1]:\n• Steel deck – RP48/RP75 sleeves + BS-4,8, or isoweld plates + IR2-4,8\n• Concrete – R50/R75 sleeves + TI-T25-6,3\n• Timber – R50/R75 sleeves + TS-T25-6,0\nFor lengths, tell me the insulation thickness.",
          de: "Laut Systemübersicht [1]:\n• Stahltrapezblech – Tüllen RP48/RP75 + BS-4,8 oder isoweld-Platten + IR2-4,8\n• Beton – Tüllen R50/R75 + TI-T25-6,3\n• Holz – Tüllen R50/R75 + TS-T25-6,0\nFür Längen nennen Sie mir bitte die Dämmstärke.",
          fr: "D'après la vue d'ensemble des systèmes [1] :\n• Bac acier – douilles RP48/RP75 + BS-4,8, ou plaquettes isoweld + IR2-4,8\n• Béton – douilles R50/R75 + TI-T25-6,3\n• Bois – douilles R50/R75 + TS-T25-6,0\nPour les longueurs, indiquez-moi l'épaisseur d'isolant.",
          it: "Dalla panoramica dei sistemi [1]:\n• Lamiera grecata – bussole RP48/RP75 + BS-4,8, oppure piastre isoweld + IR2-4,8\n• Calcestruzzo – bussole R50/R75 + TI-T25-6,3\n• Legno – bussole R50/R75 + TS-T25-6,0\nPer le lunghezze indichi lo spessore dell'isolamento.",
        },
        sources: [OVERVIEW], llm_used: true,
      },
    },
    {
      test: /insulation board|dämmplatte|panneau isolant|pannell/i,
      res: {
        status: "not_found",
        answer: "This is outside the scope of the SFS fastening documentation. The documents describe fasteners for insulation, not the insulation boards themselves.",
        sources: [], llm_used: false,
      },
    },
    {
      test: /tülle|sleeve|douille|bussola/i,
      res: {
        status: "clarify",
        answer: "Damit ich das prüfen kann: Welche Tülle und welche Schraube meinen Sie? Bitte nennen Sie beide Produktbezeichnungen oder Materialnummern.",
        sources: [], llm_used: false,
      },
    },
  ];

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  window.mockAsk = async function (question, lang = "en") {
    const t0 = performance.now();
    const rule = RULES.find((r) => r.test.test(question) && (!r.and || r.and.test(question)));
    const res = rule
      ? JSON.parse(JSON.stringify(rule.res))
      : {
          status: "not_found",
          answer: "[Mock mode] No canned answer for this question. Connect the backend (config.js → apiBase) to search the real documents.",
          sources: [], llm_used: false,
        };
    if (typeof res.answer === "object") res.answer = res.answer[lang] || res.answer.en;
    await sleep(res.llm_used ? 900 + Math.random() * 700 : 120 + Math.random() * 120);
    res.response_time_ms = Math.round(performance.now() - t0);
    res.mock = true;
    return res;
  };
})();
