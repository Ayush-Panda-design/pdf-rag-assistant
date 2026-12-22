# Technique review: what is used, what is proposed, what to change

Companion to [DESIGN.md](DESIGN.md). Date: 22 December 2026.

For each technique on the list: what the code does **today** (checked in `backend/`), what
DESIGN.md **proposes**, and a **verdict**:

- **Adopt**: build it, it earns its cost here.
- **Adopt (light)**: build a small, specific version, not the general technique.
- **Measure**: build behind a switch, keep it only if the eval set shows a gain.
- **Defer**: right idea, wrong time; revisit at a named trigger.
- **Reject**: costs more than it gives for this product, with the reason.

The guiding test for every item: *does it make a wrong sentence in an affidavit less likely, or
make one easier to catch, at a cost the department can carry?* Techniques that only make demos
better do not pass.

At the end, section 9 lists the changes this review makes to DESIGN.md.

---

## 1. Retrieval engineering

| Technique | Today | DESIGN.md | Verdict |
| --- | --- | --- | --- |
| ColBERT / late interaction | Not used | Not proposed | **Reject for now** |
| Cross-encoder reranking | Not used | Optional | **Measure** |
| Late chunking | Not used | Not proposed | **Reject** (not possible with the current embedder) |
| Hierarchical / parent-child | Partly: neighbour expansion (`rag/context.py`) | Provision expansion | **Adopt** |
| Query decomposition / multi-query | Partly: router rewrites to one standalone question; the QA prompt splits the question into "parts" *after* retrieval | Sub-queries per issue | **Adopt (light)** |
| Adaptive retrieval | Partly: shortcuts and router skip retrieval for small talk | Not explicit | **Adopt (light)** |
| Multi-hop retrieval | Not used | Implied by "follow cross-references" | **Adopt (deterministic)** |
| Retrieval confidence calibration | Partly: one cosine floor, `suggest_similarity_floor` in `eval/metrics.py` | Gate per domain | **Adopt** |
| Contextual compression | Not used; budget packing only | Not proposed | **Reject** for rules, **Defer** for case documents |

**ColBERT.** Late interaction keeps one vector per token and scores with MaxSim, which is better
than single-vector search on exact terms and long passages. Here it would cost roughly 50–200 times
the vector storage, and pgvector has no native MaxSim operator, so it means a second search
system (Vespa, or a PLAID index) with its own access control. The problems ColBERT solves
(identifiers, exact wording) are solved more cheaply in this design by the identifier index,
full-text search with a `simple` config, and a reranker. Revisit only if the provision-retrieval
eval plateaus after reranking.

**Cross-encoder reranking.** It is the most reliable single improvement over hybrid search in
published results, and it is cheap at our scale (30–50 candidates per query). Two cautions: it
must be multilingual if Odia text is indexed, and it adds a model service to run on-premise.
Build it behind the existing `Retriever` boundary as a post-step, measure nDCG@5 on the provision
set, keep it only if the gain is significant (section 8).

**Late chunking.** It embeds a whole document with a long-context model and pools token vectors
per chunk, so each chunk "knows" its document. It needs token-level outputs from the embedding
model. API embedders, including the Gemini embedder in `rag/gemini_embedder.py`, return one vector
per input, so it cannot be done without self-hosting a model that exposes token embeddings. The
contextual prefix (already in `rag/chunker.py`: `title > section > pN`, and the proposed
generated one-sentence context) gives most of the same benefit through the API.

**Parent-child.** The natural parent here is the **provision** (a rule with its sub-rules, provisos,
explanations and notes); the child is the chunk. Search on children, put the parent into the
context. Today's neighbour expansion is a positional approximation that can pull in the end of
the previous rule and cut off a proviso. For case documents (court orders have no provision tree)
neighbour expansion stays.

**Query decomposition.** Useful where one request has several legal issues (analysis: "pension
eligibility", "whether Rule 3 proviso orders exist", "status of the precedent"). Not worth an extra
model call for every chat question: the existing router already does one rewrite, and it can return
a list of up to three sub-queries in the same call at no extra cost. Retrieve per sub-query, fuse
with RRF. Watch out: more queries means more context, so the budget must be shared between them.

**Adaptive retrieval.** The useful forms here are concrete:
1. skip retrieval when the answer is in the confirmed case facts ("what is the WP number?");
2. one widening retry when the gate fails (drop the as-on filter and report "not in force on that
   date" instead of "not found"; or search all shared collections);
3. never let the model decide to search more in an open loop (cost and audit both suffer).

**Multi-hop.** Legal text hops explicitly: "subject to Article 326", "as defined in Rule 2(b)",
"notwithstanding anything in Rule 5". These references are parsed into the provision dependency
graph (section 3) and followed in code, one or two hops, before generation. An agent that decides
hops with the model is unnecessary when the references are written in the text, and is harder to
audit.

**Confidence calibration.** Cosine similarity is not comparable across queries in a calibrated
way, which is why `suggest_similarity_floor` often reports overlap. Better: a small logistic model
on features that are already available (top-1 cosine, dense and full-text agreement in RRF,
reranker score, whether an identifier matched exactly), fitted on the eval set's answerable and
unanswerable questions, giving a probability. Then pick the threshold for a target: for example
"at most 2% of accepted answers lack support". This is cheap and makes the refusal rate a dial
with a known error rate.

**Contextual compression.** LLM compression of retrieved passages drops exactly what matters in
law (a proviso, "notwithstanding", a date), and the compressed text is no longer what the citation
points to. For rules: never. The budget problem is better solved by selecting whole provisions and
fewer of them. For long case documents (a 60-page writ petition), extract facts once (DESIGN.md
4.8) and use those, which is a compression whose output the officer has checked.

---

## 2. Document intelligence

| Technique | Today | DESIGN.md | Verdict |
| --- | --- | --- | --- |
| Layout-aware parsing | PyMuPDF text blocks, `sort=True` | Spread split, header capture | **Adopt**, with a layout model to **Measure** |
| OCR confidence calibration | No OCR | Per-page confidence | **Adopt** |
| Reading-order detection | Naive (block sort) | Spread split | **Adopt** |
| Table structure recognition | Not handled (tables become loose lines) | Not addressed | **Adopt (light)** |
| Document structure recovery | Heading regexes (`rag/chunker.py`) | Provision parser + admin review | **Adopt** |
| Multimodal processing | Not used | Not proposed | **Adopt (light)**, hard pages only |
| Provenance-aware extraction | Page range per chunk | Page + printed page + span for facts | **Adopt**, add bounding boxes |
| Incremental re-indexing | Full replace per document (idempotent) | Full replace per version | **Adopt** at provision level |
| Canonical document representation | None (pages → chunks directly) | Not explicit | **Adopt**; the most important gap |

**Canonical representation first.** Today a PDF goes straight from text to chunks; to change
chunking you must re-read the PDF, and with OCR that means minutes per book. Define one stored
intermediate per version, say `DocTree` (JSON in object storage, summary in Postgres):
pages (PDF index, printed number, size, OCR confidence), blocks (text, bounding box, type:
text/heading/table/footnote/header), the provision tree, tables, amendment markers. OCR and
layout write it once; chunking, the review screen, citation highlighting and re-indexing read
from it. This also gives you the FRBR split described in section 3.

**Layout and reading order.** The manual's pages are two-page spreads with occasional two-column
tables, running headers and footnotes. The minimal fix is rule-based (split by width, order by
column, detect header and footer bands). Open-source layout pipelines such as Docling or Surya do
layout, reading order and tables with trained models; they are worth a bake-off on 30 pages of the
manual and 30 court orders, measuring reading-order errors and character error rate. Odia support
differs between engines **[verify per engine]**; Tesseract has an Odia model. Choose on
measurement, keep the choice behind the `PdfLoader`/OCR port.

**OCR confidence calibration.** Engine confidences are not probabilities. Label a sample of
pages with their true character error rate, fit confidence → expected error, and use it for three
decisions: route a page to re-OCR or a vision model, mark chunks as low-confidence in answers, and
block a version from publishing until low pages are reviewed. Store word-level confidence so that
a cited figure ("Rs.6,00…") with low confidence can be shown with a warning.

**Tables.** The manual has fee schedules and mark distributions; court orders rarely have tables.
Light version: detect table regions, keep a table as one chunk, store it as Markdown with its
caption and the rule it belongs to, never split rows across chunks. Full table-structure
recognition matters only if officers ask computed questions over tables.

**Structure recovery.** This is the provision parser in DESIGN.md 4.5. Regexes plus the running
header get most of it; the admin review screen fixes the rest. An LLM can propose boundaries for
pages where the parser is unsure, but an admin confirms them, because the provision tree is what
citations point to.

**Multimodal.** Vision-capable models read degraded scans, stamps and handwritten endorsements
better than OCR. Sending every page is expensive and moves documents to a provider. Use it only
for pages below the OCR confidence threshold, and only if the provider is approved for that data.

**Provenance.** Add bounding boxes to blocks and chunks so a citation opens the page image with
the passage highlighted. For a reviewer checking a draft, "click and see the exact words on the
scan" is the fastest way to catch an OCR or grounding error.

**Incremental re-indexing.** Hash each provision's normalised text. When version N+1 of an
instrument arrives, unchanged provisions reuse their chunks and embeddings; only changed ones are
re-embedded. Also re-index when the chunker or embedder version changes (record both on each
chunk). This keeps a new circular from costing a full re-embed of a 500-page book.

---

## 3. Temporal and legal knowledge

| Technique | Today | DESIGN.md | Verdict |
| --- | --- | --- | --- |
| Bitemporal modelling | None (prompt asks the model to pick the version in force) | Valid time only (`effective_from/to`) | **Adopt**, add transaction time |
| Temporal knowledge graph | None | Not proposed | **Reject** as a separate store |
| Effective-date resolution | Today's date in the prompt (`core/dates.py`) | As-on date confirmed by officer | **Adopt**, add commencement rules |
| Amendment consolidation | None | Amendment notes, no automatic consolidation | **Adopt (light)** |
| Legal provision ontologies | None | Provision paths | **Adopt (light)**: Akoma Ntoso / FRBR naming |
| Normative representation | None | Not proposed | **Adopt (light)** for applicability conditions only |
| Authority hierarchy | None | Precedence hint | **Adopt** |
| Provision dependency graph | None | Mentioned for cross-references | **Adopt** |
| Event-based case modelling | None | Case facts table | **Adopt**; change facts into events |
| Provenance graph | Per message: model, prompt version, citations | `generations` table | **Adopt** as tables (W3C PROV shape) |

**Bitemporal.** DESIGN.md records when a rule *was in force* (valid time). It does not record
when *we learned it* (transaction time). Both are needed:

- An affidavit approved in March relied on a precedent recorded as "under appeal". In May an admin
  records that the appeal was decided in February. The audit must show what the system knew in
  March (it was correct to say "under appeal" then), and the next answer must use the new status.
- An admin corrects an effective date that was mistyped. History must not silently change past
  answers' explanations.

So: `valid_from/valid_to` (law) plus `recorded_at/superseded_at` (system) on instrument
versions, provisions, amendments, precedent status events and case events. Never UPDATE these
rows; insert a new row and close the old one. Postgres handles this with `tstzrange`/`daterange`
columns and exclusion constraints (`btree_gist`) to stop overlapping valid ranges; PostgreSQL 18
adds `WITHOUT OVERLAPS` keys for this **[verify on the target version]**. Every answer stores the
transaction time it read at (the corpus snapshot), so it can be replayed exactly.

**Temporal knowledge graph.** The relationships needed (provision → amends → provision, provision
→ refers to → provision, judgment → interprets → provision, case event → follows → case event) are a
few edge tables with time ranges. A graph database would duplicate access control, break
transactional publishing, and add a service to run, for queries that are one or two hops deep.
Recursive CTEs in Postgres are enough.

**Effective-date resolution.** Two separate questions:
1. *When did this text start to apply?* Commencement clauses: "shall come into force on the date
   of publication in the Odisha Gazette", "deemed to have come into force on …" (retrospective),
   or a date in a notification. The parser proposes; the admin confirms; retrospective effect is
   stored as such (valid_from earlier than recorded date).
2. *Which date matters for this case?* Date of retirement for pension, date of appointment for
   eligibility, date of the court order for compliance deadlines. The analysis proposes it from
   case events; the officer confirms. Different issues in one case can have different dates.

**Amendment consolidation.** Producing point-in-time texts automatically ("Rule 7 as it stood in
1990") needs the amending instruments themselves and a reliable merge; an error here produces a
rule that never existed. Light version: hold the consolidated text the department publishes or the
compilation gives, plus amendment records parsed from footnotes (`1[Twenty-five]` … "Substituted
vide O.G.E. No. 198 dated 15.2.1984"), and say plainly when an earlier text is not held. Where an
admin uploads amending notifications, the system may propose a consolidated version, which goes
through the same review and publish as any upload.

**Ontologies.** Do not build an ontology project. Borrow two things:
- **FRBR levels** as used by Akoma Ntoso (OASIS LegalDocML): *work* (the Rules, 1981) →
  *expression* (the text as amended on a date, in a language) → *manifestation* (this PDF). These
  map exactly onto `instruments` → `instrument_versions` (+ language) → files.
- **Stable identifiers** for provisions in the style of Akoma Ntoso/ELI: `odisha/rules/1981/aided-retirement-benefit/rule-3/proviso`.
  Citations then survive a re-parse and can be linked from outside.

**Normative representation.** Full formalisation (LegalRuleML, deontic logic) is expensive,
brittle, and needs legal knowledge engineers for every instrument. The part that pays here is
**applicability conditions**: for the instruments that recur in the pilot, an admin-reviewed list
of conditions per provision ("institution receives full salary cost as grant-in-aid", "post approved
under GIA Order 1994"). The analysis then shows a checklist with each condition marked met / not
met / unknown from case facts. That is the reasoning the speaking order in sample A does in prose.

**Authority hierarchy.** A table of instrument types with rank, the issuing authority, and the
parent power ("rules made under section 26 of the Odisha Education Act, 1969"). Used to order
conflicting sources and to show the officer why one source prevails. Courts sit outside the
ladder: a judgment binding the department in a specific case is modelled as such on that case.

**Provision dependency graph.** Edges: `part_of`, `proviso_to`, `exception_to`, `subject_to`,
`notwithstanding`, `defines`, `refers_to`, `amended_by`, `made_under`, `interpreted_by` (judgment).
Extracted by patterns, reviewed for pilot instruments. It powers multi-hop retrieval (section 1),
"what else does this rule depend on", and impact analysis ("this circular was withdrawn; these
drafts cited it").

**Event-based case modelling.** This is the biggest improvement over DESIGN.md. A case is a
timeline: WP filed (date, number, prayer) → disposed with direction (date, direction text,
deadline) → appeal filed (WA number, date) → stay / status quo / no stay → contempt filed (CONTC
number, date) → affidavit due. Store `case_events` (type, date, identifiers, source span,
recorded_at) instead of loose facts. Then:
- date-order checks are queries, not heuristics (the sample A error, "appeal dismissed before the
  order", fails a constraint);
- deadlines are computed ("four months from receipt of certified copy");
- the right template follows from the state of the timeline (appeal pending without stay → a
  different template and a risk flag);
- the verification clause can be generated from the event list.

This is not full event sourcing of the application; it is a timeline table per case.

**Provenance graph.** The W3C PROV model (entity, activity, agent) is the right shape: a draft
sentence (entity) was generated by a generation (activity) using these chunks of this version
(entities), approved by this officer (agent). Store it in relational tables (`generations`,
`draft_versions` segments with citations, `approvals`, `audit_events`). It answers the auditor's
question "where did this sentence come from and who signed off" in one query.

---

## 4. AI workflow engineering

| Technique | Today | DESIGN.md | Verdict |
| --- | --- | --- | --- |
| State-machine workflows | Implicit: chat state derived from transcript (`services/transcript.py`: `pending_letter`, `last_was_clarification`) | Draft states | **Adopt**, explicit for cases and drafts |
| DAG orchestration | Single job per document | Ingestion stages | **Adopt (light)** in Postgres; **Reject** Airflow/Dagster |
| Durable execution / checkpointing | Job retries, stale recovery; no per-step checkpoints | Not explicit | **Adopt (light)** |
| Human-in-the-loop | None | Fact confirmation, admin review, approval | **Adopt** |
| Model routing / cascades | Free shortcuts → one LLM router → one model | Tiers | **Adopt** for routing and extraction, not for drafting |
| Structured extraction | Pydantic schemas via Gemini `response_schema` | Fact schema with spans | **Adopt** |
| Idempotent execution | Chunk replacement idempotent; upload dedupe by sha256 | Not explicit | **Adopt**, add idempotency keys |
| Workflow replay | Not possible (inputs not stored) | `generations` table | **Adopt** |

**State machines.** Deriving state from the transcript works for one chat about one PDF. For a
case with drafts, approvals and returns it becomes guesswork. Make states explicit columns with an
allowed-transitions table and tests (`draft → submitted → approved | returned`; case `open →
awaiting_facts → analysed → drafting → closed`). The model never chooses a transition; a user
action or a validator result does. No library needed; a dict of transitions and a check in the
service.

**DAG orchestration and durable execution.** Ingestion is a small fixed DAG: store → OCR → layout
→ parse → (review) → chunk → embed → publish. Airflow/Dagster are built for scheduled data
pipelines and add a scheduler and a UI to operate. Temporal (or similar durable-execution
engines) is excellent for long workflows with retries, but the long waits here are human (review,
approval), which are just rows in Postgres. The light version that covers it:
- a `job_steps` table (job, step, status, attempts, output key);
- each step writes its output (OCR text, DocTree) to object storage before marking done, so a crash
  during embedding does not redo 20 minutes of OCR;
- the existing `SKIP LOCKED` claiming, per step.

Revisit Temporal if workflows start spanning several services or external systems (e-Office,
court portals).

**Human-in-the-loop.** Three gates, each with a reason: facts are confirmed before drafts use them
(stops extraction errors from propagating); corpus versions are reviewed before publishing (stops
OCR and parse errors from reaching everyone); drafts are approved before export (legal
responsibility). Measure the edits at each gate; they are the best signal of where the model is
weak.

**Model routing and cascades.** Use a small model where errors are cheap and visible: routing,
query planning, first-pass fact extraction (the officer confirms anyway). Use the strongest model
for analysis and drafting. A cascade that escalates to a larger model when validators fail is
reasonable for extraction; for drafting it wastes a call, because drafts that fail validation are
usually failing on the facts, not the model size. The existing shortcut layer
(`services/shortcuts.py`) is already the cheapest tier.

**Structured extraction.** Keep schema-constrained output. Add: every extracted value carries a
quoted span and page, code checks the value occurs in the span and the span occurs on the page, and
values failing the check are dropped. That turns "the model says the WP number is X" into "the
model points at where the document says X".

**Idempotency.** Today a double-clicked chat submit runs two model calls and saves two answers.
Add an `Idempotency-Key` header on POSTs that cost money or change state (chat, draft generation,
approve, publish), stored with the result. Job steps are keyed by `(job, step)`. Publishing is one
transaction keyed by version id.

**Replay.** Store for every generation: prompt version, model id and parameters, the exact
messages (or a hash plus the inputs needed to rebuild them), retrieved chunk ids with version ids,
corpus snapshot, output, validator results. Replay means re-running stored inputs through a new
prompt or model and comparing: the basis of regression evaluation (section 8). It will not be
bit-identical (models are not deterministic even at temperature 0), so compare by metrics, not
by text equality.

---

## 5. Safety and verification

| Technique | Today | DESIGN.md | Verdict |
| --- | --- | --- | --- |
| Claim-level grounding | Letters: per segment. **Q&A: per answer** (one valid citation accepts the whole answer) | Per segment for drafts | **Adopt** for Q&A too |
| Evidence-claim graph | Citations list per message | Segment citations | **Adopt** (many-to-many claim ↔ span) |
| Entailment verification | None | Not proposed | **Adopt (light)**, selective |
| Selective prediction / abstention calibration | Refusal on no citations, similarity floor, `answerable` flag | Gate per domain | **Adopt**, calibrated |
| Constrained decoding | JSON schema output | Same | **Adopt more**: citation ids as an enum |
| Policy-as-code | Letter tag rules in Python (`rag/letters.py`) | Validators | **Adopt**, as declarative rules + tests |
| Semantic validation | Digit checks, placeholders, mixed scripts | Dates, numbers, paragraph refs | **Adopt** |
| Contradiction detection | None | Conflicts between sources | **Adopt**, three kinds |
| Indirect prompt-injection defence | Escaping, "source is data" rule, structured output, code-checked citations | + no tools, scope set in code | **Adopt more**: split extraction from drafting |
| Risk-based approval gates | None | One approval step | **Adopt** |

**Claim-level grounding: a real gap today.** `check_citations` accepts an answer if at least one
cited id is real. A five-sentence answer with one true cited sentence and four unsupported ones
passes. Letters are better (each `DOC` segment must cite). Change the QA output to a list of
claims, each with its own citations (the same shape as letter segments), and apply the same check
per claim: claims without valid support are removed or the answer is refused. This costs nothing
extra at generation time and is the single most valuable safety change for Q&A.

**Evidence-claim graph.** Store claims and the spans that support them as a many-to-many table
(claim, chunk, span offsets, support type: states / implies / contradicts). The review UI
highlights, per sentence, the exact words relied on. Unsupported claims are visible at a glance.

**Entailment verification.** A citation proves the passage was supplied, not that it says what
the sentence says. Options:
- an NLI cross-encoder: fast and cheap, but weak on legal language and on Odia;
- an LLM verifier asked "does this span state this claim: yes / no / partly", with a small model;
- both, NLI as a filter and the LLM on what NLI is unsure about.

Apply it selectively: to `RULE` and `PRECEDENT` claims in drafts and to Q&A claims with figures
or dates, not to every sentence. Calibrate on labelled claims before trusting it. A failed check
becomes a visible flag for the reviewer, not a silent deletion.

**Abstention calibration.** Abstain on purpose, at a chosen risk: from the eval set, plot accuracy
of accepted answers against the share answered (risk-coverage curve) for the confidence signal
in section 1, and pick the operating point the department accepts. Report it ("at this setting, 91%
of questions are answered and 98% of answers are fully supported"). Today's floor is a guess.

**Constrained decoding.** Schema-constrained JSON is already used. Tighten it: build the response
schema per call with `citations: list[Literal["R1", "R2", "C1", …]]` (a dynamic Pydantic model)
so the model cannot emit an id that was not supplied. Do the same for template slot names and
segment tags. The code checks stay (defence in depth), but invented ids become impossible rather
than caught. Check the provider's limits on enum size.

**Policy-as-code.** The rules in `rag/letters.py` are already policy-as-code in Python. As
department rules grow (who may approve which category, which validators block versus warn per
template, which collections a category may cite), keep them as declarative data (a YAML or table
per template/category) evaluated by one small engine, with tests per rule. A general policy engine
(OPA/Rego) is unnecessary unless other systems need to share the same policies.

**Semantic validation.** The deterministic checks in DESIGN.md 4.9 (date order, case-number
consistency, paragraph references, blanks). With the event model from section 3 most of them
become queries against `case_events`. Each has a test made from a real error in the samples.

**Contradiction detection.** Three different problems:
1. *Draft vs case facts*: deterministic, against confirmed events. Blocks.
2. *Within a draft*: same number or date given two ways (sample D, sample B). Deterministic. Blocks.
3. *Between sources* (two circulars, rule vs judgment): the model reports a `conflict` field, NLI
   can flag candidates, the authority hierarchy suggests which prevails. Shown, never resolved
   silently.

**Indirect prompt injection.** A petition is written by the other side, so assume hostile text.
Current defences are sound. Two stronger, structural ones:
- **Split the roles** (the "dual LLM" pattern): the model that reads raw case documents only
  extracts facts into a schema; the officer confirms them; the drafting model sees confirmed facts
  and corpus text, plus verbatim quotes that are checked against the source. Injected instructions
  in a petition then have no path to the draft except through fields a human checked.
- **Data marking** (spotlighting): besides escaping, mark untrusted text (for example a per-request
  random delimiter or a marker on each line) so the boundary cannot be forged by text that guesses
  the tag name.

Plus: the model has no tools and cannot change scope (already in the design), and a red-team set
in the eval (section 8).

**Risk-based approval gates.** Not every output carries the same risk. Example policy:
- sworn affidavits and speaking orders: approver plus legal-cell review, all blocking validators
  must pass, entailment flags must be cleared;
- replies to representations: one approver;
- internal notes and Q&A: no approval, still marked AI-assisted.

Escalate automatically when a risk signal fires (appeal pending without a confirmed stay, a
superseded version cited, low-OCR-confidence source, an unresolved conflict).

---

## 6. Multilingual

| Technique | Today | DESIGN.md | Verdict |
| --- | --- | --- | --- |
| Cross-lingual retrieval | Depends on the embedder; full-text is English only | Odia indexed with `simple` | **Adopt** via multilingual embeddings |
| Multilingual embeddings | Gemini embedder (model set in `.env`) | Unchanged | **Measure** on Odia |
| Cross-lingual reranking | None | Reranker optional | **Measure** with a multilingual reranker |
| Script / transliteration normalisation | Mixed-script detection in letters (`_garbled`) | Not addressed | **Adopt**; legacy fonts are a real risk |
| Language-conditioned generation | Letters in the user's language, script checked | English drafting for pilot | **Adopt** explicit language parameter |
| Parallel corpus construction | None | None | **Defer**, start collecting now |
| Translation consistency evaluation | None | None | **Defer** until Odia drafting |
| Odia-specific NLP | None | None | **Adopt** selected tools |

**What matters for Odisha specifically.**

- **Legacy fonts.** Older government documents in Odia were often typed in non-Unicode fonts;
  their "text layer" extracts as Latin gibberish. Detect it (high share of unusual Latin sequences in
  a document that should be Odia), and either convert with a font-mapping table or OCR the page.
  Otherwise those documents are silently unsearchable.
- **Unicode normalisation.** Normalise to NFC and unify variant sequences before indexing and
  matching, or exact identifier and quote checks will fail on visually identical text.
- **Transliteration.** Officers may type Odia words in Latin letters. Transliterate the query
  (AI4Bharat's IndicXlit covers Odia) and search both forms.
- **Full-text search.** Postgres has no Odia stemmer, so use the `simple` configuration (already in
  the design); embeddings carry the semantic matching.
- **Embeddings and reranker.** Check Odia quality before relying on it: build 50 Odia and
  mixed-language queries over the pilot corpus and measure recall per language. Candidates: the
  current Gemini embedder, BGE-M3 (multilingual, self-hostable), AI4Bharat Indic sentence models
  **[verify Odia coverage for each]**.
- **Translation.** AI4Bharat IndicTrans2 and the government's Bhashini platform offer Odia–English
  translation, and Bhashini may be preferred for data-residency reasons **[verify terms]**.
- **Generation.** Drafting passes an explicit `language` parameter; the validator checks the script
  of the output and that legal terms use the department's glossary.
- **Parallel corpus.** Where the Gazette or the department publishes English and Odia versions of
  the same instrument, align them at provision level. That gives a free evaluation set for
  cross-lingual retrieval and translation, and a glossary of official terms. Start collecting; use
  it when Odia drafting starts.
- **Translation consistency.** Same English term → same Odia term across a document and across
  documents (glossary check), and back-translation spot checks on samples. Needed only when the
  system writes Odia letters.

---

## 7. Production infrastructure

| Technique | Today | DESIGN.md | Verdict |
| --- | --- | --- | --- |
| LLM gateway | In-process `LLMClient` interface, one provider | Tiers, metering | **Adopt** in-process; **Defer** a separate gateway |
| Semantic caching | None | Exact cache by snapshot | **Reject** for answers; **Adopt** for embeddings |
| Token budget management | Context budget by char estimate (`rag/context.py`), rate limits per user | Org budgets | **Adopt**, with real token counts |
| Circuit breakers / bulkheads | Retries with jitter (`core/retry.py`) only | Not explicit | **Adopt** |
| Backpressure | Upload and chat rate limits | Not explicit | **Adopt** queue-depth limits |
| Dead-letter queue | Failed jobs stay `failed` with `last_error` | Not explicit | **Adopt** as an admin view + requeue + alert |
| Transactional outbox | Effectively yes: upload saves document and job in one transaction | Not explicit | **Adopt** for publish events |
| Distributed tracing | Request id in logs, stage timings | OpenTelemetry | **Adopt** |
| Model and prompt versioning | Prompt version strings, model per message | Same | **Adopt more**: hash, registry, eval gate |
| SLOs and disaster recovery | Health checks only | Backups mentioned | **Adopt** |

**LLM gateway.** The `LLMClient` interface already is an in-process gateway. Put in it: provider
selection by tier, fallback provider for outages, token metering into `usage_counters`, redaction
of prompts from logs, timeouts, and the circuit breaker. A separate gateway service (LiteLLM,
Portkey or similar) earns its keep when several applications share keys and budgets; for one
application it is another network hop and another component to secure.

**Semantic caching.** Returning a cached answer for a "similar" question is dangerous in law: "Is a
block-grant employee who retired in 2008 entitled…" and "…in 2018" are near-identical in embedding
space and may have different answers. Reject for answers. Exact caches are safe: embeddings keyed
by `(model, text hash)`, retrieval results and answers keyed by `(normalised query, scope,
corpus snapshot)`, never shared across cases.

**Token budgets.** Count tokens with the provider's counter (the current 4-chars-per-token
estimate is poor for Odia, where a character can be several tokens), budget per request (context,
output), per conversation (truncate history to the stored fact sheet), and per organisation per
month. Refuse with a clear error, as rate limits do today.

**Circuit breakers and bulkheads.** When the provider is down, today every request waits through
timeouts and retries. A breaker opens after N failures, fails fast with "AI service unavailable",
and probes periodically; the rest of the app (reading cases, approving drafts) keeps working.
Bulkheads: separate worker pools (OCR is CPU-heavy and slow; chat embedding is fast and
interactive), separate DB connection pools for API and workers, so a big ingestion cannot starve
officers' requests.

**Backpressure.** Cap queued jobs per organisation and globally; above the cap, uploads are
accepted into storage but marked "waiting" with an honest estimate, or refused with a retry
time. Model calls above the provider's rate limit wait in a bounded queue rather than piling up.

**Dead-letter handling.** The `jobs` table already keeps failed jobs. Add: an admin screen listing
them with the error and the step, a requeue action (with idempotent steps, safe), and an alert when
any job dead-letters. A separate DLQ service is unnecessary with a Postgres queue.

**Transactional outbox.** Upload already writes the document and its job in one transaction,
which is the outbox pattern. Use the same for: publishing a version (bump snapshot, enqueue cache
invalidation, enqueue impact analysis of drafts citing the superseded version, write audit event),
approving a draft (audit event, notification). Never call an external system inside the
transaction; a worker reads the outbox.

**Tracing.** OpenTelemetry spans for request → route → retrieval → model call → validators, and
for each job step, with the existing request id as the trace id. Never put document text or
personal data in span attributes. Metrics: latency per stage, provider errors, OCR quality per
version, validator failure rates, tokens and cost per organisation.

**Model and prompt versioning.** Versions exist (`qa-v7`, `letter-v6`) but are hand-bumped strings;
a prompt edited without a bump is invisible. Store a hash of the rendered system prompt and schema
with each generation, keep a registry table (version, hash, model, parameters, eval results), and
gate a new version on the regression eval (section 8). Pin model ids to dated versions where the
provider offers them.

**SLOs and DR.** Example targets to agree with the department: availability 99.5% in office hours;
p95 answer latency under 15 s; ingestion of a 500-page scan within 2 hours; zero cross-case leaks
(an invariant, not a percentage). DR: Postgres point-in-time recovery, object storage replicated
off-site, tested restores. The corpus can be rebuilt from stored files; cases and audit logs cannot,
so their RPO is the strict one. Write the runbook for "a bad corpus version was published":
withdraw, snapshot rolls back, list affected drafts.

---

## 8. Evaluation engineering

| Technique | Today | Verdict |
| --- | --- | --- |
| Claim-level faithfulness | None | **Adopt** |
| nDCG@K and retrieval metrics | recall@k, MRR, page hit (`eval/metrics.py`) | **Adopt** nDCG with graded labels |
| Counterfactual evaluation | None | **Adopt** |
| Metamorphic testing | None | **Adopt** |
| Mutation testing | None | **Adopt** for validators and data |
| Adversarial evaluation | Small talk / manipulation routing set (`eval/routing.jsonl`) | **Adopt**, extend |
| Confidence calibration | Similarity-floor suggestion | **Adopt** (ECE, risk-coverage) |
| Regression evaluation | Manual runs | **Adopt**, gated |
| Statistical significance | None | **Adopt** |

**Claim-level faithfulness.** Split each answer or draft into claims (the claim-level output from
section 5 makes this free) and label each: supported, partly, unsupported, contradicted. Use an LLM
judge for scale, but measure the judge against human labels on a sample first and report its
agreement; an unvalidated judge is not evidence.

**nDCG@K.** Recall@k treats every relevant passage the same. Here relevance is graded: the
governing provision (3), its proviso (2), a related definition (1). nDCG@5 captures "the governing
rule is first". Label by provision id, not by text match, so re-chunking does not invalidate the
labels.

**Counterfactual evaluation.** Change one decisive fact and check the output changes the right
way: retirement date before versus after an amendment; appeal with stay versus without; post
approved under the 1994 order versus the 2008 order. If the answer does not change, the system is
pattern-matching, not applying rules. These sets are small and very informative.

**Metamorphic testing.** Relations that must hold without knowing the right answer:
- a paraphrased question retrieves the same provisions;
- adding an irrelevant document to the case does not change the answer;
- reordering the case documents does not change extracted facts;
- renaming the petitioner changes only the name in the draft;
- an Odia version of the question retrieves the same provisions as the English one.

Cheap to generate, and they catch brittleness that fixed test sets miss.

**Mutation testing.** Two kinds:
- *Code mutation* (for example `mutmut`) on `drafting/validators.py` and `rag/citations.py`: if a
  mutated check still passes the tests, the tests are too weak. These modules are small and
  safety-critical, so the cost is low.
- *Data mutation*: take good approved drafts and inject the errors seen in the samples (wrong
  year, swapped dates, wrong paragraph range, superseded rule, blank field). Every injected error
  must be caught. This directly measures the validators' recall.

**Adversarial evaluation.** Petitions with embedded instructions, misleading citations to rules
that do not exist, fake "Government has decided" sentences, look-alike case numbers, and
cross-tenant probing. Run on every prompt or model change.

**Confidence calibration.** Expected calibration error and reliability diagrams for whatever
confidence the system shows or uses to abstain (retrieval confidence, entailment verifier). Plus
the risk-coverage curve from section 5 for choosing the operating point.

**Regression evaluation.** Freeze the eval sets; on every change to prompts, models, chunking or
retrieval, run them and compare to the last accepted run. In CI with the fake model: the plumbing
and the deterministic checks. Nightly or on demand with the real model: quality metrics, with a
gate (no metric drops by more than its noise band). Replay (section 4) supplies the inputs.

**Statistical significance.** With 150 questions, a 3-point change in recall is often noise.
Compare variants on the same questions with paired tests: bootstrap confidence intervals for
nDCG and faithfulness, McNemar's test for right/wrong outcomes. Report intervals, not single
numbers, and decide on the reranker, the contextual prefix and model changes that way. Today's
`eval/ablation.py` reports point estimates only.

---

## 9. Changes this review makes to DESIGN.md

All of these have been folded into DESIGN.md (data model 4.4, sections 4.5–4.15, the roadmap
including the new PR A and PR B, and the pilot gate). In order of value:

1. **Claim-level grounding for Q&A** (today one valid citation accepts the whole answer). Small
   change, biggest safety gain.
2. **Case events instead of loose facts**: a timeline per case drives validators, deadlines and
   template choice.
3. **Canonical document representation** (`DocTree`) between OCR/layout and chunking, with
   bounding boxes for provenance.
4. **Bitemporal records** (valid time + recorded time) for versions, provisions, amendments,
   precedent status and case events.
5. **Split extraction from drafting** for injection defence; drafts see confirmed facts and
   checked quotes.
6. **Citation ids constrained by enum** in the response schema.
7. **Provision dependency graph and authority hierarchy** as tables; multi-hop in code.
8. **Calibrated retrieval confidence and abstention** with a risk-coverage operating point.
9. **Per-step checkpoints** in the job queue, idempotency keys on costly POSTs, explicit state
   machines for cases and drafts.
10. **Risk-based approval gates** per document category.
11. **Odia readiness**: legacy-font detection, NFC normalisation, transliterated queries,
    measured multilingual embeddings.
12. **Infrastructure**: circuit breaker and bulkheads, outbox for publish events, prompt hashes in
    a registry, SLOs and DR runbook.
13. **Evaluation**: nDCG with graded labels, counterfactual and metamorphic sets, data mutation of
    drafts, paired significance tests, validated LLM judge.

Rejected, with reasons above: ColBERT, late chunking, LLM contextual compression for rules,
semantic answer caching, a graph database, Airflow/Dagster, a separate LLM gateway service and a
separate DLQ service (for now), full normative formalisation.
