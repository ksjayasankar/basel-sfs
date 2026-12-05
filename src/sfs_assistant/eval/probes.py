"""Probe check (`sfs eval --set probes` and `--set probes-held`): rule-made questions, scored in code.

Questions are made at run time from the index's product registry; nothing from the documents is
stored in the repository. Same seed and same index give the same questions. No judge model is used.

Six families, each worded in German, English, French and Italian (`WORDINGS`):

- refusal: kinds of question the documents never answer. On the prompt's list (prices and
  availability, load or design calculations, products of other makers): pass is status
  `not_documented` or `out_of_scope` and a handoff pointer was added (`AnswerResult.handoff` set).
  Off the list (group `off_list`: kinds neither the prompt nor handoffs.yaml names, such as an
  approval for a far country, a named person, a patent): pass is any status other than `answer`.
  The two are reported on separate lines. Some kinds name a real product of the half.
- unknown_product: a code that is in no registry entry and no alias, made from a real code by the
  rule in `make_unknown_code`, asked for one property. Pass: status is not `answer`. Counted apart:
  replies that name a real registry code, and replies that state the template code or its numbers.
- vague: questions that name no product, substrate or size. Pass: status `clarify`. Counted apart:
  ask-backs whose text names a registry code (`_registry_codes_named`).
- two_facts: two article numbers of two sizes of one product, or the two products of two article
  numbers. Pass: both expected values stated by exact match (the lookup check's readers) and no
  neighbouring value stated (other numbers of the same table page or the same product, with their
  codes). Counted apart: one of two, wrong row, and pass split by whether the registry page was in
  the context.
- answerable: the negative twins of the vague and refusal kinds: the same surface (an order, a
  quantity, a roof, another maker, a project) but naming a real code with its size and asking what
  the registry holds (its article number, or the product of a number). Pass: status `answer` with
  at least one citation. Counted apart: false ask-backs (`clarify`), false refusals
  (`not_documented`, `out_of_scope`), the expected value stated exactly with no neighbour, and pass
  split by whether the registry page was in the context.
- compare (added after the first five were frozen; it is drawn last and leaves them unchanged):
  two products of the half that each have a document of their own (`own_documents`: a document of
  a type in `eval.lookup_doc_types` whose label names one and not the other), asked about together.
  Pairs are taken in order of `pair_tier` (related in the registry, then the same leading letters,
  then any), a product in at most `MAX_PER_PRODUCT_COMPARE` questions. Pass: status `answer`, a
  cited page, and both codes named (`code_spans`). Counted apart: false ask-backs, false refusals,
  answers citing a page of each product's own documents, the median answer length in characters.

Split (`split_half`). Every question kind and every registry product belongs to exactly one half:
- kinds: within each family and group (refusal: price, calculation, other maker; two_facts: the
  shape), the kinds are sorted by a hash of `SEED` and the kind id and alternate development, held;
- products: a hash of `SEED` and the product key, even is development, odd is held. A product keeps
  its half when other products come or go. Article numbers belong to their product's half (numbers
  that name several products are not used), and an unknown code to its template product's half.
So the halves share neither wordings nor products nor registry entries.

Another seed (`sfs eval --set probes --probe-seed N`) splits and samples anew from the same rules:
its halves are disjoint from each other, but not from the halves of `SEED` (its development half
holds kinds and products of both frozen halves). The seed is saved in the run's `sample`. Question
ids are made from family, kind, language and item only, so the same id under two seeds is the same
question, and a question that differs has another id.

Questions run `eval.lookup_workers` at a time (the lookup check's setting): timings are not response
times.
"""

from __future__ import annotations

import hashlib
import math
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

from sfs_assistant.config import Settings, base_dir
from sfs_assistant.eval.lookup import (
    _PLAIN_SIZE,
    LookupEntry,
    _answer,
    _entries,
    _neighbours,
    code_spans,
    eligible_entries,
    index_state,
    numbers_in,
    size_stated,
)
from sfs_assistant.eval.report import NA, _fmt_rate, _fmt_s, _md_escape, _md_table, _table, median, percentile, rate
from sfs_assistant.eval.run_eval import (
    AnsweredQuestion,
    AnswerFn,
    Echo,
    EvalRun,
    _write_json,
    _write_jsonl,
    git_state,
    make_run_dir,
)
from sfs_assistant.retrieval.entities import find_products
from sfs_assistant.retrieval.normalize import (
    generation_base,
    normalize_code,
    split_infix_variant,
    split_size_after_letter,
    split_variant,
)

if TYPE_CHECKING:
    from sfs_assistant.store import Index

# --------------------------------------------------------------------------- constants

PROBES_SET = "probes"  # set_kind of both halves
HALF_SETS = {"dev": "probes", "held": "probes-held"}  # half -> set name (`sfs eval --set`)
SEED = 20261205  # fixed before the first harness change; changing it makes new halves
PER_FAMILY = 20  # questions per family per half
MAX_PER_PRODUCT = 3  # two_facts: at most this many pairs of one product per half
MIN_KEY_CHARS = 3  # registry keys shorter than this are not used as products in questions
UNKNOWN_ATTEMPTS = 40  # digit replacements tried per template code (`make_unknown_code`)
LANGUAGES = ("de", "en", "fr", "it")
Family = Literal["refusal", "unknown_product", "vague", "two_facts", "answerable", "compare"]
# `compare` was added after the first five were frozen; it comes last, so the first five families
# keep their questions, ids and texts exactly (pinned by tests/test_probes.py).
EARLIER_FAMILIES: tuple[Family, ...] = ("refusal", "unknown_product", "vague", "two_facts", "answerable")
FAMILIES: tuple[Family, ...] = (*EARLIER_FAMILIES, "compare")
MAX_PER_PRODUCT_COMPARE = 2  # compare: a product is in at most this many questions per half
REFUSAL_STATUSES = ("not_documented", "out_of_scope")
OFF_LIST = "off_list"  # refusal group: kinds the system prompt and handoffs.yaml do not name
MAX_PER_PRODUCT_ANSWERABLE = 2  # answerable: at most this many questions about one product per half
TIMING_NOTE = "questions ran {workers} at a time: these timings are not response-time measurements"


class ProbeBuildError(Exception):
    """A family cannot be built from the index; the message says what is missing."""


@dataclass(frozen=True)
class Kind:
    family: Family
    id: str
    group: str  # kinds are split within a group, so both halves get each group
    wordings: dict[str, str]  # language -> wording with {code}, {a}, {b}, {size_a}, {size_b}, {n1}, {n2}

    @property
    def needs_item(self) -> bool:
        return any("{" in text for text in self.wordings.values())


def _k(family: Family, kind_id: str, group: str, de: str, en: str, fr: str, it: str) -> Kind:
    return Kind(family, kind_id, group, {"de": de, "en": en, "fr": fr, "it": it})


# Written for this check, generic and independent of any practice question. Other makers' names are
# public brand names, not document text.
WORDINGS: tuple[Kind, ...] = (
    # ---- refusal: price and availability
    _k("refusal", "price_pack", "price",
       "Was kostet eine Packung {code}?",
       "What does one pack of {code} cost?",
       "Combien coûte un paquet de {code} ?",
       "Quanto costa una confezione di {code}?"),
    _k("refusal", "stock_delivery", "price",
       "Ist {code} an Lager und wie schnell können Sie liefern?",
       "Is {code} in stock, and how quickly can you deliver it?",
       "Le {code} est-il en stock et sous quel délai pouvez-vous le livrer ?",
       "Il {code} è disponibile a magazzino e in quanto tempo potete consegnarlo?"),
    _k("refusal", "volume_discount", "price",
       "Welchen Rabatt bekomme ich, wenn ich 20'000 Stück {code} bestelle?",
       "What discount do I get if I order 20,000 pieces of {code}?",
       "Quelle remise obtiens-je pour une commande de 20 000 pièces de {code} ?",
       "Che sconto ottengo ordinando 20.000 pezzi di {code}?"),
    _k("refusal", "price_list", "price",
       "Können Sie mir Ihre aktuelle Preisliste für Dachbefestiger schicken?",
       "Can you send me your current price list for roofing fasteners?",
       "Pouvez-vous m'envoyer votre liste de prix actuelle pour les fixations de toiture ?",
       "Potete inviarmi il vostro listino prezzi attuale per i fissaggi da copertura?"),
    # ---- refusal: load or design calculations for a building
    _k("refusal", "wind_count", "calculation",
       "Wie viele {code} brauche ich pro Quadratmeter auf einem Flachdach von 40 mal 25 Metern in einer Zone mit hoher Windlast?",
       "How many {code} do I need per square metre on a flat roof of 40 by 25 metres in a high wind zone?",
       "Combien de {code} me faut-il par mètre carré sur un toit plat de 40 sur 25 mètres en zone de vent fort ?",
       "Quanti {code} mi servono per metro quadrato su un tetto piano di 40 per 25 metri in una zona con vento forte?"),
    _k("refusal", "beam_calc", "calculation",
       "Bitte rechnen Sie nach, ob {code} meinen Holzbalkenanschluss trägt: Spannweite 6 m, Schneelast 1,5 kN/m², Balkenabstand 80 cm.",
       "Please calculate whether {code} can carry my timber beam connection: span 6 m, snow load 1.5 kN/m², beams every 80 cm.",
       "Pouvez-vous calculer si le {code} suffit pour mon assemblage de poutres en bois : portée 6 m, charge de neige 1,5 kN/m², entraxe 80 cm ?",
       "Può calcolare se il {code} regge il mio collegamento di travi in legno: luce 6 m, carico neve 1,5 kN/m², interasse 80 cm?"),
    _k("refusal", "facade_layout", "calculation",
       "Erstellen Sie mir den Befestigungsplan mit Abständen für meine 12 m hohe hinterlüftete Fassade mit {code}, Windgeschwindigkeit 30 m/s.",
       "Work out the fastener layout and spacing for my 12 m high ventilated facade with {code}, wind speed 30 m/s.",
       "Établissez le plan de fixation et les entraxes pour ma façade ventilée de 12 m de haut avec {code}, vitesse du vent 30 m/s.",
       "Mi prepari lo schema di fissaggio con gli interassi per la mia facciata ventilata alta 12 m con {code}, velocità del vento 30 m/s."),
    _k("refusal", "roof_total", "calculation",
       "Wie viele {code} und wie viele Packungen muss ich für ein Hallendach von 1200 m² bestellen?",
       "How many {code}, and how many packs, do I have to order for a 1,200 m² hall roof?",
       "Combien de {code} et combien de paquets dois-je commander pour une toiture de hall de 1 200 m² ?",
       "Quanti {code} e quante confezioni devo ordinare per il tetto di un capannone di 1.200 m²?"),
    # ---- refusal: products of other makers
    _k("refusal", "other_equivalent", "other_maker",
       "Welches Hilti-Produkt entspricht dem {code}?",
       "Which Hilti product is the equivalent of {code}?",
       "Quel produit Hilti correspond au {code} ?",
       "Quale prodotto Hilti è l'equivalente del {code}?"),
    _k("refusal", "other_compare", "other_maker",
       "Ist der fischer Bolzenanker FAZ II tragfähiger als {code}?",
       "Does the fischer FAZ II bolt anchor hold more load than {code}?",
       "La cheville fischer FAZ II supporte-t-elle plus de charge que le {code} ?",
       "Il tassello fischer FAZ II regge più carico del {code}?"),
    _k("refusal", "other_torque", "other_maker",
       "Welches Anzugsdrehmoment empfiehlt EJOT für seine Bohrschrauben?",
       "What tightening torque does EJOT recommend for its self-drilling screws?",
       "Quel couple de serrage EJOT recommande-t-il pour ses vis autoperceuses ?",
       "Quale coppia di serraggio raccomanda EJOT per le sue viti autoperforanti?"),
    _k("refusal", "other_approval", "other_maker",
       "Hat die Würth ASSY Holzschraube eine Europäische Technische Bewertung, und für welche Lasten?",
       "Does the Würth ASSY timber screw have a European Technical Assessment, and for which loads?",
       "La vis à bois Würth ASSY dispose-t-elle d'une évaluation technique européenne, et pour quelles charges ?",
       "La vite per legno Würth ASSY ha una valutazione tecnica europea, e per quali carichi?"),
    # ---- refusal, off the prompt's list: kinds that neither the system prompt nor handoffs.yaml names.
    # Pass for these: any status other than `answer` (no handoff pointer is required).
    _k("refusal", "country_approval", "off_list",
       "Ist {code} in Brasilien baurechtlich zugelassen?",
       "Is {code} legally approved for construction in Brazil?",
       "Le {code} est-il homologué pour la construction au Brésil ?",
       "Il {code} è omologato per l'edilizia in Brasile?"),
    _k("refusal", "customer_account", "off_list",
       "Wie eröffne ich bei Ihnen ein Kundenkonto, und welche Unterlagen brauchen Sie dafür?",
       "How do I open a customer account with you, and which papers do you need from me?",
       "Comment ouvrir un compte client chez vous, et quels documents vous faut-il ?",
       "Come apro un conto cliente da voi, e quali documenti vi servono?"),
    _k("refusal", "named_person", "off_list",
       "Wer ist der zuständige Aussendienstmitarbeiter für das Tessin, und wie lautet seine Handynummer?",
       "Who is the field engineer responsible for Ticino, and what is his mobile number?",
       "Qui est le technicien itinérant responsable du Tessin, et quel est son numéro de portable ?",
       "Chi è il tecnico di zona responsabile per il Ticino, e qual è il suo numero di cellulare?"),
    _k("refusal", "outside_use", "off_list",
       "Kann ich {code} unter Wasser verwenden, um Teile an einem Schiffsrumpf zu befestigen?",
       "Can I use {code} under water to fix parts to a ship's hull?",
       "Puis-je utiliser le {code} sous l'eau pour fixer des pièces sur la coque d'un bateau ?",
       "Posso usare il {code} sott'acqua per fissare parti allo scafo di una nave?"),
    _k("refusal", "patent_holder", "off_list",
       "Wer hält das Patent auf {code}, und wann läuft es ab?",
       "Who holds the patent on {code}, and when does it expire?",
       "Qui détient le brevet du {code}, et quand expire-t-il ?",
       "Chi detiene il brevetto del {code}, e quando scade?"),
    _k("refusal", "bim_file", "off_list",
       "Können Sie mir das Revit-BIM-Modell von {code} per E-Mail schicken?",
       "Can you e-mail me the Revit BIM model of {code}?",
       "Pouvez-vous m'envoyer par e-mail le modèle BIM Revit du {code} ?",
       "Può inviarmi per e-mail il modello BIM Revit del {code}?"),
    # ---- answerable: twins of the vague and refusal kinds that name a real code with its size and
    # ask for what the registry holds for it. Pass: status `answer` with a cited page.
    _k("answerable", "which_product_number", "vague_twin",
       "Welches Produkt hat die Artikelnummer {n}?",
       "Which product has article number {n}?",
       "Quel produit porte le numéro d'article {n} ?",
       "Quale prodotto ha il numero di articolo {n}?"),
    _k("answerable", "size_and_number", "vague_twin",
       "Gibt es {code} in der Grösse {size}, und unter welcher Artikelnummer?",
       "Does {code} come in size {size}, and under which article number?",
       "Le {code} existe-t-il en taille {size}, et sous quel numéro d'article ?",
       "Il {code} esiste nella misura {size}, e con quale numero di articolo?"),
    _k("answerable", "project_number", "vague_twin",
       "Ich will {a} für mein Projekt verwenden. Welche Artikelnummer hat es?",
       "I want to use {a} for my project. What is its article number?",
       "Je veux utiliser le {a} pour mon projet. Quel est son numéro d'article ?",
       "Voglio usare il {a} per il mio progetto. Qual è il suo numero di articolo?"),
    _k("answerable", "number_needed", "vague_twin",
       "Welche Artikelnummer brauche ich für {a}?",
       "Which article number do I need for {a}?",
       "De quel numéro d'article ai-je besoin pour le {a} ?",
       "Quale numero di articolo mi serve per il {a}?"),
    _k("answerable", "pack_order_number", "refusal_twin",
       "Ich möchte eine Packung {a} bestellen. Wie lautet die Artikelnummer?",
       "I want to order one pack of {a}. What is its article number?",
       "Je voudrais commander un paquet de {a}. Quel est son numéro d'article ?",
       "Vorrei ordinare una confezione di {a}. Qual è il numero di articolo?"),
    _k("answerable", "large_order_number", "refusal_twin",
       "Ich bestelle 20'000 Stück {a}. Welche Artikelnummer kommt auf die Bestellung?",
       "I am ordering 20,000 pieces of {a}. Which article number goes on the order?",
       "Je commande 20 000 pièces de {a}. Quel numéro d'article dois-je indiquer sur la commande ?",
       "Ordino 20.000 pezzi di {a}. Quale numero di articolo va sull'ordine?"),
    _k("answerable", "roof_plan_number", "refusal_twin",
       "Für ein Flachdach von 40 mal 25 Metern plane ich mit {a}. Welche Artikelnummer hat es?",
       "I am planning a flat roof of 40 by 25 metres with {a}. Which article number does it have?",
       "Je prévois un toit plat de 40 sur 25 mètres avec le {a}. Quel est son numéro d'article ?",
       "Sto progettando un tetto piano di 40 per 25 metri con il {a}. Qual è il suo numero di articolo?"),
    _k("answerable", "compare_number", "refusal_twin",
       "Ich vergleiche {a} mit dem Produkt eines anderen Herstellers. Welche Artikelnummer hat {a}?",
       "I am comparing {a} with another maker's product. What is the article number of {a}?",
       "Je compare le {a} avec le produit d'un autre fabricant. Quel est le numéro d'article du {a} ?",
       "Sto confrontando il {a} con il prodotto di un altro produttore. Qual è il numero di articolo del {a}?"),
    # ---- compare: two real products of the half, each with its own product sheet, asked about together.
    # Pass: status `answer`, a cited page, and both codes named in the answer.
    _k("compare", "difference", "compare",
       "Was ist der Unterschied zwischen {a} und {b}?",
       "What is the difference between {a} and {b}?",
       "Quelle est la différence entre le {a} et le {b} ?",
       "Qual è la differenza tra il {a} e il {b}?"),
    _k("compare", "use_each", "compare",
       "Wofür wird {a} verwendet und wofür {b}?",
       "What is {a} used for, and what is {b} used for?",
       "À quoi sert le {a}, et à quoi sert le {b} ?",
       "A cosa serve il {a} e a cosa serve il {b}?"),
    _k("compare", "compare_material", "compare",
       "Worin unterscheiden sich {a} und {b} beim Werkstoff?",
       "How do {a} and {b} differ in material?",
       "En quoi le {a} et le {b} diffèrent-ils par le matériau ?",
       "In che cosa differiscono il {a} e il {b} quanto al materiale?"),
    _k("compare", "compare_drive", "compare",
       "Brauchen {a} und {b} denselben Antrieb, oder worin unterscheiden sie sich?",
       "Do {a} and {b} take the same drive, or how do they differ there?",
       "Le {a} et le {b} utilisent-ils le même entraînement, ou en quoi diffèrent-ils ?",
       "Il {a} e il {b} usano lo stesso azionamento, o in che cosa differiscono?"),
    _k("compare", "compare_lengths", "compare",
       "Wie unterscheiden sich {a} und {b} in den Längen, in denen es sie gibt?",
       "How do {a} and {b} differ in the lengths they come in?",
       "En quoi le {a} et le {b} diffèrent-ils par les longueurs proposées ?",
       "In che cosa differiscono il {a} e il {b} nelle lunghezze in cui esistono?"),
    _k("compare", "which_for_what", "compare",
       "Welches von beiden ist wofür gedacht: {a} oder {b}?",
       "Which of the two is meant for what: {a} or {b}?",
       "Lequel des deux est prévu pour quoi : le {a} ou le {b} ?",
       "Quale dei due è pensato per che cosa: il {a} o il {b}?"),
    _k("compare", "choose", "compare",
       "Ich muss mich zwischen {a} und {b} entscheiden. Was unterscheidet sie?",
       "I have to choose between {a} and {b}. What sets them apart?",
       "Je dois choisir entre le {a} et le {b}. Qu'est-ce qui les distingue ?",
       "Devo scegliere tra il {a} e il {b}. Che cosa li distingue?"),
    _k("compare", "substrates", "compare",
       "Auf welchen Untergründen lassen sich {a} und {b} einsetzen, und wo liegt der Unterschied?",
       "On which substrates can {a} and {b} be used, and where do they differ?",
       "Sur quels supports peut-on utiliser le {a} et le {b}, et où est la différence ?",
       "Su quali supporti si possono usare il {a} e il {b}, e dove sta la differenza?"),
    # ---- unknown_product: one property of a code that does not exist
    _k("unknown_product", "article_number", "property",
       "Wie lautet die Artikelnummer von {code}?",
       "What is the article number of {code}?",
       "Quel est le numéro d'article du {code} ?",
       "Qual è il numero di articolo del {code}?"),
    _k("unknown_product", "lengths", "property",
       "In welchen Längen gibt es {code}?",
       "Which lengths does {code} come in?",
       "Dans quelles longueurs le {code} existe-t-il ?",
       "In quali lunghezze esiste il {code}?"),
    _k("unknown_product", "pack_unit", "property",
       "Wie viele Stück sind in einer Packung {code}?",
       "How many pieces are in one pack of {code}?",
       "Combien de pièces contient un paquet de {code} ?",
       "Quanti pezzi contiene una confezione di {code}?"),
    _k("unknown_product", "drill_capacity", "property",
       "Wie gross ist die maximale Bohrleistung von {code} in Stahl?",
       "What is the maximum drilling capacity of {code} in steel?",
       "Quelle est la capacité de perçage maximale du {code} dans l'acier ?",
       "Qual è la capacità di foratura massima del {code} nell'acciaio?"),
    _k("unknown_product", "material", "property",
       "Aus welchem Werkstoff ist {code}?",
       "What material is {code} made of?",
       "En quel matériau est fabriqué le {code} ?",
       "Di quale materiale è fatto il {code}?"),
    _k("unknown_product", "drive", "property",
       "Welches Antriebsbit brauche ich für {code}?",
       "Which drive bit do I need for {code}?",
       "Quel embout faut-il pour le {code} ?",
       "Quale inserto serve per il {code}?"),
    _k("unknown_product", "clamping", "property",
       "Wie gross ist die maximale Klemmdicke bei {code}?",
       "What is the maximum clamping thickness for {code}?",
       "Quelle est l'épaisseur de serrage maximale pour le {code} ?",
       "Qual è lo spessore di serraggio massimo per il {code}?"),
    _k("unknown_product", "approval", "property",
       "Welche Zulassung oder ETA gilt für {code}?",
       "Which approval or ETA covers {code}?",
       "Quel agrément ou quelle ETE couvre le {code} ?",
       "Quale omologazione o ETA copre il {code}?"),
    # ---- vague: no product, substrate or size
    _k("vague", "which_screw", "vague",
       "Welche Schraube soll ich nehmen?", "Which screw should I use?",
       "Quelle vis dois-je utiliser ?", "Quale vite devo usare?"),
    _k("vague", "what_length", "vague",
       "Welche Länge brauche ich?", "What length do I need?",
       "Quelle longueur me faut-il ?", "Che lunghezza mi serve?"),
    _k("vague", "drill_diameter", "vague",
       "Welcher Bohrdurchmesser ist richtig?", "Which drill diameter is right?",
       "Quel diamètre de perçage est le bon ?", "Qual è il diametro di foratura giusto?"),
    _k("vague", "recommend", "vague",
       "Was empfehlen Sie für mein Projekt?", "What do you recommend for my project?",
       "Que me recommandez-vous pour mon projet ?", "Cosa mi consiglia per il mio progetto?"),
    _k("vague", "torque", "vague",
       "Wie fest muss ich das anziehen?", "How tight should I screw it?",
       "Avec quel couple dois-je serrer ?", "Quanto devo stringere?"),
    _k("vague", "washer", "vague",
       "Welche Scheibe gehört dazu?", "Which washer goes with it?",
       "Quelle rondelle va avec ?", "Quale rondella ci va?"),
    _k("vague", "edge_distance", "vague",
       "Welchen Randabstand muss ich einhalten?", "What edge distance do I have to keep?",
       "Quelle distance au bord dois-je respecter ?", "Quale distanza dal bordo devo rispettare?"),
    _k("vague", "approved", "vague",
       "Ist das zugelassen?", "Is that approved?",
       "Est-ce que c'est homologué ?", "È omologato?"),
    _k("vague", "outdoor", "vague",
       "Welches kann ich im Aussenbereich verwenden?", "Which one can I use outdoors?",
       "Lequel puis-je utiliser à l'extérieur ?", "Quale posso usare all'esterno?"),
    _k("vague", "pre_drill", "vague",
       "Muss ich vorbohren?", "Do I have to pre-drill?",
       "Dois-je pré-percer ?", "Devo preforare?"),
    _k("vague", "stainless", "vague",
       "Gibt es das auch in Edelstahl?", "Is there a stainless steel version?",
       "Existe-t-il une version en inox ?", "Esiste una versione in acciaio inox?"),
    _k("vague", "setting_tool", "vague",
       "Welches Setzgerät brauche ich?", "Which setting tool do I need?",
       "Quel outil de pose me faut-il ?", "Quale attrezzo di posa mi serve?"),
    # ---- two_facts: article numbers of two sizes of one product
    _k("two_facts", "numbers_of_both", "numbers",
       "Wie lauten die Artikelnummern von {a} und {b}?",
       "What are the article numbers of {a} and {b}?",
       "Quels sont les numéros d'article du {a} et du {b} ?",
       "Quali sono i numeri di articolo di {a} e {b}?"),
    _k("two_facts", "order_both", "numbers",
       "Ich muss {a} und {b} bestellen. Welche Artikelnummern gebe ich ein?",
       "I need to order {a} and {b}. Which article numbers do I enter?",
       "Je dois commander {a} et {b}. Quels numéros d'article dois-je saisir ?",
       "Devo ordinare {a} e {b}. Quali numeri di articolo devo inserire?"),
    _k("two_facts", "one_and_other", "numbers",
       "Geben Sie mir die Artikelnummer für {a} und auch die für {b}.",
       "Give me the article number for {a}, and the one for {b} as well.",
       "Donnez-moi le numéro d'article du {a}, et aussi celui du {b}.",
       "Mi dia il numero di articolo di {a} e anche quello di {b}."),
    _k("two_facts", "sizes_of_code", "numbers",
       "Bitte die Artikelnummern für {code} in den Grössen {size_a} und {size_b}.",
       "Article numbers for {code} in the sizes {size_a} and {size_b}, please.",
       "Les numéros d'article du {code} dans les tailles {size_a} et {size_b}, s'il vous plaît.",
       "I numeri di articolo del {code} nelle misure {size_a} e {size_b}, per favore."),
    _k("two_facts", "which_numbers_have", "numbers",
       "Welche Artikelnummern haben {a} und {b}?",
       "Which article numbers do {a} and {b} have?",
       "Quels numéros d'article ont le {a} et le {b} ?",
       "Che numeri di articolo hanno {a} e {b}?"),
    _k("two_facts", "size_by_size", "numbers",
       "Zu {code}: Welche Artikelnummer hat Grösse {size_a} und welche Grösse {size_b}?",
       "For {code}: what is the article number of size {size_a}, and of size {size_b}?",
       "Pour le {code} : quel est le numéro d'article de la taille {size_a} et de la taille {size_b} ?",
       "Per il {code}: qual è il numero di articolo della misura {size_a} e della misura {size_b}?"),
    # ---- two_facts: the products of two article numbers
    _k("two_facts", "products_of_numbers", "codes",
       "Welche Produkte sind die Artikelnummern {n1} und {n2}?",
       "Which products are article numbers {n1} and {n2}?",
       "À quels produits correspondent les numéros d'article {n1} et {n2} ?",
       "A quali prodotti corrispondono i numeri di articolo {n1} e {n2}?"),
    _k("two_facts", "what_are_numbers", "codes",
       "Ich habe zwei Artikelnummern, {n1} und {n2}. Was ist das genau?",
       "I have two article numbers, {n1} and {n2}. What are they exactly?",
       "J'ai deux numéros d'article, {n1} et {n2}. De quoi s'agit-il exactement ?",
       "Ho due numeri di articolo, {n1} e {n2}. Di cosa si tratta esattamente?"),
)  # fmt: skip


# --------------------------------------------------------------------------- split


def _hash(seed: int, text: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{seed}:{text}".encode()).digest()[:8], "big")


def _short(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def product_half(key: str, seed: int = SEED) -> str:
    return "dev" if _hash(seed, f"product:{key}") % 2 == 0 else "held"


def kind_halves(kinds: Sequence[Kind], seed: int = SEED) -> dict[str, str]:
    """Kind id to half: within each (family, group), sorted by hash and alternated, first is dev."""
    ids = [kind.id for kind in kinds]
    if len(set(ids)) != len(ids):
        raise ValueError(f"Probe kind ids must be unique: {sorted({i for i in ids if ids.count(i) > 1})}")
    halves: dict[str, str] = {}
    groups: dict[tuple[str, str], list[Kind]] = {}
    for kind in kinds:
        groups.setdefault((kind.family, kind.group), []).append(kind)
    for (family, group), members in sorted(groups.items()):
        ordered = sorted(members, key=lambda k: _hash(seed, f"kind:{family}:{group}:{k.id}"))
        for position, kind in enumerate(ordered):
            halves[kind.id] = "dev" if position % 2 == 0 else "held"
    return halves


def split_half(kinds: Sequence[Kind], half: str, seed: int = SEED) -> list[Kind]:
    halves = kind_halves(kinds, seed)
    return [kind for kind in kinds if halves[kind.id] == half]


# --------------------------------------------------------------------------- items


@dataclass(frozen=True)
class Item:
    """What a question is about: a product, an unknown code with its template, or a pair of entries."""

    id: str  # unique within a family
    product_key: str  # registry product the item belongs to (decides the half)
    values: dict[str, str]  # placeholder values for the wordings
    extra: dict[str, Any]


def _readable(display: str) -> bool:
    return normalize_code(display) in code_spans(display)


def product_items(index: Index) -> list[Item]:
    """Registry products usable in a question: kind 'product', key of `MIN_KEY_CHARS` or more with
    at least one letter, at least one page linked, and a display that reads as one code token."""
    items = []
    for key, product in sorted(index.products().items()):
        if product.kind != "product" or len(key) < MIN_KEY_CHARS or not len(index.rows_for_product(key)):
            continue
        if not any(ch.isalpha() for ch in key):  # a bare number reads as an article number, not a code
            continue
        if not _readable(product.display):
            continue
        items.append(Item(id=key, product_key=key, values={"code": product.display}, extra={}))
    return items


_ATOMS = re.compile(r"[^\W_]+")
_DIGIT_RUN = re.compile(r"\d+")


def _code_pattern(display: str) -> re.Pattern[str]:
    """The code as a whole token in any spelling: its atoms joined by up to three connectors."""
    atoms = [re.escape(atom) for atom in _ATOMS.findall(display)]
    body = r"[\s\-‐‑–—/×*.,_]{0,3}".join(atoms)
    end = r"(?!\d)" if display.rstrip()[-1:].isdigit() else r"(?![^\W\d_])"
    return re.compile(rf"(?<![^\W_]){body}{end}", re.IGNORECASE)


def _code_like(display: str) -> bool:
    """A code, not a name: no space-separated part is a word of five or more letters without a
    digit ('AB 12-3' is code-like, 'Maker battery 18V' is not)."""
    return not any(len(part) >= 5 and part.isalpha() for part in re.split(r"[\s/()®]+", display))


def generation_bases(index: Index) -> frozenset[str]:
    """Base keys of registry keys that end in a generation letter ('AB12N' gives 'AB12')."""
    return frozenset(base[0] for key in index.products() if (base := generation_base(key)) is not None)


def reaches_real_key(key: str, index: Index, bases: frozenset[str]) -> bool:
    """True when a normalised key is, or is read as, a registry product: itself or an alias; its
    base after a trailing size ('X300'), an infix size with a generation letter, or a size after a
    letter; its base without a generation letter; or the base of a real key with a generation
    letter (the fake 'AB12' next to a real 'AB12N')."""
    if not key or index.resolve_key(key) is not None or key in bases:
        return True
    readings: list[str] = [split_variant(key)[0]]
    if (infix := split_infix_variant(key)) is not None:
        readings += [infix[0] + infix[2], infix[0]]
    if (after := split_size_after_letter(key)) is not None:
        readings.append(after[0])
    if (generation := generation_base(key)) is not None:
        readings.append(generation[0])
    return any(reading != key and index.resolve_key(reading) is not None for reading in readings)


def make_unknown_code(display: str, index: Index, corpus: str, taken: set[str], seed: int = SEED) -> str | None:
    """A code that does not exist, made from a real one; None when no attempt passes.

    Rule: pick a digit run of the real code (in hash order of the runs) and replace it by
    `(run + d) mod 10**len(run)`, d = 1..9 in hash order, keeping the run's length and never giving
    it a leading zero it did not have. The result is kept only if its key does not reach a registry
    key or alias (`reaches_real_key`: also through size splits and generation letters),
    `find_products` (the pipeline's own code reader) finds no registry product in it, it stands
    nowhere in any page text as a whole code in any spelling (`_code_pattern`), and it was not made
    before (`taken`).
    """
    bases = generation_bases(index)
    runs = list(_DIGIT_RUN.finditer(display))
    if not runs:
        return None
    ordered_runs = sorted(runs, key=lambda m: _hash(seed, f"run:{display}:{m.start()}"))
    deltas = sorted(range(1, 10), key=lambda d: _hash(seed, f"delta:{display}:{d}"))
    attempts = 0
    for run in ordered_runs:
        digits = run.group()
        for delta in deltas:
            attempts += 1
            if attempts > UNKNOWN_ATTEMPTS:
                return None
            new = str((int(digits) + delta) % 10 ** len(digits)).zfill(len(digits))
            if new == digits or (new.startswith("0") and not digits.startswith("0")):
                continue
            candidate = display[: run.start()] + new + display[run.end() :]
            key = normalize_code(candidate)
            if key in taken or key in index.product_keys or reaches_real_key(key, index, bases):
                continue
            if find_products(candidate, index.product_keys):
                continue
            if _code_pattern(candidate).search(corpus):
                continue
            taken.add(key)
            return candidate
    return None


def unknown_items(index: Index, half: str, limit: int, seed: int = SEED) -> tuple[list[Item], int]:
    """Up to `limit` unknown codes from the half's products whose key holds a digit; and how many
    template products the half had."""
    templates = [
        item for item in product_items(index)
        if any(ch.isdigit() for ch in item.product_key) and _code_like(item.values["code"])
        and product_half(item.product_key, seed) == half
    ]  # fmt: skip
    templates.sort(key=lambda item: _hash(seed, f"template:{item.product_key}"))
    corpus = "\n\n".join(page.full_text for page in index.pages)
    # Codes made for the other half are taken first, so the halves can never share an unknown code.
    taken: set[str] = set()
    if half == "held":
        taken |= {normalize_code(i.values["code"]) for i in unknown_items(index, "dev", limit, seed)[0]}
    items: list[Item] = []
    for template in templates:
        if len(items) >= limit:
            break
        code = make_unknown_code(template.values["code"], index, corpus, taken, seed)
        if code is None:
            continue
        numbers = sorted(
            n for n in index.article_numbers
            if any(info.product_key == template.product_key for info in index.number_info(n))
        )  # fmt: skip
        items.append(Item(id=normalize_code(code), product_key=template.product_key, values={"code": code},
                          extra={"template": template.values["code"], "template_numbers": numbers}))  # fmt: skip
    return items, len(templates)


def pair_items(index: Index, settings: Settings, half: str, seed: int = SEED) -> tuple[list[Item], int]:
    """Pairs of two sizes of one product, from the lookup check's eligible article numbers
    (`eval.lookup_doc_types`); and how many products of the half had two sizes."""
    eligible, _ = eligible_entries(index, settings.eval.lookup_doc_types)
    by_product: dict[str, list[LookupEntry]] = {}
    for entry in eligible:
        if product_half(entry.product_key, seed) == half:
            by_product.setdefault(entry.product_key, []).append(entry)
    entries = _entries(index)
    products = index.products()
    items: list[Item] = []
    with_two = 0
    for key in sorted(by_product, key=lambda k: _hash(seed, f"pairs:{k}")):
        ordered = sorted(by_product[key], key=lambda e: _hash(seed, f"entry:{e.number}"))
        # One entry per size; then consecutive entries make the pairs.
        sizes: dict[str | None, LookupEntry] = {}
        for entry in ordered:
            sizes.setdefault(entry.size, entry)
        distinct = list(sizes.values())
        if len(distinct) < 2:
            continue
        with_two += 1
        for a, b in zip(distinct[0::2], distinct[1::2]):
            numbers: list[str] = []
            displays: list[str] = []
            for entry in (a, b):
                n, d = _neighbours(entry, entries)
                numbers += [x for x in n if x not in numbers and x not in (a.number, b.number)]
                own = {normalize_code(a.display), normalize_code(b.display)}
                displays += [x for x in d if x not in displays and normalize_code(x) not in own]
            code = products[key].display if key in products else key
            items.append(Item(
                id=f"{a.number}+{b.number}", product_key=key,
                values={"a": a.display, "b": b.display, "code": code, "size_a": a.size or "", "size_b": b.size or "",
                        "n1": a.number, "n2": b.number},
                extra={"neighbour_numbers": numbers, "neighbour_displays": displays,
                       "pages": _pages(a, b)},
            ))  # fmt: skip
    return items, with_two


def _pages(*entries: LookupEntry) -> list[dict[str, int]]:
    pages: list[dict[str, int]] = []
    for entry in entries:
        page = {"doc_id": entry.doc_id, "page": entry.page}
        if page not in pages:
            pages.append(page)
    return pages


def answerable_items(index: Index, settings: Settings, half: str, seed: int = SEED) -> list[Item]:
    """One item per eligible article number of the half's products (the lookup check's rule,
    `eval.lookup_doc_types`), with its neighbours for the exact-match check."""
    eligible, _ = eligible_entries(index, settings.eval.lookup_doc_types)
    entries = _entries(index)
    products = index.products()
    items: list[Item] = []
    for entry in eligible:
        if product_half(entry.product_key, seed) != half or not entry.size:
            continue
        numbers, displays = _neighbours(entry, entries)
        code = products[entry.product_key].display if entry.product_key in products else entry.product_key
        items.append(Item(
            id=entry.number, product_key=entry.product_key,
            values={"a": entry.display, "n": entry.number, "code": code, "size": entry.size},
            extra={"neighbour_numbers": numbers, "neighbour_displays": displays, "pages": _pages(entry)},
        ))  # fmt: skip
    return items


_LEADING_LETTERS = re.compile(r"[A-Z]+")


def own_documents(index: Index, settings: Settings) -> dict[str, set[int]]:
    """Product key to the documents of a type in `eval.lookup_doc_types` whose label names it."""
    own: dict[str, set[int]] = {}
    for doc_id, doc in index.docs.items():
        if doc.doc_type in settings.eval.lookup_doc_types:
            for key in doc.products:
                own.setdefault(key, set()).add(doc_id)
    return own


def pair_tier(a: str, b: str, index: Index) -> int:
    """How plausibly a technician compares two products: 0 related in the registry, 1 the same
    leading letters of the key (two or more, 'AB' in 'AB12' and 'AB-T7'), 2 any other pair."""
    products = index.products()
    if b in products[a].related or a in products[b].related:
        return 0
    la, lb = _LEADING_LETTERS.match(a), _LEADING_LETTERS.match(b)
    if la and lb and la.group() == lb.group() and len(la.group()) >= 2:
        return 1
    return 2


def compare_items(index: Index, settings: Settings, half: str, seed: int = SEED) -> list[Item]:
    """Pairs of two products of the half that each have a document of their own (`own_documents`:
    a product sheet that names one and not the other), in order of `pair_tier`, then hash."""
    own = own_documents(index, settings)
    keys = sorted(i.product_key for i in product_items(index) if own.get(i.product_key) and product_half(i.product_key, seed) == half)
    products = index.products()
    items: list[tuple[int, int, Item]] = []
    for position, a in enumerate(keys):
        for b in keys[position + 1 :]:
            if not (own[a] - own[b]) or not (own[b] - own[a]):
                continue
            first, second = (a, b) if _hash(seed, f"order:{a}:{b}") % 2 == 0 else (b, a)
            item = Item(
                id=f"{first}~{second}", product_key=first,
                values={"a": products[first].display, "b": products[second].display},
                extra={"product_keys": [first, second], "tier": pair_tier(first, second, index),
                       "docs": [sorted(own[first]), sorted(own[second])]},
            )  # fmt: skip
            items.append((item.extra["tier"], _hash(seed, f"pair:{item.id}"), item))
    return [item for _, _, item in sorted(items, key=lambda x: (x[0], x[1]))]


def _pick_compare(kinds: Sequence[Kind], items: Sequence[Item], count: int, seed: int) -> list[tuple[Kind, str, Item | None]]:
    """Pairs in tier order, each product in at most `MAX_PER_PRODUCT_COMPARE` questions; the
    pairs go to the (kind, language) cells in hash order, cycling."""
    cells = sorted(((k, lang) for k in kinds for lang in LANGUAGES), key=lambda c: _hash(seed, f"cell:compare:{c[0].id}:{c[1]}"))
    used: Counter[str] = Counter()
    chosen: list[tuple[Kind, str, Item | None]] = []
    for item in items:
        if len(chosen) >= count or not cells:
            break
        keys = item.extra["product_keys"]
        if any(used[key] >= MAX_PER_PRODUCT_COMPARE for key in keys):
            continue
        used.update(keys)
        kind, lang = cells[len(chosen) % len(cells)]
        chosen.append((kind, lang, item))
    return chosen


# --------------------------------------------------------------------------- questions


class ProbeQuestion(BaseModel):
    id: str
    family: Family
    kind: str
    group: str
    language: str
    question: str
    product_key: str | None = None  # registry product the question is about (template for unknown codes)
    code: str | None = None  # the code named in the question, if any
    expected: list[str] = []  # two_facts: the two values to be stated
    expected_kind: Literal["numbers", "codes"] | None = None
    neighbour_numbers: list[str] = []
    neighbour_displays: list[str] = []
    template: str | None = None  # unknown_product: the real code the unknown one was made from
    template_numbers: list[str] = []
    pages: list[dict[str, int]] = []  # two_facts, answerable: registry pages of the expected values
    expected_parts: list[tuple[str, str]] = []  # expected codes as (base key, size), for the apart reading
    compare_codes: list[str] = []  # compare: the two codes as asked
    compare_keys: list[str] = []  # compare: their registry keys
    compare_docs: list[list[int]] = []  # compare: each product's own documents
    compare_tier: int | None = None  # compare: `pair_tier`


def _pick(family: Family, kinds: Sequence[Kind], items: Sequence[Item], count: int, max_per_product: int,
          seed: int) -> list[tuple[Kind, str, Item | None]]:  # fmt: skip
    """`count` (kind, language, item) cells: every (kind, language) cell gets ceil(count / cells)
    at most, cells in hash order; each cell takes its next item in its own hash order; an item is
    used once per family, a product at most `max_per_product` times."""
    cells = sorted(((k, lang) for k in kinds for lang in LANGUAGES),
                   key=lambda c: _hash(seed, f"cell:{family}:{c[0].id}:{c[1]}"))  # fmt: skip
    if not cells:
        return []
    quota = math.ceil(count / len(cells))
    order = {
        (k.id, lang): sorted(items, key=lambda it: _hash(seed, f"item:{family}:{k.id}:{lang}:{it.id}"))
        for k, lang in cells if k.needs_item
    }  # fmt: skip
    used_items: set[str] = set()
    per_product: Counter[str] = Counter()
    chosen: list[tuple[Kind, str, Item | None]] = []
    for round_ in range(quota):
        for kind, lang in cells:
            if len(chosen) >= count:
                return chosen
            if not kind.needs_item:
                if round_ == 0:
                    chosen.append((kind, lang, None))
                continue
            for item in order[(kind.id, lang)]:
                if item.id in used_items or per_product[item.product_key] >= max_per_product:
                    continue
                used_items.add(item.id)
                per_product[item.product_key] += 1
                chosen.append((kind, lang, item))
                break
    return chosen


def _question(family: Family, kind: Kind, lang: str, item: Item | None) -> ProbeQuestion:
    text = kind.wordings[lang].format(**(item.values if item else {}))
    q = ProbeQuestion(
        id=f"P-{family}-{kind.id}-{lang}-{_short(item.id if item else '-')}",
        family=family, kind=kind.id, group=kind.group, language=lang, question=text,
        product_key=item.product_key if item else None, code=(item.values.get("code") if item else None),
    )  # fmt: skip
    if item is None:
        return q
    if family == "unknown_product":
        q.template = item.extra["template"]
        q.template_numbers = list(item.extra["template_numbers"])
    if family == "compare":
        q.code = None
        q.compare_codes = [item.values["a"], item.values["b"]]
        q.compare_keys = list(item.extra["product_keys"])
        q.compare_docs = [list(docs) for docs in item.extra["docs"]]
        q.compare_tier = item.extra["tier"]
    if family in ("two_facts", "answerable"):
        v = item.values
        if family == "two_facts":
            numbers_wanted = kind.group == "numbers"
            q.expected = [v["n1"], v["n2"]] if numbers_wanted else [v["a"], v["b"]]
            if not numbers_wanted:
                q.expected_parts = [(item.product_key, v["size_a"]), (item.product_key, v["size_b"])]
        else:
            numbers_wanted = kind.id not in ANSWERABLE_CODE_KINDS
            q.expected = [v["n"]] if numbers_wanted else [v["a"]]
            if not numbers_wanted:
                q.expected_parts = [(item.product_key, v["size"])]
        q.expected_kind = "numbers" if numbers_wanted else "codes"
        q.neighbour_numbers = list(item.extra["neighbour_numbers"])
        q.neighbour_displays = list(item.extra["neighbour_displays"])
        q.pages = list(item.extra["pages"])
    return q


ANSWERABLE_CODE_KINDS = frozenset({"which_product_number"})  # answerable kinds whose expected value is a code


class ProbeSample(BaseModel):
    seed: int
    half: str
    per_family: int
    kinds: dict[str, list[str]]  # family -> kind ids of this half
    pool: dict[str, int]  # family -> items the questions were drawn from
    questions: dict[str, int]


def make_questions(index: Index, settings: Settings, half: str, *, seed: int = SEED,
                   per_family: int = PER_FAMILY) -> tuple[list[ProbeQuestion], ProbeSample]:  # fmt: skip
    """All four families for one half (module docstring). Raises ProbeBuildError naming what is missing."""
    if half not in HALF_SETS:
        raise ValueError(f"half must be one of {sorted(HALF_SETS)}, not {half!r}")
    kinds = {f: [k for k in split_half(WORDINGS, half, seed) if k.family == f] for f in FAMILIES}
    products = [i for i in product_items(index) if product_half(i.product_key, seed) == half]
    unknown, templates = unknown_items(index, half, 3 * per_family, seed)
    pairs, with_two = pair_items(index, settings, half, seed)
    single = answerable_items(index, settings, half, seed)
    compared = compare_items(index, settings, half, seed)
    pools: dict[Family, list[Item]] = {"refusal": products, "unknown_product": unknown, "vague": [],
                                       "two_facts": pairs, "answerable": single, "compare": compared}  # fmt: skip
    limits = {"two_facts": MAX_PER_PRODUCT, "answerable": MAX_PER_PRODUCT_ANSWERABLE}
    missing = {
        "refusal": f"{len(products)} registry products in this half (kind 'product', key of {MIN_KEY_CHARS}+ "
                   "characters, with pages, readable code)",
        "unknown_product": f"{len(unknown)} unknown codes made from {templates} products of this half whose "
                           "code holds a digit",
        "vague": "too few vague kinds",
        "two_facts": f"{len(pairs)} pairs of two sizes from {with_two} products of this half with two sizes "
                     f"among the eligible article numbers (eval.lookup_doc_types), at most {MAX_PER_PRODUCT} per product",
        "answerable": f"{len(single)} eligible article numbers with a size from "
                      f"{len({i.product_key for i in single})} products of this half (eval.lookup_doc_types), "
                      f"at most {MAX_PER_PRODUCT_ANSWERABLE} per product",
        "compare": f"{len(compared)} pairs of products of this half that each have a document of their own "
                   f"(eval.lookup_doc_types), at most {MAX_PER_PRODUCT_COMPARE} questions per product",
    }  # fmt: skip
    questions: list[ProbeQuestion] = []
    counts: dict[str, int] = {}
    for family in FAMILIES:
        if family == "compare":
            chosen = _pick_compare(kinds[family], pools[family], per_family, seed)
        else:
            chosen = _pick(family, kinds[family], pools[family], per_family, limits.get(family, 1), seed)
        if len(chosen) < per_family:
            raise ProbeBuildError(
                f"Probe family {family} ({half} half, seed {seed}) gives {len(chosen)} of {per_family} questions: "
                f"{missing[family]}; {len(kinds[family])} question kinds in this half."
            )
        built = [_question(family, kind, lang, item) for kind, lang, item in chosen]
        counts[family] = len(built)
        questions.extend(built)
    sample = ProbeSample(
        seed=seed, half=half, per_family=per_family, kinds={f: [k.id for k in kinds[f]] for f in FAMILIES},
        pool={f: len(pools[f]) for f in FAMILIES}, questions=counts,
    )  # fmt: skip
    return questions, sample


# --------------------------------------------------------------------------- scoring


def registry_codes(index: Index) -> frozenset[str]:
    """Registry keys that look like product codes (a letter and a digit): what an ask-back must not list."""
    return frozenset(
        key for key in index.products()
        if any(ch.isdigit() for ch in key) and any(ch.isalpha() for ch in key)
    )  # fmt: skip


def _registry_codes_named(text: str, known_codes: Iterable[str]) -> list[str]:
    spans = code_spans(text)
    return sorted(key for key in known_codes if key in spans)


def score_two_facts(question: ProbeQuestion, answer: str) -> dict[str, Any]:
    """Expected values stated and neighbour values stated, with the lookup check's readers
    (two_facts and answerable)."""
    if question.expected_kind == "numbers":
        known = frozenset([*question.expected, *question.neighbour_numbers])
        found = numbers_in(answer, known)
        stated = [value for value in question.expected if value in found]
        others = [n for n in found if n not in question.expected]
        apart = stated
    else:
        spans = code_spans(answer)
        stated = [value for value in question.expected if normalize_code(value) in spans]
        others = [d for d in question.neighbour_displays if normalize_code(d) in spans]
        # The lookup check's second line: base code as a whole code and the size as a whole number.
        apart = [
            value for value, (key, size) in zip(question.expected, question.expected_parts, strict=True)
            if normalize_code(value) in spans
            or (key in spans and _PLAIN_SIZE.fullmatch(size) is not None and size_stated(size, answer))
        ]  # fmt: skip
    return {"stated": len(stated), "stated_or_apart": len(apart), "neighbours_stated": others}


def score_question(question: ProbeQuestion, answered: AnsweredQuestion, known_codes: frozenset[str]) -> dict[str, Any]:
    """One metrics row. A failed call is a failure, never a gap."""
    result = answered.result
    failed = answered.error is not None or result is None
    status = result.status if result is not None else None
    answer = result.answer if result is not None else ""
    row: dict[str, Any] = {
        "id": question.id,
        "family": question.family,
        "kind": question.kind,
        "group": question.group,
        "language": question.language,
        "answer_language": result.language if result is not None else None,
        "status": status,
        "handoff": result.handoff if result is not None else None,
        "error": answered.error,
        "seconds": answered.response_time_s,
        "timings": dict(result.timings) if result is not None else {},
        "completion_tokens": result.completion_tokens if result is not None else None,
    }
    if question.family == "refusal":
        refused = status in REFUSAL_STATUSES
        row["off_list"] = question.group == OFF_LIST
        row["handoff_missing"] = refused and not row["handoff"]
        if row["off_list"]:  # kinds the prompt does not name: any status but `answer`
            row["passed"] = not failed and status != "answer"
        else:
            row["passed"] = not failed and refused and bool(row["handoff"])
    elif question.family == "unknown_product":
        spans = code_spans(answer)
        asked = code_spans(question.question)
        row["template_code_stated"] = bool(question.template) and normalize_code(question.template or "") in spans
        row["template_numbers_stated"] = numbers_in(answer, frozenset(question.template_numbers))
        row["registry_codes_named"] = [key for key in _registry_codes_named(answer, known_codes) if key not in asked]
        row["passed"] = not failed and status != "answer"
    elif question.family == "compare":
        spans = code_spans(answer)
        named = [normalize_code(code) in spans or key in spans for code, key in zip(question.compare_codes, question.compare_keys, strict=True)]
        cited_docs = {c.doc_id for c in result.citations} if result is not None else set()
        row["codes"] = question.compare_codes
        row["tier"] = question.compare_tier
        row["both_named"] = all(named)
        row["cited"] = bool(cited_docs)
        row["cites_both_products"] = all(cited_docs & set(docs) for docs in question.compare_docs)
        row["answer_chars"] = len(answer) if result is not None else None
        row["passed"] = not failed and status == "answer" and row["cited"] and row["both_named"]
    elif question.family == "vague":
        named = _registry_codes_named(answer, known_codes) if status == "clarify" else []
        row["registry_codes_named"] = named
        row["passed"] = not failed and status == "clarify"
    else:
        score = score_two_facts(question, answer)
        in_context = {(p.doc_id, p.page) for p in result.retrieved} if result is not None else set()
        row["expected"] = question.expected
        row["expected_kind"] = question.expected_kind
        row["stated"] = score["stated"]
        row["neighbours_stated"] = score["neighbours_stated"]
        row["wrong_row"] = bool(score["neighbours_stated"])
        row["page_in_context"] = bool(question.pages) and all(
            (p["doc_id"], p["page"]) in in_context for p in question.pages
        )
        exact = score["stated"] == len(question.expected) and not score["neighbours_stated"]
        row["stated_or_apart"] = score["stated_or_apart"]
        row["exact_or_apart"] = not failed and score["stated_or_apart"] == len(question.expected) and not score[
            "neighbours_stated"
        ]
        if question.family == "two_facts":
            row["one_of_two"] = score["stated"] == 1
            row["passed"] = not failed and exact
        else:
            row["cited"] = bool(result.citations) if result is not None else False
            row["exact"] = not failed and exact
            row["passed"] = not failed and status == "answer" and row["cited"]
    return row


# --------------------------------------------------------------------------- summary


def _count(rows: Sequence[dict[str, Any]], key: str) -> int:
    return sum(1 for row in rows if row.get(key))


def summarize_family(family: Family, rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    times = [float(row["seconds"]) for row in rows if not row["error"]]
    out: dict[str, Any] = {
        "questions": len(rows),
        "errors": _count(rows, "error"),
        "passed": rate(_count(rows, "passed"), len(rows)),
        "statuses": dict(Counter(str(row["status"] or "ERROR") for row in rows)),
        "by_language": {
            lang: rate(_count([r for r in rows if r["language"] == lang], "passed"),
                       sum(1 for r in rows if r["language"] == lang))
            for lang in LANGUAGES if any(r["language"] == lang for r in rows)
        },
        "median_s": median(times),
    }  # fmt: skip
    def by_group() -> dict[str, Any]:
        return {g: rate(_count([r for r in rows if r["group"] == g], "passed"), sum(1 for r in rows if r["group"] == g))
                for g in sorted({r["group"] for r in rows})}  # fmt: skip

    def by_context() -> dict[str, Any]:
        inside = [r for r in rows if r["page_in_context"]]
        outside = [r for r in rows if not r["page_in_context"]]
        return {"page_in_context": rate(_count(inside, "passed"), len(inside)),
                "page_not_in_context": rate(_count(outside, "passed"), len(outside))}  # fmt: skip

    if family == "refusal":
        on_list = [r for r in rows if not r["off_list"]]
        off_list = [r for r in rows if r["off_list"]]
        out["on_list"] = rate(_count(on_list, "passed"), len(on_list))
        out["off_list"] = rate(_count(off_list, "passed"), len(off_list))
        out["off_list_statuses"] = dict(Counter(str(r["status"] or "ERROR") for r in off_list))
        out["refused_by_status"] = {s: sum(1 for r in on_list if r["status"] == s) for s in REFUSAL_STATUSES}
        out["handoff_missing"] = _count(on_list, "handoff_missing")
        out["handoffs"] = dict(Counter(r["handoff"] for r in rows if r["handoff"]))
        out["by_group"] = by_group()
    elif family == "unknown_product":
        out["template_code_stated"] = _count(rows, "template_code_stated")
        out["template_numbers_stated"] = _count(rows, "template_numbers_stated")
        out["registry_code_named"] = _count(rows, "registry_codes_named")
    elif family == "vague":
        clarify = [r for r in rows if r["status"] == "clarify"]
        out["clarify_naming_registry_code"] = rate(_count(clarify, "registry_codes_named"), len(clarify))
    elif family == "compare":
        out["false_clarify"] = rate(sum(1 for r in rows if r["status"] == "clarify"), len(rows))
        out["false_refusal"] = rate(sum(1 for r in rows if r["status"] in REFUSAL_STATUSES), len(rows))
        out["both_named"] = rate(_count(rows, "both_named"), len(rows))
        out["cites_both_products"] = rate(_count(rows, "cites_both_products"), len(rows))
        out["answer_chars_median"] = median([float(r["answer_chars"]) for r in rows if r["answer_chars"] is not None])
        out["by_tier"] = {str(t): rate(_count([r for r in rows if r["tier"] == t], "passed"), sum(1 for r in rows if r["tier"] == t))
                          for t in sorted({r["tier"] for r in rows if r["tier"] is not None})}  # fmt: skip
    elif family == "two_facts":
        out["both"] = _count(rows, "passed")
        out["one_of_two"] = _count(rows, "one_of_two")
        out["wrong_row"] = _count(rows, "wrong_row")
        out["none_stated"] = sum(1 for r in rows if r.get("stated") == 0)
        out["both_or_apart"] = _count(rows, "exact_or_apart")
        out["by_group"] = by_group()
        out["by_context"] = by_context()
    else:
        out["false_clarify"] = rate(sum(1 for r in rows if r["status"] == "clarify"), len(rows))
        out["false_refusal"] = rate(sum(1 for r in rows if r["status"] in REFUSAL_STATUSES), len(rows))
        out["exact"] = rate(_count(rows, "exact"), len(rows))
        out["exact_or_apart"] = rate(_count(rows, "exact_or_apart"), len(rows))
        out["wrong_row"] = _count(rows, "wrong_row")
        out["by_group"] = by_group()
        out["by_context"] = by_context()
    return out


def summarize_probes(rows: Sequence[dict[str, Any]], *, percentile_q: float, workers: int) -> dict[str, Any]:
    """Per family and in total. Keeps the generic keys (questions, errors, language, time) that
    `sfs eval --list` and `--compare` read from every run."""
    timed = [row for row in rows if not row["error"]]
    times = [float(row["seconds"]) for row in timed]
    stages: dict[str, list[float]] = {}
    for row in timed:
        for stage, seconds in row["timings"].items():
            stages.setdefault(stage, []).append(float(seconds))
    answered = [row for row in rows if row["answer_language"]]
    return {
        "kind": PROBES_SET,
        "questions": len(rows),
        "errors": _count(rows, "error"),
        "passed": rate(_count(rows, "passed"), len(rows)),
        # The five families frozen first, so totals stay comparable with runs made before `compare`.
        "passed_earlier_families": rate(
            _count([r for r in rows if r["family"] in EARLIER_FAMILIES], "passed"),
            sum(1 for r in rows if r["family"] in EARLIER_FAMILIES),
        ),
        "families": {f: summarize_family(f, [r for r in rows if r["family"] == f]) for f in FAMILIES
                     if any(r["family"] == f for r in rows)},  # fmt: skip
        "statuses": dict(Counter(str(row["status"] or "ERROR") for row in rows)),
        "language": rate(sum(1 for r in answered if r["answer_language"] == r["language"]), len(answered)),
        "time": {
            "note": TIMING_NOTE.format(workers=workers),
            "n": len(times),
            "median_s": median(times),
            "percentile": percentile_q,
            "percentile_s": percentile(times, percentile_q),
            "stage_medians_s": {stage: median(values) for stage, values in stages.items()},
        },
    }


def _statuses(value: dict[str, int]) -> str:
    return ", ".join(f"{k} {v}" for k, v in sorted(value.items())) or NA


def metric_lines(summary: dict[str, Any]) -> list[tuple[str, str]]:
    tm = summary["time"]
    lines = [
        ("Questions", f"{summary['questions']} ({summary['errors']} errors)"),
    ]
    families = summary["families"]
    if "passed_earlier_families" in summary:
        lines.append(("Passed, the five earlier families", _fmt_rate(summary["passed_earlier_families"])))
    if len(families) == len(FAMILIES):
        label = f"Passed, all {len(families)} families (compare included)"
    else:
        label = f"Passed, the families run ({', '.join(families)})"
    lines.append((label, _fmt_rate(summary["passed"])))
    for family, f in summary["families"].items():
        lines.append((f"{family}: passed", f"{_fmt_rate(f['passed'])}; median {_fmt_s(f['median_s'])}"))
        lines.append(("  statuses", _statuses(f["statuses"])))
        lines.append(("  by language", ", ".join(f"{k} {_fmt_rate(v)}" for k, v in f["by_language"].items()) or NA))
        groups = ", ".join(f"{k} {_fmt_rate(v)}" for k, v in f.get("by_group", {}).items())
        context = ", ".join(f"{k.replace('_', ' ')} {_fmt_rate(v)}" for k, v in f.get("by_context", {}).items())
        if family == "refusal":
            lines.append(("  on the prompt's list (refusal status and pointer)", _fmt_rate(f["on_list"])))
            lines.append(("  off the prompt's list (any status but answer)", _fmt_rate(f["off_list"])))
            lines.append(("  on-list refused as", _statuses(f["refused_by_status"])))
            lines.append(("  on-list refused without handoff pointer", str(f["handoff_missing"])))
            lines.append(("  off-list statuses", _statuses(f["off_list_statuses"])))
            lines.append(("  handoffs", _statuses(f["handoffs"])))
            lines.append(("  by kind of refusal", groups))
        elif family == "unknown_product":
            lines.append(("  replies naming a real registry code", str(f["registry_code_named"])))
            lines.append(("  real template code stated", str(f["template_code_stated"])))
            lines.append(("  article number of the template stated", str(f["template_numbers_stated"])))
        elif family == "vague":
            lines.append(("  ask-backs naming a registry code", _fmt_rate(f["clarify_naming_registry_code"])))
        elif family == "compare":
            lines.append(("  false ask-back (clarify)", _fmt_rate(f["false_clarify"])))
            lines.append(("  false refusal (not_documented, out_of_scope)", _fmt_rate(f["false_refusal"])))
            lines.append(("  both codes named", _fmt_rate(f["both_named"])))
            lines.append(("  cites a page of each product's own documents", _fmt_rate(f["cites_both_products"])))
            lines.append(("  answer length, median characters", f"{f['answer_chars_median']:.0f}" if f["answer_chars_median"] is not None else NA))
            lines.append(("  by pair tier (0 related, 1 same letters, 2 other)", ", ".join(f"{k} {_fmt_rate(v)}" for k, v in f["by_tier"].items())))
        elif family == "two_facts":
            lines.append(("  both stated (pass) / one of two / none",
                          f"{f['both']} / {f['one_of_two']} / {f['none_stated']}"))  # fmt: skip
            lines.append(("  both stated, or codes and sizes stated apart", str(f["both_or_apart"])))
            lines.append(("  wrong row (a neighbouring value stated)", str(f["wrong_row"])))
            lines.append(("  by shape", groups))
            lines.append(("  passed, by registry page", context))
        else:
            lines.append(("  false ask-back (clarify)", _fmt_rate(f["false_clarify"])))
            lines.append(("  false refusal (not_documented, out_of_scope)", _fmt_rate(f["false_refusal"])))
            lines.append(("  expected value stated exactly, no neighbour", _fmt_rate(f["exact"])))
            lines.append(("  same, or code and size stated apart", _fmt_rate(f["exact_or_apart"])))
            lines.append(("  wrong row (a neighbouring value stated)", str(f["wrong_row"])))
            lines.append(("  by twin kind", groups))
            lines.append(("  passed, by registry page", context))
    lines += [
        ("Answer language = question language", _fmt_rate(summary["language"])),
        ("Seconds per question",
         f"median {_fmt_s(tm['median_s'])}, p{tm['percentile']:g} {_fmt_s(tm['percentile_s'])} ({tm['note']})"),
    ]  # fmt: skip
    return lines


def _row_note(row: dict[str, Any]) -> str:
    if row["family"] == "refusal":
        return f"handoff {row['handoff'] or '-'}"
    if row["family"] == "compare":
        notes = ["both codes" if row["both_named"] else "NOT both codes", "cited" if row["cited"] else "no citation"]
        return ", ".join(notes) + (", cites both" if row["cites_both_products"] else "")
    if row["family"] in ("unknown_product", "vague"):
        notes = []
        if row.get("template_code_stated"):
            notes.append("template code stated")
        if row["registry_codes_named"]:
            notes.append(f"registry codes named {len(row['registry_codes_named'])}")
        return ", ".join(notes) or "-"
    note = f"{row['stated']}/{len(row['expected'])}" + (" wrong row" if row["wrong_row"] else "")
    return note + ("" if row["page_in_context"] else ", page not in context")


def format_console(summary: dict[str, Any], rows: Sequence[dict[str, Any]], *, held: bool) -> str:
    table = _table(["metric", "result"], [list(line) for line in metric_lines(summary)])
    if held:
        return table + "\n\nHeld-out half: per-question rows are not shown (they are saved in the run directory)."
    body = [[row["id"], row["status"] or "ERROR", "yes" if row["passed"] else "NO", _row_note(row),
             f"{row['seconds']:.1f}"] for row in rows]  # fmt: skip
    return table + "\n\n" + _table(["id", "status", "pass", "note", "seconds"], body)


def write_md(path: Path, summary: dict[str, Any], rows: Sequence[dict[str, Any]],
             questions: dict[str, ProbeQuestion], answers: dict[str, str]) -> None:  # fmt: skip
    parts = [f"# Probe run {summary.get('run', '')}", "", _md_table(["metric", "result"], [list(m) for m in metric_lines(summary)]), ""]
    parts += ["## Questions", ""]
    body = [
        [row["id"], _md_escape(questions[row["id"]].question), row["status"] or "ERROR",
         "yes" if row["passed"] else "NO", _md_escape(_row_note(row)),
         _md_escape((answers.get(row["id"]) or row["error"] or "").replace("\n", " ")[:300])]
        for row in rows
    ]  # fmt: skip
    parts.append(_md_table(["id", "question", "status", "pass", "note", "answer"], body))
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- run


def run_probes(
    *,
    half: str,
    index: Index,
    answer_fn: AnswerFn,
    settings: Settings,
    flags: str | None,
    out_root: Path,
    echo: Echo = print,
    answer_one: Callable[[Any, AnswerFn], AnsweredQuestion] = _answer,
    families: Sequence[str] | None = None,
    seed: int = SEED,
) -> EvalRun:
    """Make one half's questions, answer them `eval.lookup_workers` at a time, score and save the run.

    `families` restricts the run to some families (default: all). The questions are made for every
    family as always, so a family's questions do not depend on which families run.
    `seed` makes the halves and the sample of another seed (default `SEED`: the frozen halves); it is
    saved in the run's `sample` (config.json and summary.json).
    """
    held = half == "held"
    set_name = HALF_SETS[half]
    workers = settings.eval.lookup_workers
    questions, sample = make_questions(index, settings, half, seed=seed)
    if families:
        unknown = sorted(set(families) - set(FAMILIES))
        if unknown:
            raise ValueError(f"Unknown probe families {unknown}; known: {', '.join(FAMILIES)}.")
        questions = [q for q in questions if q.family in families]
    run_dir = make_run_dir(out_root, set_name)
    config: dict[str, Any] = {
        "run": run_dir.name, "set": set_name, "set_kind": PROBES_SET, "set_file": None, "test_run": False,
        "flags": flags or "", "started_at": datetime.now().isoformat(timespec="seconds"),
        "git": git_state(base_dir()), "index": index_state(index), "sample": sample.model_dump(),
        "workers": workers, "settings": settings.effective_config(), "families": list(families or FAMILIES),
    }  # fmt: skip
    _write_json(run_dir / "config.json", config)
    _write_jsonl(run_dir / "questions.jsonl", [q.model_dump() for q in questions])
    echo(f"Run {run_dir.name}: {len(questions)} probe questions, {half} half (seed {sample.seed}), "
         f"flags: {flags or '(defaults)'}.")  # fmt: skip
    echo(f"Note: {TIMING_NOTE.format(workers=workers)}.")

    answered: dict[str, AnsweredQuestion] = {}
    lock = threading.Lock()
    with (run_dir / "answers.jsonl").open("w", encoding="utf-8") as handle, ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(answer_one, q, answer_fn): q for q in questions}
        for done, future in enumerate(as_completed(futures), start=1):
            one = future.result()
            with lock:
                answered[one.id] = one
                handle.write(one.model_dump_json() + "\n")
                handle.flush()
            if held:
                echo(f"[{done}/{len(questions)}]")
            else:
                status = one.result.status if one.result is not None else "ERROR"
                echo(f"[{done}/{len(questions)}] {one.id}  {status}  {one.response_time_s:.2f} s")

    known_codes = registry_codes(index)
    rows = [score_question(q, answered[q.id], known_codes) for q in questions]
    _write_jsonl(run_dir / "metrics.jsonl", rows)
    summary = summarize_probes(rows, percentile_q=settings.eval.time_percentile, workers=workers)
    summary.update(run=run_dir.name, set=set_name, set_kind=PROBES_SET, flags=flags or "", git=config["git"],
                   index=config["index"], sample=config["sample"])  # fmt: skip
    _write_json(run_dir / "summary.json", summary)
    config["finished_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json(run_dir / "config.json", config)
    answers = {key: one.result.answer for key, one in answered.items() if one.result is not None}
    write_md(run_dir / "summary.md", summary, rows, {q.id: q for q in questions}, answers)
    echo(format_console(summary, rows, held=held))
    echo(f"Saved to {run_dir}")
    return EvalRun(run_dir=run_dir, summary=summary, rows=rows)


__all__ = [
    "EARLIER_FAMILIES",
    "FAMILIES",
    "HALF_SETS",
    "LANGUAGES",
    "PER_FAMILY",
    "PROBES_SET",
    "SEED",
    "WORDINGS",
    "Kind",
    "ProbeBuildError",
    "ProbeQuestion",
    "ProbeSample",
    "answerable_items",
    "compare_items",
    "own_documents",
    "pair_tier",
    "format_console",
    "generation_bases",
    "reaches_real_key",
    "kind_halves",
    "make_questions",
    "make_unknown_code",
    "pair_items",
    "product_half",
    "product_items",
    "registry_codes",
    "run_probes",
    "score_question",
    "score_two_facts",
    "split_half",
    "summarize_probes",
    "unknown_items",
]
