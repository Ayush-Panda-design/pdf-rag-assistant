# Shared rulebook platform: requirement, architecture and roadmap

Status: proposal; PR A is merged and PR B is in review. Date: 22 December 2026. Revised the same day to take in the
technique review in [TECHNIQUES.md](TECHNIQUES.md), which gives the reasoning and rejected
alternatives for each technique named here. Revised again after a consistency review:
bitemporal constraints and corrections (4.4), assertion states and litigation status (4.8),
at-least-once outbox and idempotency (4.10a), database role split and RLS (4.3a), authority
attributes without computed precedence (4.7), classification-aware provider routing (4.12),
migration chain and test layers (5, 4.15); Odia drafting (4.9a, PR 10a); module boundaries and
coupling (4.2a); annexures, deponent profiles and contempt dates (4.9), batches of similar cases
(4.9b), and the real manual as a pass condition for PR 2 and PR 4.
Scope: how to turn Evidrion (the current single-user PDF RAG app) into a platform where
administrators maintain one governed body of government rules, and officers use it to analyse
their own cases and draft official replies.

This document follows the five phases that were asked for. Every claim about the current
system points at the code it was checked against. Things that are a guess or need a decision
are marked **[decision]** or **[verify]**.

Contents

1. Phase 1: what exists today
2. Phase 2: the requirement, made precise and corrected
3. Phase 3: how the real work is done, and where AI helps
4. Phase 4: architecture
5. Phase 5: implementation roadmap
6. What "ready for a pilot" has to mean
7. Open questions
8. Sources

---

## 1. Phase 1: what exists today

### 1.1 How the current system works (checked in code)

| Area | What the code does | Where |
| --- | --- | --- |
| Upload | Size cap (20 MB), `%PDF-` header check, opened before queuing, dedupe by `(owner_id, sha256)` | `services/upload.py`, `db/models.py` (`uq_documents_owner_sha256`) |
| PDF reading | PyMuPDF text blocks in reading order, soft-wrap and hyphen repair. Refuses encrypted, image-only, empty and over 300 pages. **No OCR.** Page number = PDF page index | `rag/pdf_loader.py` |
| Cleaning | Drops page numbers and running headers/footers that repeat on 40% of pages | `rag/cleaner.py` |
| Chunking | ~800 chars, 120 overlap, heading detection (numbered, ALL CAPS, Annexure/Schedule), section label and page span kept per chunk, `title > section > pN` prefix added to the indexed text | `rag/chunker.py` |
| Storage of vectors | One `chunks` table: `owner_id`, `document_id`, vector (HNSW), `tsv` generated with the `english` config (GIN) | `db/models.py`, `migrations/versions/0001_initial_schema.py` |
| Queue | `jobs` table, `FOR UPDATE SKIP LOCKED`, 3 attempts, stale-job recovery; worker is a thread in the API process | `repositories/jobs.py`, `services/worker.py` |
| Retrieval | One SQL query: pgvector cosine top-N + full-text top-N, fused with RRF (k=60). **Always filtered by one `document_id` and one `owner_id`.** `hnsw.iterative_scan = relaxed_order` | `repositories/retrieval.py` |
| Context | Neighbour expansion around the top 3 hits, token budget (3,500), never cuts a chunk, sources numbered `S1..Sn` | `services/grounding.py`, `rag/context.py` |
| Routing | Free shortcuts, then an LLM router (`intent-v9`) that also rewrites the question to stand alone | `services/shortcuts.py`, `services/intent.py` |
| Q&A | Structured output (parts, working, answer, citations). Code drops invented source ids and refuses an answer with no valid citation. Page numbers shown come from our records | `services/qa.py`, `rag/citations.py` |
| Letters | Model returns tagged segments `DOC` / `USER` / `FORMAL`. Code enforces: DOC must cite a real source; USER may not contain digits the user never typed; FORMAL has no digits; at least one DOC; no placeholders; one redraft with the reason | `rag/letters.py`, `services/letters.py`, `prompt.py` (`letter-v6`) |
| Conversations | One conversation belongs to one owner and **one document**; each message stores kind, citations, payload, model, prompt version, tokens, latency | `db/models.py`, `services/chat.py` |
| Identity | Email/password (scrypt) and Google sign-in; sessions hashed in Postgres. **No organisations, no roles**: `owner_id` is the user id | `services/auth.py`, `api/deps.py` (`get_current_owner`) |
| LLM | `LLMClient.generate_structured` interface; only Gemini implemented; a Claude setting exists but raises "not implemented" | `llm/base.py`, `llm/gemini_client.py`, `container.py` |
| Files | Local disk; lost on restart | `storage/local.py` |
| Evaluation | Synthetic question set with evidence strings, recall@k, MRR, page hit, routing accuracy; run by hand against the live model | `backend/eval/` |
| Guard rails on the code | Layer import rules and a no-hardcoded-hosts/keys test | `tests/test_architecture.py` |

### 1.2 What can be reused as it is

These parts are good and should not be redesigned:

- **The layered structure and its test.** New packages slot in (`corpus/`, `cases/`, `drafting/`)
  under the same rules.
- **Hybrid retrieval with RRF in one SQL query.** The query shape stays; only the `WHERE` clause and
  the table change.
- **Code-checked citations.** Mapping short ids to our own records and refusing answers with no
  valid citation is the single most valuable property for this use case. It extends naturally.
- **Tagged-segment letters with code-enforced tags.** This is the right idea for official drafting.
  It needs more tags (section 4.8), not a new approach.
- **Postgres job queue with SKIP LOCKED**, retry and stale recovery.
- **The `LLMClient` and `Embedder` interfaces**, the prompt module with version strings, and
  per-message model, tokens and timings.
- **Structured errors, request ids, health checks, CI with real Postgres.**

### 1.3 What has to change, and why

| Current behaviour | Why it does not fit | Change |
| --- | --- | --- |
| Every query filters `owner_id = user` and `document_id = one` | A shared rulebook has no single owner, and a case needs many documents at once | Scoped retrieval over a set of collections plus one case (4.6) |
| `owner_id` is the only access concept | Departments, admins, approvers and auditors are needed | Organisations, memberships and roles (4.3) |
| No OCR, refuses image-only PDFs | The Education Manual is a scan (section 1.4) | OCR stage in ingestion (4.5) |
| 300 pages, 20 MB | The manual is 555 pages and 94 MB | Per-collection limits, streaming upload to object storage |
| Page = PDF page index | Each PDF page of the manual is two printed pages; officers cite printed pages and rule numbers | Store PDF page, printed page and provision path |
| Chunks know a "section" heading only | Rules are cited as "Rule 3, proviso", "Art. 46(21)" | Provision tree parsed from the text (4.5) |
| No versions, no effective dates | Rules are amended; the 1981 Retirement Benefit Rules were amended in 2024 | Versioned instruments with valid time and recorded time (4.4, 4.7) |
| `tsv` uses `english` only | Case numbers, rule numbers and Odia text are mangled or dropped by English stemming | Add a `simple` config column and an identifier index |
| Letter USER facts must be typed in chat | In this work the facts come from court orders and case files, not from chat | Case timeline of confirmed events; new `CASE` tag checked against it |
| Odia output is "ask the model to change the language" (`prompt.py` rule 5), checked only for words mixing two alphabets (`rag/letters.py`); no export, no Odia fonts, no Odia digits, no glossary, English-only UI | Correspondence with schools, institutions and petitioners is largely in Odia, and Odia is the State's official language **[verify which document kinds the department must issue in Odia]** | Odia drafting as a first-class path (4.9a) |
| Q&A accepts an answer if any one citation is real (`rag/citations.py`) | A multi-sentence answer can carry unsupported sentences | Claim-level grounding (4.8) |
| Chat state inferred from past messages (`services/transcript.py`) | Cases and drafts need reliable states and transitions | Explicit state machines (4.10a) |
| Conversation tied to one document | Officers work by case (file), not by PDF | Conversation tied to a case |
| Gemini free tier ("may use submitted content", ARCHITECTURE.md §13) | Unacceptable for government case files with personal data | Provider choice is a precondition (4.12) |
| Local disk, worker inside the API | Files lost on restart; a 555-page OCR job would starve the API | Object storage, separate worker service |
| Logs only | Need audit trail and metrics | Append-only audit log, metrics (4.11, 4.14) |

### 1.4 What the attached files show

**The Word files are not replies to citizen petitions.** All seven are court-litigation documents
from the Higher Education Department, Government of Odisha:

| Sample | Type | Structure |
| --- | --- | --- |
| A ("Draft speaking order") | **Speaking order** passed to comply with a High Court direction to "consider" a claim | Government heading, file no., numbered paragraphs: petition and prayer; the court's direction quoted; facts about the post and the grant-in-aid order it was approved under; the rule (Rule 3 of the 1981 Retirement Benefit Rules and its proviso) and why it does not apply to block-grant staff; precedents and their status (SLP dismissed on delay, so not binding in rem; another order under writ appeal); conclusion; signature; memo with copy-to list |
| B ("wpc pending") | **Show-cause affidavit in a contempt case**, where the original order was set aside on appeal and remanded | Court, CONTC no. "arising out of" W.P.(C), parties, deponent's identity and competence, history of the case, the court's order quoted, the appeal and the Division Bench order (status quo), submission that contempt is not maintainable, verification clause, notary, index of annexures |
| C, D, E, F (files named "… wa pending simplest format", "… format", "… pattern show cause") | **Show-cause affidavit**, writ appeal pending | Same skeleton; the variable parts are the case numbers, dates, the quoted direction, the rules relied on, and the WA number and status. The filenames call them "format" and "pattern": they are templates reused across a batch of similar cases |
| G | A byte-identical duplicate of D | |

What this tells us about the work:

1. **The sources are not only rules.** To write sample A you need: the court's order (case file),
   the prayer in the writ petition (case file), the rules and grant-in-aid orders (rulebook),
   earlier judgments and *their current status* (precedent register), and the status of the
   State's own appeals (litigation register). The rulebook alone answers maybe a third of it.
2. **Most output is a template with case facts filled in.** Samples C–F differ almost only in
   facts. A template library is a first-class part of the knowledge base, not an extra.
3. **The legal position is already decided by the department**; the officer is not asking the AI
   whether to comply. The decision ("await the writ appeal", "not maintainable") is an input.
4. **The samples contain the exact errors a checker should catch.** Without naming anyone:
   - Sample D says the writ petition was disposed of by an order dated 10.06.2020, and later
     refers to the same order as dated 22.11.2023. The writ petition number is from 2023, so the
     2020 date is impossible.
   - Sample B gives the contempt case as "of 2021" on the affidavit and "of 2022" on the index,
     and the writ petition as "of 2021" in one paragraph and "of 2020" in another.
   - Sample A says a High Court order was passed on 08.05.2024 and an SLP against it was
     dismissed on 19.01.2016. An appeal cannot be dismissed eight years before the order.
   - The verification clauses are copied between templates ("Paragraphs 01 to 05 … 06 to 07 …
     08 to 09") or left blank (samples E and F), so whether the ranges match each affidavit's
     own numbered paragraphs depends on manual checking. The paragraphs are mostly unnumbered in
     the files, which is what makes this easy to get wrong.
   - Samples C–F rely on "a writ appeal is pending" as the reason for not complying. A Finance
     Department circular records the High Court's view that filing an appeal **without a stay**
     does not absolve the contemnor ([Finance Dept circular 28040](https://finance.odisha.gov.in/sites/default/files/finance_circulars/28040.pdf)).
     Only sample B mentions a status-quo order. Whether a stay exists is exactly the kind of
     fact the system should ask about and flag, not decide.

   Deterministic checks for dates, case numbers and paragraph references would catch all of these
   at no LLM cost (section 4.9).

**The PDF ("THE ODISHA EDUCATION MANUAL WITH CODE")** was probed with PyMuPDF and three pages were
rendered:

- 555 PDF pages, 94 MB, created by a book scanner with an Adobe "Paper Capture" OCR text layer.
- **Each PDF page is a two-page spread** (PDF page 300 shows printed pages 596 and 597). The
  current loader would read the spread as one page, and cite "page 300" where an officer would say
  "page 596".
- The OCR layer is noisy in places (`as~ess~ent`, `m~rks`, `Examina'tiori`). Full-text search on
  that text will miss words; embeddings will degrade.
- Running headers carry the citation: `O.S.E. (M.R.C.S.) Rules, 1993` and `R. 9` on one side,
  `[Code-35]` on another. The current cleaner deletes repeated headers, which here would throw away
  the most useful metadata.
- Amendments are marked inline: `1[Twenty-five]` with a footnote `1. Substituted vide O.G.E. No. 198
  dated 15.2.1984`. That is machine-readable amendment history if it is parsed.
- It is a **private compilation** ("Compiled by … Advocate, Orissa High Court, 2023, Orissa Law
  Reviews"), with a publisher's disclaimer about errors. It mixes the Education Code, several sets
  of rules, circulars and case-law headnotes. See correction 2.3.

---

## 2. Phase 2: the requirement, made precise and corrected

### 2.1 Functional requirement

The platform has four knowledge domains, not two:

| Domain | Contents | Who writes | Who reads | Changes |
| --- | --- | --- | --- | --- |
| **A. Institutional corpus** | Acts, rules, government orders, grant-in-aid orders, circulars, notifications, office manuals | Corpus administrators of the owning department | Every authorised user of the collections it is shared with | Versioned; published through review |
| **B. Precedent register** | Judgments and orders relied on across cases, with citation, holding, and status (in force, under appeal, stayed, set aside, overruled) | Legal cell / corpus administrators | Same as A | Status changes over time; each change is dated |
| **C. Template library** | Approved formats: speaking order, show-cause affidavit (appeal pending / remanded / complied), counter affidavit, reply to representation, office memorandum, letter to Advocate General | Department administrators | Officers of that department | Versioned; approved before use |
| **D. Case workspace** (private) | The petition or writ, court orders, representations, file notings, annexures, extracted facts, conversations, drafts, approvals | The officers assigned to the case | Those officers, their approvers, auditors | Retained under the department's record rules |

When processing a case the system combines them:

`Case documents + confirmed case timeline + corpus (as on the relevant date) + precedents (with current status) + chosen template → analysis or draft → human review → approved document`

Functions, in the order an officer uses them:

1. Create a case, upload its documents (scanned or digital), link it to a department and a case
   category (writ, contempt, representation, RTI-like request, grievance).
2. **Case timeline**: the system extracts parties and dated events (petition filed, order with
   its direction and deadline, appeal, stay or no stay, contempt filed), plus the prayer and the
   reliefs claimed, each pointing to the page it came from. The officer corrects and confirms it.
   Confirmed events are what drafts may use.
3. **Analysis**: what is asked; which provisions apply and on what condition (with the
   applicability facts that decide it); exceptions and provisos; precedents and their status;
   documents or facts missing; who the competent authority is, if a source says so; the options
   open. No recommendation is presented as a decision.
4. **Questions** about the case, answered with citations to both the case documents and the corpus.
5. **Draft** from a template, with the officer's decision as an explicit input, every fact and rule
   tagged and cited, and the checks in 4.9 run before it is shown.
6. **Language**: every draft is produced in English, Odia, or both, as the template and the
   recipient require; the interface itself is available in Odia (4.9a).
7. **Review and approval**: drafts move through draft → submitted → approved/returned; only an
   approved draft can be exported without the "AI-assisted draft" marking. The system never issues
   anything.
8. **Administration**: upload and publish corpus versions, mark supersession, maintain precedent
   status, manage templates, users and roles, view audit trails and usage.

### 2.2 Non-functional requirement

- Isolation: a user can never retrieve, see, or have the model see a case they are not assigned to.
  Enforced in the data layer and again by the database (row-level security).
- Traceability: for any sentence in an approved document, show its source: case document page,
  corpus provision (instrument, version, rule number, printed page), precedent, template, or officer
  input.
- Reproducibility: any past answer or draft can be explained from stored inputs: model, prompt
  version, corpus snapshot, retrieved chunks, validator results.
- Temporal correctness: the rule version applied is the one in force on the date that matters
  for the case (often not today).
- Data protection: personal data processed under the DPDP Act, 2023 and the DPDP Rules notified in
  November 2025 ([PIB](https://pib.gov.in/PressReleasePage.aspx?PRID=2190655)); hosting and model
  provider approved by the department **[verify with the department's IT and legal cell]**.
- Human oversight at decision points, in line with the MeitY India AI Governance Guidelines of
  November 2025 ([PIB](https://pib.gov.in/PressReleasePage.aspx?PRID=2186639)).

### 2.3 Corrections to the original description

1. **"One central rulebook" should be "one governed corpus with scopes".** Rules are owned by
   different departments. The 1981 Retirement Benefit Rules, which the Higher Education samples
   apply, are amended by the School and Mass Education Department
   ([S&ME notification, 2024](https://sme.odisha.gov.in/sites/default/files/2024-10/25237.pdf)),
   while the grant-in-aid orders belong to Higher Education
   ([DHE](https://dhe.odisha.gov.in/en/grant-in-aid-matters/grant-in-aid-orders/grant-aid-orders-2008)).
   Model it as collections owned by a department and shared with others, so one department's
   admin cannot overwrite another's rules, and an officer's search covers what applies to them.
2. **A compiled law book is not an authoritative source.** The Education Manual is a private,
   copyrighted compilation with a disclaimer about errors. It is a good *finding aid*, but a
   speaking order should cite the gazetted rule. Store a `source_authority` on every version
   (gazette, department-issued, court, compilation) and show it next to each citation. Using the
   compilation in a multi-user system may also need the publisher's permission **[verify]**.
3. **"Is the benefit permitted under the rules?" is often not answerable from rules.** In every
   sample, the deciding fact is litigation status (an appeal pending, a status-quo order, an
   order set aside), or which grant-in-aid regime the post falls under. The system should name
   the facts that decide applicability and ask for them, rather than answer from rules alone.
4. **"Never claim approval or rejection" needs refining.** A speaking order *is* a decision.
   The rule should be: the system never makes a decision; a decisional sentence may appear in a
   draft only if it comes from the officer's explicit decision input, tagged as such.
5. **"Page numbers wherever possible"** must mean printed page and provision, not the PDF index,
   for scanned books.
6. **Generated letters cannot be guaranteed correct by design alone.** Citation checks prove a
   cited passage was supplied, not that it supports the sentence or is the right rule. Studies of
   commercial legal RAG tools found incorrect or misgrounded answers in roughly 17–33% of queries
   ([Magesh et al., Stanford, 2024/2025](https://law.stanford.edu/publications/hallucination-free-assessing-the-reliability-of-leading-ai-legal-research-tools)).
   The design reduces this with checks and review; the pilot must measure it.
7. **Cost.** The main saving is not "dedicated vs ChatGPT", it is: embed and OCR the corpus once
   instead of per user; use templates so the model fills slots instead of writing pages; store the
   confirmed case timeline so follow-up turns do not resend the whole petition; use a small model for routing
   and extraction. See 4.13.
8. **"Senior bureaucrats and IAS officers"** are usually the approvers and signatories. The heavy
   users will be section officers, under secretaries and legal cell staff who prepare drafts. The
   UI and permissions should be built around that chain (prepare → submit → approve).

### 2.4 Ambiguities that need an answer

Listed in section 7, with a proposed default for each so work can start.

---

## 3. Phase 3: how the work is done, and where AI helps

### 3.1 The office workflow

Indian secretariat procedure, set out centrally in the Central Secretariat Manual of Office
Procedure ([CSMOP 2022](https://moef.gov.in/uploads/2017/09/CSMOP-2022-Sixteenth-Edition.pdf)) and
mirrored in state secretariat instructions, runs roughly:

1. **Receipt and diarisation.** A petition, representation or court order arrives and is entered
   (today, often in an e-Office system) and sent to the dealing section.
2. **Examination and noting.** The dealing hand puts up a note on the file: facts, the rules and
   precedents that apply, past decisions on similar cases, and points for decision.
3. **Draft for approval (DFA).** A draft reply, order or affidavit is placed with the note
   (CSMOP chapter 9, drafting of communications).
4. **Approval** by the competent authority, which may change the draft or the decision.
5. **Issue** under the signature of an authorised officer, with a memo number and copy-to list.

Court matters add a parallel track. A writ petition disposed of with a direction ("consider the
claim in accordance with law within four months") leaves the department three moves: comply;
pass a **reasoned (speaking) order** considering and deciding the claim; or appeal (writ appeal,
SLP). If the deadline passes, the petitioner files contempt, and the officer named must file a
**show-cause affidavit**. Odisha has instructions on filing appeals and SLPs
([GAD, 06.05.2024](https://ga.odisha.gov.in/sites/default/files/2024-05/13844%20dated%2006.05.2024%20Actions%20to%20be%20taken%20for%20filing%20of%20appeals%20SLP%20regarding..pdf)),
on vacation of stays ([DHE instruction](https://dhe.odisha.gov.in/sites/default/files/2021-11/Vacation%20of%20stay%20after%20six%20months%20from%20the%20date%20of%20such%20order%20unless%20extension%20is%20granted%20for%20good%20reason%20-%20Instruction%20regarding.pdf)),
on defending officials in contempt proceedings
([Odisha](https://Odisha.gov.in/sites/default/files/2020-02/DEFENCE_OF_GOVERNMENT_SERVANTS_IN_LEGAL_PROCEEDINGS.pdf)),
and on the consequences of delay ([Finance 28040](https://finance.odisha.gov.in/sites/default/files/finance_circulars/28040.pdf)).
Those instructions are themselves part of the corpus this system should hold.
The Union government tracks its litigation in LIMBS
([report](https://thestatesman.com/india/law-ministry-unveiled-web-based-application-track-court-cases-1503090591.html/amp));
a state litigation tracker, if one exists, is the natural source for domain B and case status
**[verify which system the department uses]**.

### 3.2 How the applicable rule is found today

From the samples, the dealing hand reasons in this order:

1. What exactly does the order or petition direct or ask? (Quote it.)
2. Which instrument governs this employee or institution? (Here: which grant-in-aid order the post
   was approved under: 1994 direct payment, or 2008 block grant.) This is an **applicability fact**.
3. What does the rule say, including provisos and the power to extend it by order? Has any such
   order been issued? (Absence of an order is itself the point in sample A.)
4. Which precedents are relied on, and what is their status? (SLP dismissed on delay, so not a
   binding precedent; another order under appeal.)
5. What is the State's litigation position? (Appeal pending, status quo, remand.)
6. Conclusion, as decided by the competent authority.

Plain semantic search does step 3 reasonably and fails at 2, 4 and 5, because those are facts
and statuses, not passages. That is why the design adds structured applicability facts, a
precedent register with status, and identifier lookup.

### 3.3 Why a dedicated system beats a general chatbot here

| Need | General chatbot | This design |
| --- | --- | --- |
| Same authoritative text for every officer | Each user uploads their own copy, or the model answers from memory | One published version, the same for all |
| Rule as on a date | No notion of versions | Effective-dated versions, as-on-date retrieval |
| Exact identifiers (Rule 3, W.P.(C) No. 17067 of 2023) | Embeddings blur numbers | Identifier index and exact lookup |
| Citations that exist | Model-written | Code-checked against stored records, with quote matching |
| Formats | Re-prompted every time | Approved templates |
| Consistency of dates and numbers | Not checked | Deterministic validators |
| Who saw what, who approved | None | Audit trail, approval workflow |
| Cost | Long pasted context every turn | Shared index, cached facts, slot filling |

### 3.4 Responsible use

- The system prepares; officers decide and sign. The UI states this on every draft.
- Every output separates **facts** (with case citations), **rules** (corpus citations),
  **precedents** (with status), **officer decisions** and **suggestions**.
- "Not found" and "conflicting sources" are first-class outcomes, never papered over.
- Prompt injection is expected: a petition is written by the opposing side's advocate.

---

## 4. Phase 4: architecture

### 4.1 Overview

```mermaid
flowchart LR
    subgraph Users
        O[Officer / dealing hand]
        R[Approver]
        CA[Corpus admin]
        AU[Auditor]
    end
    O & R & CA & AU --> FE[React app]
    FE --> API[FastAPI API<br/>stateless]
    API --> PG[(Postgres + pgvector<br/>RLS on)]
    API --> OS[(Object storage<br/>S3-compatible)]
    API --> LLM[LLM gateway<br/>LLMClient tiers]
    W[Worker service<br/>OCR, parse, embed, extract] --> PG
    W --> OS
    W --> LLM
    W --> OCR[OCR engine<br/>self-hosted]
```

What is new compared with today: object storage, a separate worker service, an OCR engine,
row-level security, and model tiers behind the existing interface. Everything else is Postgres.

### 4.2 Module layout (extends the current layers)

```
backend/src/app/
  core/          + roles and permission enums
  db/            + new tables (4.4), RLS session setup
  llm/           + Claude/other clients, model tiers, classification-aware routing,
                   usage metering
  rag/           + ocr port, layout (spread split, printed page, reading order), DocTree
                   (canonical document representation), provision parser, reference
                   (dependency) parser, amendment-note parser, identifier extractor,
                   text normalisation (NFC, legacy-font detection), reranker port,
                   retrieval-confidence model
  corpus/   NEW  instrument/version lifecycle, publish, withdraw, bitemporal rules,
                 authority attributes for display (pure rules, no precedence logic)
  cases/    NEW  case event schema, timeline checks (date order, deadlines, numbers)
  drafting/ NEW  templates, segment tags, validators, risk policy (moves rag/letters.py
                 here, extended); odia/ (formatters for dates, numbers and case numbers,
                 glossary check, script and Unicode checks), DOCX/PDF export with fonts
  workflow/ NEW  state machines for cases, drafts and versions; job step definitions
  repositories/ + corpus, cases, templates, precedents, audit; retrieval gains scopes
  services/      + corpus_admin, case_intake, analysis, drafting, review, audit
  api/           + /admin/*, /cases/*, /corpus/*, /templates/*, /drafts/*
```

`tests/test_architecture.py` gets the new packages in `ALLOWED`, same direction rules.

### 4.2a Module boundaries and coupling

The platform stays **one application and one Postgres database** (a modular monolith), not a
set of services. That is a deliberate tight coupling: publishing a version, its snapshot and its
outbox event, or confirming an event and bumping the case revision, must each be one transaction,
which only one database gives. Splitting services would replace those transactions with
distributed coordination for no gain at this scale (4.14). Coupling is therefore controlled
*inside* the application, by four rules.

**1. Modules own their tables and expose a small read interface.**

| Module | Owns | Others may use only |
| --- | --- | --- |
| `corpus/` | collections, instruments, versions, provisions, links, amendments, conditions, judicial status, corpus chunks, snapshots | `CorpusReader`: provision by `provision_uri` as on a date and snapshot; provisions linked to one; applicability conditions of one; search through `Retriever` |
| `cases/` | cases, parties, proceedings, events, proceeding status, case documents, case chunks | `CaseTimeline`: confirmed events and statuses at a case revision, with their assertion state; questions such as "appeal confirmed pending?", "interim relief known?" |
| `drafting/` | templates, glossary, drafts, draft versions, approvals | `DraftReader` for review and export |
| `workflow/` | transition tables, job steps, outbox, idempotency keys | `transition()`, `emit()`, `claim_job()` |
| `llm/` | provider endpoints, usage metering | `LLMClient`, `Embedder` |

Drafting validators ask `CaseTimeline`, never `case_events` directly; analysis asks
`CorpusReader`, never `provisions` directly. A module can then change its own tables (for
example the bitemporal layout of `case_events`) without editing another module. The interfaces
are plain Python protocols with dataclass results, like `Retriever` and `LLMClient` today.
`tests/test_architecture.py` gains a rule: a module's repositories may be imported only by that
module's services; other modules import its reader protocol.

**2. Cross-module references use stable identifiers, never derived row ids.** Chunks are
derived data: they are rebuilt whenever text is re-chunked or re-embedded (4.5), so a chunk id is
not a durable reference. Anything stored for audit or replay refers to what does not change:

| Reference to | Stored as | Not as |
| --- | --- | --- |
| A rule or proviso | `provision_uri` + `version_id` + character offsets of the quoted span in the provision text | `corpus_chunks.id` |
| A passage of a case document | `case_document_id` + page + character offsets in the DocTree page text | `case_chunks.id` |
| A case fact | `event_key` / `proceeding_id` + case revision | `case_events.id` (changes on correction) |
| What a call read | snapshot seq + case revision + the stable references above | a list of chunk ids alone |

`claim_evidence`, `generations` and `draft_versions` follow this. Chunk ids may be stored as well,
as a convenience for the current index, but nothing relies on them surviving. (PR A records
chunk ids for the existing personal-upload mode, where chunks are never rebuilt; corpus and case
records add the stable references.)

**3. Side effects across modules go through the outbox.** A module that changes state and needs
others to react (publish → cache invalidation and impact analysis; approval → notification and
audit export) writes an outbox event in its own transaction. It never calls the other module's
service. Consumers are idempotent (4.10a). Synchronous calls between modules are reads only.

**4. The API contract is generated, not copied.** Today `frontend/src/api/types.ts` repeats the
Pydantic schemas by hand, so every API change must be made twice and drift is caught only by a
failing screen. From PR B the TypeScript types are generated from the FastAPI OpenAPI schema by
`backend/scripts/generate_api_types.py` (a short script rather than `openapi-typescript`, whose
TypeScript 5 peer dependency conflicts with the project's TypeScript 7), committed as
`frontend/src/api/schema.gen.ts`, and a backend test fails if regenerating them changes the file.

**Coupling that is accepted and why.**

- One database and shared migrations: needed for the transactions above.
- `prompt.py` holds all prompts: it imports nothing from the app, so it is a leaf, and keeping
  prompts together makes versioning and review simpler.
- `ChatService` coordinates routing, responders and persistence. It may coordinate, but new
  behaviour (cases, analysis, drafting) goes into its own services that it calls, so it does not
  grow into the owner of every flow.

### 4.3 Identity, tenancy and permissions

Tables: `organisations` (a department or a body), `org_units` (section, cell), `memberships`
(user, org, unit, role), `case_assignments` (case, user, role on case).

| Role | Can |
| --- | --- |
| `platform_admin` | Create organisations, assign org admins. Cannot read cases |
| `org_admin` | Manage users and roles in the org, templates, quotas |
| `corpus_admin` (per collection) | Upload, review, publish, supersede versions; edit precedent status |
| `officer` | Create cases in their unit, work on assigned cases, draft |
| `approver` | Everything an officer can on assigned cases, plus approve/return drafts |
| `auditor` | Read audit trails and drafts of the org, read-only |

Rules:

- Access to a **case** = explicit assignment (or approver of the unit, if the department wants
  that) **[decision]**. Not "everyone in the department".
- Access to a **collection** = the collection is shared with one of the user's organisations.
- Permission checks live in services (as `owner_id` checks do today) **and** in Postgres
  row-level security (4.3a). RLS is defence in depth: a repository bug that drops a filter returns
  nothing instead of another officer's case.
- Sign-in: keep email/password for development; add the government's SSO (OIDC/SAML) and MFA for
  production **[verify which IdP the state uses]**. Google sign-in should be off in production.

### 4.3a Database enforcement (row-level security)

**What the code does today.** The API, the worker and Alembic all connect with the same
`DATABASE_URL` (`core/config.py`, `migrations/env.py`), so the application role creates, and
therefore owns, every table. A table owner is not subject to its table's RLS policies unless
`FORCE ROW LEVEL SECURITY` is set, and a superuser or a role with `BYPASSRLS` ignores RLS always.
RLS added on top of today's setup would therefore enforce nothing. Hosted Postgres default roles
may carry elevated attributes **[verify the attributes of the provider's default role]**.

**Roles.**

| Role | Login | Owns tables | BYPASSRLS | Used by |
| --- | --- | --- | --- | --- |
| `app_owner` | Only for the migration job | Yes (all schema objects) | No | Alembic, via a separate `MIGRATION_DATABASE_URL` |
| `app_api` | Yes | No | No | The API process |
| `app_worker` | Yes | No | No | The worker process |
| `app_breakglass` | Disabled by default | No | Yes | Emergency operations only, enabled by a named person, every use audited outside the app |

`app_api` and `app_worker` get `SELECT/INSERT/UPDATE` only on the tables they need, never
`DELETE` on bitemporal or audit tables, and no DDL. Every RLS table also has
`FORCE ROW LEVEL SECURITY`, so a mistaken connection as `app_owner` is still filtered.

**Identity, per transaction.** The service layer resolves the signed-in user, then the database
session sets, at the start of **every** transaction, `set_config('app.user_id', <uuid>, true)` (the
`true` makes it transaction-local, the same as `SET LOCAL`). It is wired once, as a SQLAlchemy
`after_begin` hook reading a request-scoped context variable, because one request can run several
transactions (today the rate limiter commits before the chat service does). Session-level `SET` is
never used: the SQLAlchemy pool, and any PgBouncer-style transaction pooler in front of Postgres,
hand the same server connection to other requests, and a session setting would leak identity
between them. Policies read `current_setting('app.user_id', true)`; when it is missing they
evaluate to false, so a forgotten setting fails closed (no rows) rather than open.

The worker sets `app.actor = 'worker'` and `app.job_id`; `app_worker` policies allow access only to
rows of the case or collection the claimed job belongs to.

**Policies.**

- *Membership tables* (`memberships`, `case_assignments`): a user sees their own rows only
  (`user_id = current user`). These policies use no subqueries, so the access functions below can
  read them without recursion.
- *Access functions*: `app.can_read_case(case_id)`, `app.can_read_collection(collection_id)`, plain
  `SECURITY INVOKER` SQL functions that check assignment, unit-approver membership or a collection
  share for the current user. Case and collection tables use them in `USING` (read) and in `WITH
  CHECK` (write: a row cannot be written into an organisation, case or collection the user cannot
  reach). Security-definer functions are avoided; where one is unavoidable it has a fixed
  `search_path` and is reviewed.
- *Corpus tables*: readable through collection shares; writable only by `app_worker` (ingestion) and
  by `app_api` for corpus admins of that collection.
- *Identity tables* (`users`, `auth_sessions`, `rate_events`): no RLS, because sign-in must look up
  a session before a user is known. Only the auth and rate-limit repositories touch them, which a
  test enforces.
- *Views* are created `WITH (security_invoker = true)` (PostgreSQL 15+); ordinary views run with the
  owner's rights and would bypass RLS.
- *Legacy tables* (`documents`, `chunks`, `conversations`, `messages`) get `owner_id = current user`
  policies in PR 1, as the first use of the mechanism.

**Who decides what.** RLS decides *visibility*: which rows a user can read or write at all. The
service layer decides *actions*: who may approve which risk tier, publish a version, move a case
or draft to its next state, or assign officers. RLS cannot express workflow, and the services must
not rely on RLS to hide data they should not have asked for: both checks run, and a disagreement
(the service allows, RLS returns nothing) is logged as a defect.

### 4.4 Data model

New tables (existing ones stay; `documents`/`chunks` keep serving the personal-upload mode until
it is retired or folded into cases).

**Two clocks on every legal record (bitemporal).** Tables marked **(BT)** below hold *assertions*:
"this was true in law over this period, and the system believed it over that period". Each row
has:

- `valid` — a `daterange` (legal dates are dates): when it applied in law. Lower bound inclusive,
  upper exclusive, unbounded upper for "still in force". A rule in force from 15.2.1984 is
  `[1984-02-15,)`.
- `sys` — an `int8range` of **revision numbers** (not timestamps): from the revision that
  recorded the row to the revision that superseded it, unbounded while still believed.
- the **key** of the thing asserted (`instrument_id` + `language` for versions; `provision_uri`
  for provisions; `(case_id, proceeding_id, status_kind)` for proceeding status; see each table).

*Why revision numbers.* `now()` is the transaction start time, and transactions commit out of order:
a row stamped 10:00:05 can commit after a reader at 10:00:06 has already looked, so a timestamp
"as of" read is not reproducible. Instead, every write to corpus tables happens inside a publish
transaction that locks the `corpus_snapshots` counter row and takes the next number; every write
to a case's events locks the `cases` row and increments `cases.revision`. Writers are serialised
per corpus and per case, and a reader that records "corpus snapshot 412, case revision 37" can
always reproduce exactly what it saw. Timestamps (`recorded_at`, `recorded_by`) are kept for
display and audit, not for as-of queries.

*Integrity constraint.* Two rows with the same key must not overlap in **both** dimensions:

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;  -- trusted extension; created by app_owner
ALTER TABLE provisions ADD CONSTRAINT provisions_bitemporal_no_overlap
  EXCLUDE USING gist (provision_uri WITH =, valid WITH &&, sys WITH &&);
```

Excluding on `valid` alone would be wrong: it would forbid keeping the superseded belief next to
the corrected one, which is the point of the second clock. Excluding on both says: *at any one
revision, the system holds at most one belief about any one day*. PostgreSQL 18 `WITHOUT
OVERLAPS` keys cover one range only, so the two-range exclusion constraint is used either way.

*Append-only, with one permitted update.* Once a row is believed (it has a `sys` range), its
content columns are never updated and it is never deleted (`app_api`/`app_worker` have no
`DELETE`; a trigger rejects any other `UPDATE`). The single permitted update closes a belief: it
changes `sys` from `[r1,)` to `[r1,r2)`, only if the upper bound is currently unbounded, and (for
versions) may set `lifecycle` from `published` to `withdrawn` in the same statement. Before
publication a corpus version and its provisions are a draft under review: `sys` is null, admins
may edit them, and retrieval cannot see them; `sys` is assigned by the publish transaction.
Case events follow the same rule from the moment they are confirmed. A correction is one
transaction at revision `r2`: close the old row, then insert the corrected row(s) with
`sys = [r2,)`. History is therefore never rewritten: the closed row, and every reader that recorded
a revision below `r2`, still see the old belief. (Alternative considered: fully insert-only rows
with a separate supersession table. It avoids even the one update but makes every as-of query a
join; not worth it here.)

*Worked example: a retroactive correction.* A precedent's status is recorded as `under_appeal`
from 19.03.2024. An affidavit is approved at case revision 10 / corpus snapshot 200. Later the legal
cell learns the appeal was in fact dismissed on 05.02.2024, and records it at snapshot 251:

| Row | Status | `valid` | `sys` | Meaning |
| --- | --- | --- | --- | --- |
| 1 | `under_appeal` | `[2024-03-19,)` | `[180,251)` | What the system believed from snapshot 180 until 251 |
| 2 | `in_force` (appeal dismissed) | `[2024-02-05,)` | `[251,)` | What the system believes from 251 on |

Replaying the affidavit at snapshot 200 returns row 1, so the audit shows it relied on what was
recorded at the time. A new answer reads at the latest snapshot and gets row 2. The correction is
retroactive in valid time (it starts before row 1 did) without changing the past in system time.
Because publishing writes an outbox event (4.10a), drafts and approved documents that cited row 1
are listed for review.

*Ending validity is also a two-row write.* When a new version takes effect on D, the old
provision rows (`valid = [from,)`) are not edited: the publish transaction closes their belief
(`sys` upper bound = this revision) and inserts copies with `valid = [from, D)`, plus the new
version's rows with `valid = [D,)`. A reader at an older revision still sees "in force, open-ended",
which is what the system believed then. `corpus_chunks` mirror their provision row's `valid` and
`sys`: the same transaction does the same to the chunks, copying the embedding (the text hash is
unchanged, so nothing is re-embedded). Chunks are derived data, so they are updated rather than
protected by the append-only trigger.

Every generation stores the corpus snapshot and the case revision it read.

**Corpus (domain A)**

| Table | Key columns | Notes |
| --- | --- | --- |
| `collections` | id, owner_org_id, name, kind (`rules`, `circulars`, `manual`, `compilation`), classification | Unit of sharing |
| `collection_shares` | collection_id, org_id | Who may read it |
| `instruments` | id, collection_id, work_uri, title, short_title, instrument_type (`act`, `rules`, `order`, `circular`, `notification`, `code`, `manual`), number, issuing_authority, parent_instrument_id (made under), subject tags | The *work* (FRBR), e.g. "Odisha Aided Educational Institutions' Employees Retirement Benefit Rules, 1981" |
| `instrument_versions` **(BT)** key: `instrument_id`, `language` | id, instrument_id, expression_uri, language, file_key, doctree_key, sha256, lifecycle (`uploaded`, `processing`, `in_review`, `published`, `withdrawn`, `failed`), valid, sys, retrospective (bool), source_authority (`gazette`, `department`, `court_certified`, `compilation`, `unofficial`), gazette_ref, published_by, published_at, ocr_quality, parser_version, classification | The *expression*: one consolidated text in one language. The file is the *manifestation*. "Superseded" is not a lifecycle value: it is a closed `valid` range (law changed) or a closed `sys` range (belief corrected). The exclusion constraint applies to published rows only (`WHERE lifecycle = 'published'`) |
| `provisions` **(BT)** key: `provision_uri` | id, version_id, provision_uri, path (`R.3`, `R.3/proviso`, `Art.46/(21)`), parent_id, kind (`rule`, `sub_rule`, `proviso`, `explanation`, `note`, `schedule`, `table`), heading, text_hash, printed_page_start/end, pdf_page_start/end, bbox list, text, valid, sys | The citation unit. Parsed, reviewed by admin. `text_hash` drives incremental re-indexing |
| `provision_links` **(BT)** key: `from`, `to`, `kind` | from_provision_id, to_provision_id or to_ref (text, when the target is not held), kind (`part_of`, `proviso_to`, `exception_to`, `subject_to`, `notwithstanding`, `defines`, `refers_to`, `amended_by`, `made_under`, `interpreted_by`), valid, sys | Provision dependency graph. Extracted by patterns, reviewed for pilot instruments; drives multi-hop retrieval and impact analysis |
| `applicability_conditions` **(BT)** key: `provision_uri`, `n` | provision_uri, n, condition text, fact_kind it tests (e.g. `gia_regime`, `retirement_date`), reviewed_by, valid, sys | Admin-reviewed checklist per recurring provision; analysis marks each met / not met / unknown |
| `legal_forms` | jurisdiction, form (`constitution`, `central_act`, `state_act`, `statutory_rules`, `statutory_order`, `executive_instruction`, `office_memorandum`, `compilation_note`), level, notes | Display ordering only (4.7); never used to hide or override a source |
| `instrument_judicial_status` **(BT)** key: `instrument_id` or `provision_uri`, `kind` | target, kind (`struck_down`, `read_down`, `stayed`, `upheld`), court, case_number, valid, sys, recorded_by | Judicial status of the *rule itself*, separate from the status of precedents |
| `corpus_chunks` | id, version_id, provision_id, collection_id, chunk_index, raw_text, indexed_text, embedding, tsv_english, tsv_simple, identifiers text[], printed pages, pdf pages, bbox list, min_ocr_confidence, chunker_version, embedder_version, classification | Retrieval unit; denormalised `collection_id`, `valid` and the provision's `sys` for filtering. Not bitemporal itself: chunks are derived and rebuilt from DocTrees |
| `amendments` **(BT)** key: `target_provision_uri`, `amending_ref` | id, amending_ref (text, and version_id if held), target_provision_uri, kind (`substituted`, `inserted`, `omitted`), valid, sys, note_text | From footnotes like "Substituted vide O.G.E. No. 198 dated 15.2.1984" |
| `corpus_snapshots` | seq (the revision number, one counter row locked by each publish), created_at, created_by, summary | Every answer records the `seq` it read; caches key on it |

Identifiers follow the FRBR levels used by Akoma Ntoso (OASIS LegalDocML): a stable
`work_uri` / `expression_uri` / `provision_uri` such as
`odisha/rules/1981/aided-retirement-benefit/rule-3/proviso`, so citations survive a re-parse.

**DocTree (canonical document representation).** Every version and case document has one stored
intermediate form, written once by OCR and layout and read by everything after: pages (PDF index,
printed number, size, OCR confidence), blocks (text, bounding box, type: text, heading, table,
footnote, header), reading order, tables as Markdown, the provision tree, amendment markers. It is
JSON in object storage (`doctree_key`), with summary columns in Postgres. Re-chunking, re-parsing,
the review screen and citation highlighting never re-run OCR.

**Precedents (domain B)**

| Table | Key columns |
| --- | --- |
| `precedents` | id, collection_id, court, case_number, parties_short, decided_on, citation (e.g. 2015 (II) ILR-CUT-94), holding_summary (admin-written), file_key |
| `precedent_status` **(BT)** key: `precedent_id` | precedent_id, status (`in_force`, `under_appeal`, `stayed`, `set_aside`, `overruled`, `dismissed_not_on_merits`), binding_effect (`in_rem`, `inter_partes`, `not_binding`), related_case_number, basis (document or note), valid, sys, recorded_by |

Judgment text is chunked into `corpus_chunks` like any instrument, so it is searchable; status is
structured, so it is always shown and never guessed.

**Templates (domain C)**

| Table | Key columns | Notes |
| --- | --- | --- |
| `templates` | id, org_id, template_group (one document kind across languages), language (`en`, `or`), kind (`speaking_order`, `show_cause_affidavit`, …), name, status, version, risk_tier, applies_when (timeline condition, e.g. "appeal filed, no stay"), numeral_style (`western`, `odia`), font_profile | |
| `glossary_terms` | org_id (null = platform-wide), english_term, odia_term, variants_rejected[], domain (`litigation`, `service`, `education`, …), approved_by, status | Approved Odia legal and administrative terms (4.9a) |
| `template_blocks` | template_id, order, block_kind (`fixed`, `slot`), text (fixed wording) or slot spec (name, source: `case_event` / `officer` / `rule` / `generated` / `computed`, required, constraints) | |
| `template_annexures` | template_id, order, label_pattern ("Annexure-A/{n}"), document_kind, required_when (timeline condition), description | Annexures a template needs (4.9) |
| `officer_profiles` | id, user_id, name, name_or, parent_name, date_of_birth, designation, office_address, post_joined_on, valid (daterange of holding that post) | Source of the deponent paragraph (4.9); personal data, readable only by the officer and drafting |

Samples C–F become one template ("show-cause affidavit, appeal pending") with slots for case
numbers, dates, the quoted direction, the rules relied on, the appeal number and status, and the
paragraph references in the verification clause (computed, not typed).

**Cases (domain D, private)**

| Table | Key columns | Notes |
| --- | --- | --- |
| `cases` | id, org_id, unit_id, category, title, reference (file no.), state (see 4.10a), risk_tier, classification, revision (the case's system-time counter), created_by, retention_until | |
| `case_assignments` | case_id, user_id, role | |
| `case_documents` | id, case_id, kind (`writ_petition`, `court_order`, `representation`, `annexure`, `status_report`, `note`), file_key, doctree_key, sha256, status, page_count, ocr_quality, language, classification, injection_flags | |
| `case_chunks` | same shape as `corpus_chunks`, keyed by `case_id` and `case_document_id` | |
| `case_parties` | case_id, role (`petitioner`, `opposite_party`, `deponent`, `contemnor`), name, name_or (Odia spelling, officer-confirmed), designation, designation_or, source span, assertion | |
| `proceedings` | id, case_id, forum (`high_court`, `division_bench`, `supreme_court`, `tribunal`), kind (`wp_c`, `wa`, `contc`, `slp`, `review`, `representation`), number, year, parent_proceeding_id, relation (`appeal_against`, `arises_from`, `remanded_from`, `contempt_of`) | Every proceeding is a row, linked in a tree: W.A. *appeal against* the order in W.P.(C); CONTC *contempt of* that order |
| `case_events` **(BT)** key: `event_key` (stable across corrections); constraint on `event_key` and `sys` only, because an event's valid time is its date `[d, d+1)` | id, event_key, case_id, proceeding_id, kind (`filed`, `order_passed`, `direction_issued`, `disposed`, `representation_received`, `retired`, `post_approved`, …), event_date, identifiers, payload JSONB (direction text, deadline rule, GIA regime, …), source_document_id, page, span_text, bbox, assertion, basis, confirmed_by, valid, sys, recorded_at | Things that happened, with dates. Date-order checks are queries, deadlines are computed |
| `proceeding_status` **(BT)** key: `proceeding_id`, `status_kind` | proceeding_id, status_kind (`disposition`, `interim_relief`), value (see 4.8: `pending`, `disposed_allowed`, `disposed_dismissed`, `dismissed_on_delay`, `withdrawn`, `remanded`, `set_aside`; `stay_of_operation`, `status_quo`, `no_interim_order`, `interim_relief_refused`, `stay_vacated`), applies_to_order (event id), assertion, as_of, basis_document_id or basis_note, confirmed_by, valid, sys | Appeal, stay, status quo and remand modelled explicitly, never inferred from absence |
| `conversations` | add nullable `case_id`; keep `document_id` for the legacy mode | |
| `drafts` | id, case_id, template_id, language (`en`, `or`), paired_draft_id (the other language of a bilingual pair), state (`draft`, `submitted`, `returned`, `approved`, `exported`), risk_tier, current_version | |
| `draft_annexures` | draft_id, n, case_document_id, label (assigned from n), pages | Annexed documents, in order; the index is built from them at export |
| `draft_batches` | id, template_id, criteria (timeline condition), as_on, created_by, created_at; `drafts.batch_id` | One batch of similar cases (4.9b) |
| `draft_versions` | draft_id, n, segments JSONB (tag, text, citations), validator_results JSONB, verifier_results JSONB, created_by (user or `system`), generation_id | |
| `claims` | id, generation_id or draft_version_id, n, text, tag, risk (`high` for rules, figures, dates) | |
| `claim_evidence` | claim_id, source reference (`provision_uri` + version_id, or case_document_id + page; 4.2a), span offsets in that source's text, chunk_id (convenience only), support (`cited_only`, `states`, `partly`, `not_stated`, `contradicts`), checked_by (`code`, `verifier`, `reviewer`) | The evidence-claim graph: many-to-many, highlights the exact words relied on |
| `approvals` | draft_version_id, step (per risk tier), action, by, at, comment | |

**Cross-cutting**

| Table | Key columns | Notes |
| --- | --- | --- |
| `generations` | id, case_id (nullable), message_id (nullable), kind, endpoint, data_class, model (pinned id), params, prompt_version, prompt_hash, corpus_snapshot_seq, case_revision, retrieved (stable references per 4.2a, plus chunk ids as a convenience), retrieval_confidence, input_ref (stored messages or the inputs to rebuild them), idempotency_key, output JSONB, tokens, cost estimate, latency, validator results | Enough to replay any call with a new prompt or model (4.15) |
| `prompt_registry` | version, prompt_hash, schema_hash, model, params, eval_run_id, status (`candidate`, `active`, `retired`) | A prompt edited without a version bump is caught by its hash |
| `job_steps` | job_id, step, status, attempts, output_key, error, started_at, finished_at | Per-step checkpoints (4.5) |
| `outbox` | event_id (UUID, generated in the writing transaction), kind (`snapshot_published`, `draft_approved`, …), aggregate_type, aggregate_id, aggregate_seq (snapshot seq, case revision or draft version), payload, created_at, available_at, attempts, last_error, delivered_at, dead_at | Written in the same transaction as the change; delivered **at least once** (4.10a) |
| `outbox_consumed` | consumer, event_id, consumed_at; primary key (consumer, event_id) | Dedup record for each consumer, written in the consumer's own transaction |
| `idempotency_keys` | user_id, route, key, request_hash, state (`in_progress`, `done`), response_ref, status_code, created_at, expires_at; primary key (user_id, route, key) | Repeated POSTs return the first result (4.10a) |
| `audit_events` | id, at, actor, org, action (`case.read`, `draft.approve`, `version.publish`, …), target, details, prev_hash, hash | Append-only (no UPDATE/DELETE grant), hash-chained so tampering is detectable |
| `usage_counters` | org, period, tokens, calls | For budgets |

Together, `generations`, `claims`, `claim_evidence`, `draft_versions`, `approvals` and
`audit_events` form a provenance graph in the W3C PROV shape (entity, activity, agent): this
sentence was generated by this call, from these chunks of this version, approved by this officer.
It lives in relational tables; one query answers "where did this sentence come from and who
signed it off".

**Why separate `corpus_chunks` and `case_chunks` instead of one table with a scope column.**
One table is simpler for one SQL query, but: retention and deletion differ (cases are deleted on
schedule, corpus never silently); RLS policies differ (collection shares vs case assignment); index
sizes and vacuum patterns differ; and a missing filter on a single table is a cross-tenant leak.
Two tables with the same column shape let one retrieval function query either or both
(`UNION ALL` of two RRF searches, fused again), at the cost of some duplicated DDL. Alternative
kept in reserve: one partitioned table with partitions per domain.

### 4.5 Ingestion

```mermaid
flowchart TD
    U[Admin uploads version<br/>or officer uploads case document] --> Q[Quarantine in object storage<br/>size/type check, sha256, virus scan]
    Q --> J[Job queued]
    J --> L{Text layer usable?<br/>incl. legacy-font check}
    L -- digital PDF --> X[Extract blocks + bboxes]
    L -- scanned, poor OCR<br/>or legacy font --> OCR[Re-OCR: English + Odia<br/>word confidences]
    OCR --> X
    X --> S[Layout: split spreads, columns,<br/>reading order, tables, printed pages]
    S --> H[Read running headers<br/>rule name, rule no.]
    H --> DT[(DocTree<br/>checkpoint)]
    DT --> P[Provision parser + reference parser:<br/>provision tree, links,<br/>amendment markers and footnotes]
    P --> C[Provision-aware chunking<br/>+ context prefix]
    C --> E[Embed changed provisions only<br/>+ index]
    E --> RV{Corpus?}
    RV -- yes --> AR[Admin review screen:<br/>page image beside provisions,<br/>low-confidence pages, valid dates]
    AR --> PUB[Publish: one transaction,<br/>old version superseded,<br/>snapshot + outbox event]
    RV -- case --> FX[Event extraction<br/>for officer to confirm]
```

**Every arrow above is a job step with a checkpoint.** `job_steps` records each step's status and
the object-storage key of its output (OCR text, DocTree, parsed provisions). A crash during
embedding resumes at embedding; it does not redo twenty minutes of OCR. Steps are keyed by
`(job, step)` and written to be idempotent, so a requeue is always safe. This is a small DAG run on
the existing Postgres queue; Airflow, Dagster or a durable-execution engine such as Temporal were
considered and are not needed while the long waits are human reviews, which are just states in
the database (see TECHNIQUES.md §4).

Details and choices:

- **OCR.** Needed for the manual and for most court orders, which arrive as scans. Recommended
  default: a self-hosted engine (Tesseract via OCRmyPDF supports English and Odia) so documents
  never leave the deployment. Alternative: a cloud document-AI service, better on poor scans but a
  data-residency question. Layout pipelines with trained models (Docling, Surya) join the same
  bake-off for reading order and tables **[verify Odia support per engine]**. Decide by measuring
  character error rate and reading-order errors on 30 sampled pages of the manual and 30 court
  orders **[decision after measurement]**.
- **OCR confidence calibration.** Engine confidences are not probabilities. On the labelled sample,
  fit word confidence → expected error rate, then use it for three decisions: re-OCR the page (or
  send it to a vision model, if the provider is approved for that data); mark chunks with
  `min_ocr_confidence` below the threshold as low-confidence in answers; block publishing until
  low pages are reviewed. A cited figure from a low-confidence word is shown with a warning.
- **Spreads and reading order.** Detect landscape pages whose width is about twice a portrait page
  and whose text splits into two columns with a page number at each top corner; split into two
  logical pages; order blocks by column, then top to bottom; separate header and footer bands.
  Keep both `pdf_page` and `printed_page`, and every block's bounding box, so a citation can open
  the page image with the passage highlighted.
- **Tables.** Detect table regions, keep a table as one chunk stored as Markdown with its caption
  and the provision it belongs to, and never split rows across chunks.
- **Odia text.** Normalise to Unicode NFC before indexing and matching. Detect legacy (non-Unicode)
  Odia fonts, whose text layer extracts as Latin gibberish, and convert with a font-mapping table or
  OCR the page; otherwise those documents are silently unsearchable.
- **Running headers before cleaning.** Today `clean_pages` drops repeated headers. For corpus
  documents, read them first (`[R. 7`, `O.S.E. (M.R.C.S.) Rules, 1993`, `[Code-251`) into page
  metadata, then remove them from body text.
- **Provision parser.** Regular expressions for "Rule n", "n.", "(n)", "(a)", "Proviso",
  "Explanation", "Note", "Article n", "Code-n", with the running header as the anchor for which
  instrument the page belongs to (the manual holds many). This produces the `provisions` tree.
  It will not be perfect; the admin review screen shows the tree next to the page image so an admin
  can fix boundaries. This review is what makes the corpus *governed*.
- **Reference parser.** Patterns for "subject to", "notwithstanding", "as defined in", "under
  section", "proviso to" and explicit rule references fill `provision_links`. Links to instruments
  not held are stored as text so the analysis can say "refers to Rule 5 of the 1977 Rules, which is
  not in the corpus". The parser also proposes commencement ("shall come into force on the date of
  publication in the Odisha Gazette", "deemed to have come into force on …") for the admin to
  confirm as the `valid` lower bound and `retrospective`.
- **Chunking.** Chunk inside provisions (a chunk never spans two rules), keep provisos with their
  rule where size allows, and prefix `instrument > Rule 3 (proviso) > p. 596`. Optionally add a
  one-sentence generated context per chunk, which Anthropic measured as cutting top-20 retrieval
  failures by 35% alone and 49% with BM25 ([Contextual Retrieval](https://www.anthropic.com/engineering/contextual-retrieval)).
  It costs one model call per chunk once per version; measure on our eval before adopting.
- **Identifiers.** Extract case numbers (`W.P.(C) No. 17067 of 2023`, `WA No. 1998/2024`,
  `CONTC No.`), rule references, order numbers and dates into a normalised `identifiers` array with
  a GIN index. Exact lookup beats embeddings for these.
- **Full text.** Add a `simple`-config `tsvector` next to the `english` one, so numbers and Odia
  words are indexed without English stemming.
- **Publishing.** Retrieval only sees `lifecycle = published` rows believed at the reader's
  snapshot. Publishing version N+1 is one transaction: lock the snapshot counter and take the next
  seq; close the belief in N's rows and insert copies whose `valid` ends where N+1 begins (4.4);
  insert N+1's rows; write an `outbox` event. A worker then invalidates caches and lists drafts in progress that cite the
  superseded version (found through `claim_evidence`), so their owners are told. Nothing is
  hard-deleted: withdrawn versions stay for audit and for answering "what did the rule say in 2015".
- **Incremental re-indexing.** Each provision's normalised text is hashed. When version N+1
  arrives, unchanged provisions reuse their chunks and embeddings; only changed ones are
  re-embedded. Chunks record `chunker_version` and `embedder_version`; changing either is a
  background re-index from the stored DocTree (no OCR), then a switch.
- **Re-embedding.** The existing `embedding_model`/`embedding_dim` check moves to the version.

### 4.6 Retrieval

One retrieval call takes a **scope**:

```
Scope(
  collections = ids the user may read (computed by the service, never by the model),
  case_id     = the case, if any (assignment checked),
  as_on       = date that decides the rule version (default: asked or taken from case events),
  snapshot    = the corpus snapshot seq to read (default: latest; a replay passes the stored one),
  case_revision = the case revision to read (default: latest; a replay passes the stored one),
  data_class  = computed from the collections and case, used for provider routing (4.12),
  include_superseded = False,
)
```

Pipeline for a question or a draft:

0. **Decide whether to retrieve (adaptive).** Free shortcuts and the router already skip retrieval
   for small talk. Add: questions answered by confirmed case events ("what is the WP number?") are
   answered from the timeline without corpus search.
1. **Plan.** The router call that already rewrites the question returns up to three sub-queries,
   one per issue ("pension eligibility of block-grant staff", "Rule 3 proviso orders issued"), in
   the same call, so decomposition costs no extra model call. Analysis plans from the case's
   issues. The context budget is shared between sub-queries.
2. **Exact lookups first.** Identifiers in the question or events (Rule 3, a WP number) resolve
   directly through the `identifiers` index, `provision_uri` and `case_events.identifiers`.
3. **Hybrid search** per sub-query over `corpus_chunks` (filtered by collections, `published`, and
   `valid @> as_on`, and `sys @> snapshot_seq`) and over `case_chunks` (filtered by
   case). Same RRF SQL as today, sub-query results fused again with RRF. pgvector 0.8 iterative
   scans handle selective filters; if a collection is small, Postgres may choose an exact scan,
   which is fine ([pgvector 0.8](https://www.postgresql.org/about/news/pgvector-0.8.0-released-2952/)).
   Odia or romanised-Odia queries are transliterated (for example with AI4Bharat IndicXlit) and
   both forms searched; cross-lingual matching relies on the embedder, whose Odia quality is
   measured before relying on it **[verify]**.
4. **Rerank (measured).** A multilingual cross-encoder over the top 30–50 candidates, behind the
   `Retriever` boundary. Kept only if it improves nDCG@5 on the provision set by a statistically
   significant margin (4.15); it adds a model service to run. ColBERT-style late interaction and
   late chunking were considered and rejected (TECHNIQUES.md §1).
5. **Expand by provision (parent-child).** Search on chunks, put the parent provision into the
   context: the whole rule with its provisos, explanations and amendment notes. For case documents
   keep neighbour expansion. No LLM compression of retrieved text: it drops provisos, and the
   citation would no longer point at what was shown.
6. **Follow references (multi-hop, in code).** For the top provisions, follow `provision_links`
   of kind `subject_to`, `notwithstanding`, `defines`, `exception_to`, one or two hops, and add the
   targets. The model never decides hops.
7. **Attach status.** Any precedent in context carries its latest status event as recorded in the
   snapshot. Any provision with an amendment after `as_on` carries a note "amended on …".
8. **Pack** with separate id prefixes so the model and the checks know the domain: `C1..` case,
   `R1..` rule, `P1..` precedent, `T1..` template text.

**Retrieval confidence.** The single cosine floor (`retrieval_min_score`) is replaced by a
calibrated probability that the context supports an answer: a small logistic model over signals
already available (top-1 cosine, dense/full-text agreement in RRF, reranker score if on, exact
identifier hit), fitted on the eval set's answerable and unanswerable questions. Per domain, the
threshold is chosen from a risk-coverage curve for a stated target, for example "at most 2% of
accepted answers lack support". Below it, one widening retry (drop the as-on filter and report
"not in force on that date", or search all shared collections), then the fixed refusal.

### 4.7 Versions, amendments and conflicts

- **Version selection is a query filter, not a model judgement.** The current QA prompt asks the
  model to pick "the version of a rule that is in force on the user's dates". With valid-time
  ranges the database does it; the prompt keeps the instruction as a fallback for circulars that
  state dates inside their text.
- **Two clocks.** Valid time picks the law that applied on `as_on`; system time (the snapshot
  revision) fixes what the system knew. A replay of a March answer uses the March snapshot even if
  a correction was recorded in May (worked example in 4.4).
- **Which date.** For pension, it is usually the date of retirement; for a contempt matter, the date
  of the order and the deadline. The analysis proposes the relevant date for each issue from the
  case timeline (different issues may need different dates) and the officer confirms it; questions
  about "now" use today (already computed in `core/dates.py`). Retrospective commencement is
  honoured: a rule "deemed to have come into force" earlier has a `valid` lower bound earlier
  than the date it was recorded.
- **Amendments held only as footnotes** (as in the manual): the consolidated text already contains
  the amended wording, and `amendments` records what changed and when. Answers about a date before
  the amendment show: "This provision was substituted on 15.2.1984; the text before that is not in
  the corpus." No invented old text. Automatic point-in-time consolidation is not attempted; where an
  admin uploads the amending notifications, the system may *propose* a consolidated version, which
  goes through the same review and publish as any upload.
- **Authority is six separate attributes, not one rank.** The earlier draft of this section used a
  global ranking ("Act > Rules > Order > Circular; later beats earlier; special beats general; a
  binding court order beats a circular") as a precedence hint. That is not safe to compute:
  "later beats earlier" holds only between instruments of the same issuing authority and form;
  "special beats general" is an interpretive maxim courts apply case by case; whether an executive
  instruction is inconsistent with statutory rules, and therefore ineffective, is a legal judgment.
  The system therefore records and shows each attribute, and computes none of these conclusions:

  | Attribute | Question it answers | Where it lives |
  | --- | --- | --- |
  | Source authority | Is this text an accurate copy? (Gazette, department-issued, court-certified, compilation, unofficial) | `instrument_versions.source_authority` |
  | Legal form | What kind of instrument is it, in which jurisdiction? | `instruments.instrument_type` → `legal_forms` |
  | Delegation | Under what power was it made? (Rules under section n of an Act; an order "in exercise of powers under the proviso to Rule 3") | `instruments.parent_instrument_id`, `provision_links` kind `made_under` |
  | Applicability | To whom and what does it apply? (institution category, grant-in-aid regime, employee class, department) | `applicability_conditions` |
  | Temporal validity | When was it in force, and was it retrospective? | `valid`, `retrospective` |
  | Judicial status | Has a court struck down, read down, stayed or upheld it? For a judgment: is it under appeal, set aside, binding in rem or only between the parties? | `instrument_judicial_status`, `precedent_status` |

  Court orders binding the department *in a particular case* are not part of this model at all:
  they are proceedings of that case (`proceedings`, `case_events`), shown in the case analysis.
- **Conflicts are surfaced, never resolved by the system.** When retrieved sources disagree, the
  model must report both (`conflict` field in the structured output), the verifier may add
  candidates, and the UI shows a conflict panel: each source with its six attributes side by side.
  `legal_forms.level` orders the panel for reading; it never hides a source, removes it from
  context, or selects a winner. If the officer decides which governs, that decision is recorded as
  an `OFFICER` input with its reason, and only then may a draft rely on it.
- **Applicability conditions.** For provisions that recur in the pilot, admin-reviewed
  `applicability_conditions` turn "does Rule 3 apply?" into a checklist: each condition is shown
  as met, not met or unknown against the confirmed case events, with the events cited. Full
  normative formalisation (LegalRuleML, deontic logic) was considered and rejected as too costly to
  maintain.
- **Precedent status.** Never inferred from text. If a precedent has no recorded status the answer
  says "status not recorded" and the admin dashboard lists it.

### 4.8 Analysis and question answering

**The case as a timeline.** A case is a tree of proceedings (`proceedings`: W.P.(C) → W.A.
against its order; CONTC for contempt of that order; SLP; remand) with dated events
(`case_events`: filed, order passed with a direction and deadline rule, disposed) and explicit
statuses (`proceeding_status`). Consequences:

- date order is a constraint on the timeline, not a heuristic over text (an SLP dismissed before
  the order it challenges fails immediately);
- deadlines are computed ("four months from receipt of the certified copy");
- the template follows from the timeline's state (appeal pending with no *confirmed* interim
  order selects a different template and raises the risk tier);
- the verification clause and the "arising out of" header are generated from the proceedings tree.

**Four assertion states.** Every party, event and status row carries an `assertion`:

| Assertion | Means | Who can set it | May a draft rely on it? |
| --- | --- | --- | --- |
| `confirmed_present` | It happened / it holds, shown by a source span | Officer confirms an extracted item | Yes |
| `confirmed_absent` | It did not happen / does not hold, **as of** a date, on a stated basis (a certified status report, the court's case-status record, the Law Officer's written statement) | Officer only, with `basis` and `as_of` required | Yes, worded with its date ("no interim order had been passed as on 10.10.2024") |
| `not_found_in_documents` | The uploaded documents were searched and do not mention it | Extraction or search, automatically | No: treated exactly like `unknown` |
| `unknown` | No information | Default | No |

Rules that follow:

- Extraction and search can produce `confirmed_present` candidates (pending the officer) and
  `not_found_in_documents`; **they can never produce `confirmed_absent`**. A missing document, or a
  document that is silent, never becomes a negative fact.
- `confirmed_absent` without `basis` and `as_of` is refused by a database check constraint.
- A `confirmed_absent` older than a staleness window set per status kind (for interim orders, for
  example 30 days **[decision]**) is shown as stale, and drafting asks for it to be re-confirmed.
- Validators and analysis treat `unknown` and `not_found_in_documents` the same: they become a
  question to the officer and a risk signal, never a statement in a draft.

**Status values, explicitly.** `proceeding_status` holds two independent kinds per proceeding,
each bitemporal:

- `disposition`: `pending`, `disposed_allowed`, `disposed_dismissed`, `dismissed_on_delay`,
  `withdrawn`, `remanded` (with the forum it returns to), `set_aside` (of the order appealed).
- `interim_relief`: `stay_of_operation` (of a named order), `status_quo`, `no_interim_order`,
  `interim_relief_refused`, `stay_vacated`.

So "W.A. pending, no stay" is `disposition = pending` (confirmed_present) plus
`interim_relief = no_interim_order` (confirmed_absent of any interim order, with basis and date).
"W.A. pending, stay unknown" is the same disposition with `interim_relief` unknown: the draft
cannot say there is no stay, and the risk tier rises. Sample B's situation is
`disposition = set_aside` plus `remanded` on the W.A., with a `status_quo` order.

**Event extraction** (once per case document, on upload, by the small model tier):

- The model fills a typed schema (parties, proceedings, events with dates and identifiers,
  directions with deadlines, statuses stated in the document, prayer, reliefs, rules relied on by
  the petitioner), each item with a page, a quoted span and a bounding box.
- Code checks every extracted value appears in the quoted span and the span appears on that page
  (fuzzy match to tolerate OCR). Failures are dropped, not shown.
- Officer confirms or edits. Confirmation and edits are writes at the next case revision; an edit
  closes the extracted row and inserts the edited one (bitemporal), so the extracted value is kept.
- **This is also the injection boundary** (4.11): only this step reads raw case text with a
  model; later steps see confirmed events and checked quotes.

**Analysis report** (on request; stored and re-used):

```
1. What is asked / directed           [C] citations
2. Timeline and deadlines              confirmed events, computed dates
3. Applicability checklist             each condition met / not met / unknown, with events cited;
                                       unknown ones listed as questions
4. Applicable provisions               [R] with version, printed page, and the six authority
                                       attributes (4.7)
5. Exceptions, provisos, powers        [R]
6. Precedents relied on and status     [P] with status event
7. Conflicts / uncertainties
8. Documents or information missing
9. Competent authority                 only if a source states it, else "not stated"
10. Options open (not a decision)      each tied to 4–6
```

This extends `QAModelOutput` (parts, working, answer) into a larger schema with per-section
citations, checked by the same `resolve_citations` logic per domain.

**Claim-level grounding for every answer.** Today `check_citations` accepts a Q&A answer if at
least one cited id is real, so a five-sentence answer with one supported sentence passes. Letters
are already checked per segment. Q&A and analysis move to the same shape: the output is a list of
claims, each with its own citations, and each claim is checked on its own. Claims that cite no
id, or only ids that were not supplied, are removed and the answer says what could not be
supported; if nothing is left, the fixed refusal. Claims and their cited spans are stored in
`claims` / `claim_evidence` (support `cited_only` until checked), so the UI highlights, per
sentence, the passage relied on. This costs no extra model call.

**What this check does and does not establish.** The code check, and the enum below, establish
only that each claim points at a passage that was actually supplied. They do not establish that
the passage says what the claim says. Nothing in this design treats citation existence as proof of
support: that comes only from the entailment verifier (for high-risk claims), from the reviewer,
or from deterministic comparison where one exists (a `QUOTE` must match the source text; a `CASE`
value must equal a confirmed field). The UI labels unverified claims as "cited, not verified".

**Citation ids constrained at decode time.** The response schema is built per call with the
citation fields typed as an enum of the ids actually supplied (`Literal["R1", "R2", "C1", …]`, a
dynamic Pydantic model), and segment tags and template slot names likewise. Invented ids become
impossible rather than caught; the code checks stay as defence in depth **[verify the provider's
enum size limits]**.

**Entailment check, selectively.** A valid citation proves the passage was supplied, not that it
says what the sentence says. High-risk claims (rules, figures, dates in Q&A; `RULE` and
`PRECEDENT` segments in drafts) go through a verifier: a small-tier model asked whether the cited
span states the claim (yes / partly / no), optionally preceded by a cheap NLI cross-encoder filter.
Calibrated on labelled claims before it is trusted. A failure is a visible flag for the officer and
the reviewer, not a silent deletion.

**Questions** reuse the existing Q&A pipeline with the new scope, source prefixes and claim-level
output. Follow-up turns send the stored timeline and analysis, not the whole petition.

### 4.9 Drafting official documents

Extend the current segment model:

| Tag | Content | Code check |
| --- | --- | --- |
| `TEMPLATE` | Fixed wording from the approved template | Must equal the template block text exactly |
| `CASE` | A fact from the case | Every number/date/case number must match a **confirmed** case event; must cite the event |
| `QUOTE` | A verbatim extract (the court's direction) | Must match the cited case or rule text, allowing only OCR-level differences |
| `RULE` | A rule or provision | Must cite `R` ids from a version effective on `as_on`; rule numbers in text must match the cited provision path |
| `PRECEDENT` | A judgment relied on | Must cite `P`; status must be shown in the analysis |
| `OFFICER` | The decision or instruction the officer gave | Text must come from the officer's decision input (stored), not model-written |
| `FORMAL` | Connective wording | No digits, no names, no decisional verbs ("approved", "rejected", "sanctioned", "not entitled") |

Generation is **slot filling**, not free writing: the template fixes structure and boilerplate,
the model writes only `generated` slots and connective text. This is cheaper (less output), more
consistent with the department's formats, and easier to check.

Deterministic validators run on every draft (no LLM). Most are queries against the case
timeline:

- Every date is valid and in order where order is implied (order date before appeal date before
  contempt date; SLP dismissal after the order appealed).
- **Draft vs case**: every case number, year and date in the draft matches a confirmed event.
- **Within the draft**: the same case number or order date is never given two ways (the errors in
  samples B and D).
- The verification clause paragraph ranges match the actual numbered paragraphs (generated from
  the draft's own structure).
- No blank fields (`dated ____`), placeholders, or template slot names left.
- Every cited version was in force on `as_on`; no superseded version unless labelled historical.
- If the draft relies on "appeal pending", the appeal's `disposition = pending` must be
  `confirmed_present`; its `interim_relief` decides the rest. `stay_of_operation` or `status_quo`
  confirmed → the draft may say so, citing the order. `no_interim_order` confirmed absent (with basis
  and date) → the draft may say so with its date, and an issue cites the instruction that filing an
  appeal without a stay does not absolve contempt (if that instruction is in the corpus).
  `unknown` or `not_found_in_documents` → the draft may not state either way; the officer is asked,
  and the risk tier rises.
- No sentence in a `CASE` segment may rest on an `unknown` or `not_found_in_documents` row.
- Decisional sentences appear only in `OFFICER` segments.
- Language and script match the draft's `language`, with the Odia-specific checks in 4.9a.

**Policy as data.** Which validators block and which only warn, which collections a category may
cite, and the risk tier of each template are declarative rules per template and case category
(a table or YAML file evaluated by one small engine in `drafting/`), each rule with a test. This
generalises today's Python rules in `rag/letters.py`; a general policy engine such as OPA is not
needed unless other systems must share the policies.

**Contradictions.** Three kinds, handled differently: draft vs case events and contradictions
within a draft are deterministic and block; contradictions between sources (two circulars, a rule
and a judgment) come from the model's `conflict` field and the verifier, are shown in the conflict
panel with their authority attributes (4.7), and are resolved by the officer.

Failures follow today's pattern: one redraft with the reason; then show the draft as not finished
with the list of problems. Issues that do not block (a reminder to annex the status report) are
shown next to the draft, as `issues` are today.

Export: DOCX built from the segments with the department's styles. Until approved, every page
carries "Draft prepared with AI assistance, not approved".

**Annexures and the index.** Every sample affidavit annexes a document (the writ appeal's status
report as "Annexure-A/1") and opens with an index listing the affidavit and each annexure with
page ranges. Both are structure, not text:

- A template declares the annexures it needs (`template_annexures`): a label pattern, the kind of
  case document (`status_report`, `court_order`, …), and when it is required, as a timeline
  condition ("required when the draft relies on an appeal being pending").
- A draft records the case documents actually annexed (`draft_annexures`), in order; labels are
  assigned from that order, never typed.
- Validators: every annexure the text refers to ("annexed herewith as Annexure-A/1") is in the
  list, and every listed annexure is referred to; a required annexure that is missing blocks; a
  status report annexed to support "appeal pending" must be the `basis_document_id` of that
  `proceeding_status` row and within its staleness limit.
- The index is generated at export with page ranges counted from the rendered affidavit and the
  annexed files, so it cannot disagree with the bundle.

**The deponent comes from a profile.** The deponent paragraph (name, parent's name, age, post,
office address, date of joining the post) is the same for every affidavit an officer swears, yet
the samples give the same officer two ages and two spellings of the surname. It is filled from
`officer_profiles`, not typed or generated: the age is computed on the affidavit's date, the
joining date is the one recorded for the post the officer holds on that date, and the spelling
is the profile's. When the officer changes post, a new profile row starts, so old drafts keep
the details true on their date. A deponent paragraph that differs from the profile blocks.

**Contempt dates.** A contempt case is driven by dates the timeline must hold, not only the
original direction's deadline: notice issued, next hearing date, the date by which the show-cause
affidavit or compliance report is due, and the date the affidavit was filed. These are
`case_events` (`notice_issued`, `hearing_listed`, `response_due`, `affidavit_filed`), confirmed
like any other event, and a **due list** shows each officer's cases by the nearest of these dates,
with the state of the draft for each. A draft may not state a hearing or due date that is not a
confirmed event.

### 4.9b Batches of similar cases

The samples are one batch: many petitioners claiming pension or leave benefits under the same
rules, relying on the same two judgments, answered the same way ("the State's writ appeal is
pending"). Drafting them one by one is where officer time goes, so drafting supports a batch:

- **Forming a batch.** The officer picks a template and a timeline condition (for example
  "contempt of an order relying on judgment X; State's appeal pending"); the system lists matching
  cases and the officer includes or excludes each. A case with an unconfirmed fact the template
  needs is listed as not ready, with what is missing.
- **Nothing case-specific is shared.** Each draft is filled from its own case's confirmed events,
  parties and annexures. What may be shared is text that depends only on the template, the
  `as_on` date and the corpus snapshot (the paragraph on the rules relied on, the status of a
  precedent): it is generated and verified once and reused, recorded as reused in each draft's
  `generations` row. Shared text depending on a precedent's status is shared only between drafts
  whose `as_on` date gives the same status.
- **Each draft is still validated and approved on its own.** The batch screen lists every draft
  with its validator results; blocked drafts drop out of the batch until fixed. Approval stays one
  action per draft, because each is sworn separately; the screen makes the action quick, not
  collective.
- **A change reaches the whole batch.** When a shared fact changes (the writ appeal is decided, a
  precedent's status is updated), the outbox event marks every unexported draft in batches that
  relied on it as needing review, and the due list shows them.

### 4.9a Odia drafting

**What exists today.** The letter prompt treats a language change as always supported, so a user
can ask for a letter in Odia and the model will try. The only check is that no single word mixes
two alphabets. There is no Odia template, no rule for which parts may be translated, no Odia date
or number formatting, no terminology control, no export (letters exist only in the chat), and the
interface is English. That is enough for a demo, not for official correspondence.

**Which documents, in which language.** Language is a property of the *template*, not a chat
request. Pleadings filed in the High Court (counter and show-cause affidavits) follow the court's
language, English; department correspondence (replies to representations, letters to schools and
institutions, office orders, speaking orders issued by the department) is often required in Odia
**[decision per template kind, with the department]**. A `template_group` holds the English and
Odia versions of one document kind; each is authored and approved separately by the department, in
its own language. Bilingual output (Odia with an English copy, or the reverse) is two drafts linked
by `paired_draft_id`, generated from the same confirmed inputs and reviewed together.

**How each segment is produced in Odia.** The rule is: *fixed wording and facts are never
machine-translated; only explanatory text is generated, and it is generated in Odia directly from
the confirmed inputs.*

| Segment | In an Odia draft | Check |
| --- | --- | --- |
| `TEMPLATE` | The Odia template's own approved wording | Equals the Odia block exactly |
| `CASE` (names, designations) | `name_or` / `designation_or` confirmed by the officer at the timeline step (proposed by transliteration, never silently generated) | Equals the confirmed Odia value |
| `CASE` (case numbers) | As the court writes them, in Latin script: "W.P.(C) No. 1234 of 2020", inside Odia text | Equals the confirmed identifier; mixed script is allowed for identifiers only |
| `CASE` (dates, amounts) | Rendered by code from the confirmed value: `DD.MM.YYYY`, Odia digits (୦–୯) or Western digits per the template's `numeral_style`, amounts in figures and, where required, in Odia words | Parsed back by code and equal to the confirmed value |
| `QUOTE` of a rule or order | Verbatim in the language of the source. If an official Odia version of the instrument is in the corpus, quote it; otherwise quote the English original and, if the template needs it, add an Odia rendering marked "ଅନୁବାଦ" (translation) as a separate `RULE` segment, never presented as the rule's text | Verbatim match against the cited version |
| `RULE` (what a rule says, paraphrased) | Generated in Odia from the cited source | Cross-lingual entailment verifier (4.8) against the source span; reviewer |
| `OFFICER` | The officer's decision, typed by the officer in Odia (or typed in English and rendered, then confirmed) | Unchanged text of the officer's confirmed input |
| `FORMAL` connective text | Generated in Odia | Same rules as in English (no digits, names or decisional verbs), plus glossary, script and Unicode checks; reviewer |

A machine-translation step for whole drafts (IndicTrans2, or Bhashini, the Government of India's
language platform) was considered. It is not the default because a translated affidavit or order
has no approved wording behind it, and errors in a translated rule are hard for a reviewer to see.
It remains useful for two narrower jobs: proposing Odia spellings of names and designations for
the officer to confirm, and producing a reading aid ("what does this English rule say") clearly
marked as unofficial. It is routed like any provider (4.12): Bhashini or a self-hosted IndicTrans2
must be approved for the data class before case text is sent to it.

**Odia-specific checks** (in `drafting/odia/`, deterministic, each with tests):

- *Unicode*: output normalised to NFC; only Odia-block characters (U+0B00–U+0B7F), Latin for
  identifiers, digits, punctuation, and ZWJ/ZWNJ where Odia conjunct shaping needs them; any
  character from a legacy-font mapping (Latin letters standing in for Odia glyphs) blocks.
- *Script*: Latin script appears only inside identifier spans (case numbers, rule references in
  the form the court uses, email addresses); a Latin word anywhere else is an issue.
- *Numbers and dates*: every number and date in the draft, whichever digit system, is parsed and
  compared with the timeline, so the English-draft validators (4.9) work unchanged on Odia drafts.
  One digit system per document, as the template says.
- *Terminology*: `glossary_terms` lists the department's approved Odia terms (for example the
  terms used for contempt petition, writ appeal, show-cause, grant-in-aid); a rejected variant, or
  an English legal term left untranslated where the glossary has an Odia term, is an issue. The
  glossary starts from the department's existing correspondence and is edited by its admins.
- *Honorifics and forms of address*: carried by the Odia template's fixed blocks, not generated.

**Export.** The current app has no export; this is built once (PR 10) with Odia in mind.
DOCX runs carry the language tag `or-IN` and a complex-script font (`w:cs`), so Word shapes Odia
correctly; the font profile per template names a Unicode Odia font (for example Kalinga, shipped
with Windows, or Noto Sans/Serif Oriya, open licence) **[decision: the department's standard
font]**. PDF is rendered in the worker with the same fonts installed in the image and embedded in
the file. Offices still on legacy (non-Unicode) Odia fonts cannot edit Unicode text in those
fonts; the export stays Unicode and the department is told **[verify what fonts the offices use]**.

**Input and interface.**

- Officers can type Odia (system keyboard or IME) or romanised Odia; romanised input to search is
  transliterated (4.6); romanised input to an `OFFICER` segment is shown transliterated for
  confirmation, never transliterated silently.
- The interface is translated (a message catalogue with English and Odia, chosen per user; the
  HTML `lang` attribute set accordingly; an Odia web font so pages render the same on every
  machine). Interface text is translated once and reviewed, not generated at run time.
- The draft editor shows the Odia draft with each segment's source; for a bilingual pair, both
  side by side.

**Model, cost and quality.** Odia output from general LLMs is weaker than English and costs more
tokens per word **[measure per candidate model]**, so:

- Odia drafts use the `draft` tier; token budgets and context limits are set from the provider's
  real token counts for Odia text (4.13).
- The draft eval (4.15) has an Odia set reviewed by Odia-literate officers; the model or provider
  for Odia is chosen on it, not on English results.
- Back-translation to English is used only as a reviewer's aid, not as a quality metric on its
  own: it hides fluency and terminology errors.

### 4.10 Review and approval

- Draft states: `draft → submitted → approved | returned → exported` (an explicit state machine,
  4.10a).
- Approver sees the draft with each segment's source highlighted on the page image, the validator
  and verifier results, and the diff from the previous version.
- Officer edits are saved as new versions; an edited `RULE` or `CASE` segment is re-validated.
- Only `approved` drafts export without the marking. Export records the approvers.

**Risk-based approval gates.** Not every output carries the same risk:

| Tier | Examples | Gate |
| --- | --- | --- |
| High | Sworn affidavits, speaking orders, counter affidavits | Approver **and** legal-cell review; all blocking validators pass; every verifier flag cleared by a named person |
| Medium | Replies to representations, letters to other offices | One approver; blocking validators pass |
| Low | Internal notes, Q&A, analysis | No approval; still marked AI-assisted |

A draft is raised a tier automatically when a risk signal fires: appeal pending with interim relief
`unknown` or not confirmed, a stale `confirmed_absent`, a superseded version cited, a source with low OCR confidence, an unresolved conflict, an
injection flag on a case document. The tiers are policy data (4.9), set by the department.

### 4.10a Workflow states and execution

- **Explicit state machines** replace state derived from the transcript (today
  `services/transcript.py` infers `pending_letter` and `last_was_clarification` from past
  messages). Cases (`open → awaiting_events → analysed → drafting → closed`), drafts (above) and
  corpus versions (4.4) each have a state column and an allowed-transitions table in `workflow/`,
  with tests. A user action or a validator result triggers a transition; the model never does.
- **Human gates** are states: events awaiting confirmation, a version in review, a draft
  submitted. Edits at each gate are counted; they show where the model is weakest.
- **Idempotent requests.** POSTs that cost money or change state (chat, analysis, draft
  generation, approve, publish, upload) accept an `Idempotency-Key` (the client sends a UUID per
  user action). Today a double-clicked chat submit runs two model calls. Behaviour:
  1. `INSERT … ON CONFLICT DO NOTHING` a row `(user_id, route, key, request_hash, in_progress)` in
     its own short transaction. The unique key, not a prior read, decides who is first.
  2. If the row already exists: same `request_hash` and `done` → return the stored response;
     same hash and `in_progress` → `409` with `Retry-After` (the first request is still running);
     different hash → `422` (a key reused for a different request).
  3. The first request runs, then stores the response and sets `done`. If it crashes, the row stays
     `in_progress` until a lease (for example two minutes) expires, after which a retry may take
     over. Model calls are not reversible, so a takeover can, rarely, cost a second model call; it
     never produces a second state change, because the state change itself (a new draft version,
     an approval) is written with its own uniqueness constraint (`(draft_id, n)`, one approval per
     step per version).
  4. Keys expire after 24 hours **[decision]**.
- **Outbox: at-least-once delivery, idempotent consumers.** No component in this design promises
  exactly-once delivery: a worker can deliver an event and crash before recording it, so it will
  deliver again. What the design guarantees is *effectively once* processing:
  - **Event identity.** `event_id` is generated inside the transaction that makes the change, so
    the event exists if and only if the change committed. `(aggregate_type, aggregate_id,
    aggregate_seq)` orders events of the same aggregate.
  - **Delivery.** A relay claims due rows with `FOR UPDATE SKIP LOCKED` (the queue pattern already
    used for `jobs`) and leases them (pushes `available_at` a minute ahead) in that short
    transaction, so it does not hold locks while consumers run; it hands each event to its
    consumers and sets `delivered_at` only after every consumer has acknowledged. A relay that dies
    leaves its events to come due again when the lease runs out. A failure increments `attempts` and sets `available_at` with
    backoff; after N attempts the row gets `dead_at` and appears on the dead-letter screen.
  - **Deduplication.** Each consumer that writes to the database inserts
    `(consumer, event_id)` into `outbox_consumed` **in the same transaction** as its effect; a
    duplicate hits the primary key and the consumer skips. Consumers with no database effect must
    be naturally idempotent: cache invalidation (deleting twice is harmless), impact analysis
    (recomputes "drafts citing superseded versions" from current state, so re-running converges).
    External effects (email notification, export to an outside system) carry `event_id` as their
    own idempotency key where the receiver supports it; where it does not, a duplicate
    notification is accepted and documented.
  - **Ordering.** Consumers must not assume global order. A consumer that needs order per aggregate
    ignores an event whose `aggregate_seq` is not newer than the last one it applied.
  - **Recovery.** A relay that dies mid-batch releases its row locks when its transaction ends;
    another relay picks the rows up. Dead letters are requeued by clearing `dead_at`, safe because
    consumers deduplicate. Delivered rows are deleted after a retention period; `outbox_consumed`
    rows are kept at least as long as an event could be redelivered.
- **Checkpointed jobs** (4.5) are claimed the same way and their steps are idempotent: each step
  writes its output under a deterministic key (`job_id/step`), so a repeated step overwrites the
  same output.
- **Replay.** `generations` stores everything needed to re-run a call with a new prompt or model
  and compare by metrics (outputs are not bit-identical even at temperature 0). This feeds the
  regression evaluation (4.15).

### 4.11 Security

- **Isolation**: service checks + RLS (4.3a) + separate tables + object storage keys prefixed by
  case id and served only through the API (no public URLs).
- **Provider boundary**: classification-aware routing with no fallback to an endpoint not approved
  for the data's class (4.12).
- **Prompt injection** ([OWASP LLM01](https://www.hackerone.com/blog/owasp-top-10-llms-2025-how-genai-risks-are-evolving)):
  - Keep and extend today's protections: source text escaped inside labelled blocks
    (`prompt.escape_source_text`), structured output only, citations checked in code.
  - **Split the roles (dual-model pattern).** Only the extraction step reads raw case documents
    with a model, and it can only fill the event schema, which the officer confirms. Analysis and
    drafting see confirmed events, corpus text, and verbatim `QUOTE` text that code has matched
    against the source. Instructions planted in a petition have no path into a draft except
    through fields a person checked. Q&A over case documents still reads raw chunks, so it keeps
    the protections below and its output is never an official document.
  - **Data marking.** Besides escaping, untrusted text is wrapped with a per-request random
    delimiter, so text that guesses the block tag cannot forge a boundary.
  - The model has no tools and no ability to change scope: collections, case and as-on date are
    set by the service from the user's session. Text in a petition can at worst distort the
    model's answer about that petition, and validators and review catch distortion of facts.
  - Flag documents containing instruction-like text ("ignore previous", "you are an AI") to the
    officer and raise the draft's risk tier, without telling the model.
  - A red-team set of petitions with embedded instructions runs in CI against the fake model
    for the plumbing, and on demand against the real model.
- **Uploads**: type sniffing, size limits, virus scan in quarantine, PDF parsing in the worker
  (not in the API process) with resource limits.
- **Data protection**: encryption at rest (database and object storage), TLS, retention per case
  category, deletion jobs that also delete chunks and files, access logs for personal data,
  hosting in India **[verify requirement]**.
- **Secrets**: unchanged approach (`.env` only, test enforces no hard-coding).

### 4.12 LLM provider

- Keep `LLMClient`. Add a Claude client (the setting exists, `container.py` raises "not
  implemented") and optionally an OpenAI-compatible client for a self-hosted open model.
- Add **tiers** in settings: `router` / `extract` / `verify` (small, cheap), `analyse` / `draft`
  (strongest). Extraction may escalate to the strong tier when its span checks fail; drafting does
  not cascade, because drafts that fail validation usually fail on facts, not model size.
- `LLMClient` is the in-process **gateway**: tier selection, classification-aware provider
  routing (below), timeouts, the circuit breaker (4.14), token metering into `usage_counters`, and
  keeping prompt text out of logs. A separate gateway service (LiteLLM, Portkey or similar) is deferred until
  several applications share keys and budgets.
- Model ids are pinned to dated versions where the provider offers them, and every prompt change
  goes through `prompt_registry` and the regression gate (4.15).
- The provider must offer: no training on inputs, a data-retention commitment, and hosting the
  department accepts. If no external provider is acceptable for case data, the self-hosted tier
  is the fallback, with quality measured on the eval set before switching **[decision]**.
- Redacting names before sending was considered and rejected as the default: drafts need the real
  names and numbers, and reversible redaction adds a failure mode. It remains an option for a
  stricter tier.

**Data classification and provider routing.** Every input the gateway sends is classified, and
every provider endpoint is approved only up to a classification. The earlier wording "a fallback
provider for outages" is withdrawn: a fallback that silently moves case data to a provider nobody
approved for it is a data-protection breach, not a resilience feature.

| Class | What it covers | Examples |
| --- | --- | --- |
| `public` | Published official text | Gazette notifications, published rules and circulars |
| `internal` | Department material not meant for the public, no personal data | Templates, unpublished circulars, compilations under licence |
| `case_sensitive` | Personal data and litigation material | Petitions, court orders in service matters, case events, drafts |
| `restricted` | Material the department marks as higher than the above **[decision]** | Vigilance and disciplinary files |

- `collections.classification`, `instrument_versions.classification` and
  `case_documents.classification` are set at upload (cases default to `case_sensitive`, and an
  officer cannot lower a case below it). `corpus_chunks` carry their version's class.
- A request's class is the **highest** class of anything in it: system prompt, retrieved chunks,
  case events, the user's message. The gateway computes it from the prompt parts it was given
  (each `PromptPart` carries its class); callers cannot pass a lower value.
- `provider_endpoints` (settings, not user data): provider, model id, region, `max_class`,
  contractual basis (no training, retention), `approved_by`, `approved_on`. An org may narrow it,
  never widen it.
- Routing: choose the configured endpoint for the tier whose `max_class` ≥ the request's class. A
  fallback, if configured, is tried **only if its own `max_class` also covers the request**. If
  none does, the call fails with a clear "provider unavailable for this case; try later" and the
  breaker state is shown; there is no downgrade path and no flag that turns this off at request
  time.
- Embeddings are routed the same way: case documents are embedded only by an endpoint approved
  for `case_sensitive` (or locally). An embedding is derived personal data.
- Every `generations` row records the endpoint and the request's class; a scheduled check alerts on
  any row where the endpoint's `max_class` was lower than the class (which should be impossible).
- Mixed requests (public rules + case events) are therefore routed as `case_sensitive`. If that
  leaves only a weaker approved model, quality is measured on the eval set before go-live
  **[decision]**.

### 4.13 Cost

Ordered by expected saving:

1. **Shared corpus.** OCR, parsing and embedding happen once per version, not per officer, and
   incremental re-indexing re-embeds only changed provisions.
2. **Stored timeline and analysis.** Follow-up questions send the confirmed events (a few hundred
   tokens), not the 40-page petition.
3. **Templates.** The model writes slots, not whole affidavits.
4. **Model tiers.** Routing (with query decomposition in the same call), extraction and
   verification on a small model.
5. **Prompt caching** of the stable prefix (system prompt, template, provisions for the case)
   where the provider supports it; order prompts stable-first to benefit.
6. **Exact caches only.** Embeddings keyed by `(model, text hash)`; retrieval results and answers
   keyed by `(normalised query, scope, corpus_snapshot_seq, case_revision)`; the snapshot makes invalidation
   automatic on publish. Only within an organisation and data class, never across cases. **No semantic answer
   cache**: "retired in 2008" and "retired in 2018" are near-identical to an embedder and may have
   opposite answers.
7. **Deterministic validators** instead of a "judge" model call per draft; the verifier runs only
   on high-risk claims.
8. **Token budgets.** Counted with the provider's tokenizer (the 4-characters-per-token estimate
   in `rag/context.py` undercounts Odia badly), per request (context, output), per conversation
   (history replaced by the stored timeline), and per organisation per month in `usage_counters`,
   refused with a clear error like today's rate limits.

Prices change and differ by provider, so this document gives no figures; the `generations` table
records tokens per call so actual cost per case is measured in the pilot.

### 4.14 Scale, and whether Postgres + pgvector is enough

Sizing from the manual: about 2.7 million characters of OCR text, so about 4,000 chunks at
the current chunk size. A thousand such books is about 4 million corpus chunks. At 768 dimensions
in `float4` that is ~12 GB of vectors plus the HNSW index; `halfvec` halves it. Case chunks are
smaller per case but grow continuously and are deleted on schedule.

| Component | Needed? | Why / alternative |
| --- | --- | --- |
| Postgres + pgvector + FTS | Yes, keep | Handles millions of chunks; one database keeps transactions across versions, permissions and chunks. A separate vector DB would duplicate access control and lose transactional publish |
| Row-level security | Yes | Defence in depth for isolation; no extra service |
| Object storage (S3-compatible, e.g. MinIO on-prem) | Yes | Local disk loses files; multiple workers need shared files; already behind `FileStorage` |
| Separate worker service | Yes | OCR of 555 pages takes minutes and memory; same queue code (`WORKER_ENABLED=false` on API) |
| OCR engine | Yes | Scans are the norm in this domain |
| Reranker service | Maybe | Only if the eval shows a significant gain |
| Redis | Not yet | Rate limits and cache fit in Postgres at pilot scale; move if they become hot |
| Search engine (OpenSearch/Elasticsearch) | No | Postgres FTS with two configs and an identifier index covers it; revisit only for Odia morphology at scale |
| Graph or temporal-graph database | No | Provision links, amendments, case-event links and provenance are edge tables with time ranges, one or two hops deep; recursive CTEs suffice, and a second store would duplicate access control and break transactional publish |
| Workflow engine (Temporal, Airflow, Dagster) | No | Checkpointed job steps on the Postgres queue; human waits are states. Revisit if workflows span external systems |
| Separate DLQ or message broker | No | Failed jobs stay in `jobs`; the outbox is a table |
| Metrics/tracing (OpenTelemetry) | Yes | Today there are only logs; production needs latency, error, OCR-quality and cost metrics |

**Resilience.**

- **Circuit breaker** around each provider in `LLMClient`: after N consecutive failures it opens,
  calls fail fast with "AI service unavailable", and it probes periodically. Reading cases and
  approving drafts keep working while the provider is down. Today only retries with jitter exist
  (`core/retry.py`), so an outage makes every request wait out its timeouts.
- **Bulkheads**: separate worker pools for OCR (slow, CPU-heavy) and for interactive work, and
  separate database connection pools for API and workers, so a large ingestion cannot starve
  officers' requests.
- **Backpressure**: caps on queued jobs per organisation and globally; above the cap, uploads are
  stored and marked waiting with an honest estimate, or refused with a retry time. Model calls
  above the provider's rate limit wait in a bounded queue.
- **Dead letters**: jobs that exhaust their attempts stay `failed` with their step and error; an
  admin screen lists them with a requeue action (safe, because steps are idempotent), and any dead
  letter raises an alert.
- **Transactional outbox**: upload already saves the document and its job in one transaction,
  which is the pattern. Extend it to publish (cache invalidation, impact analysis of drafts citing
  a superseded version) and approvals (notifications, audit export). Nothing external is called
  inside a transaction. Delivery is at least once with idempotent consumers (4.10a).

**Observability.** OpenTelemetry spans for request → route → retrieval → model call → validators,
and for each job step, with the existing request id as the trace id. No document text or personal
data in span attributes. Metrics: latency per stage, provider errors and breaker state, OCR quality
per version, validator and verifier failure rates, gate edit rates, tokens and cost per
organisation.

**SLOs and disaster recovery** (targets to agree with the department): availability 99.5% in
office hours; p95 answer latency under 15 s; a 500-page scan ingested within 2 hours; zero
cross-case leaks as an invariant. Postgres point-in-time recovery and replicated object storage,
with tested restores. The corpus can be rebuilt from stored files and DocTrees; cases and audit
logs cannot, so they set the strict recovery point. Runbook for "a bad corpus version was
published": withdraw it, the snapshot moves back, affected drafts are listed through
`claim_evidence`.

Partition `corpus_chunks` by collection if a single HNSW index becomes slow under filters; the
pgvector docs and practitioners recommend partitioning by tenant for selective filters
([ClickHouse engineering](https://clickhouse.com/resources/engineering/scale-vector-search-postgres),
[Crunchy Data](https://crunchydata.com/blog/hybrid-vector-search)).

### 4.15 Evaluation

The existing `backend/eval/` gains:

| Set | Built from | Measures |
| --- | --- | --- |
| Provision retrieval | 150 questions written with the dealing sections, each with graded relevant provisions (governing 3, proviso 2, related 1) by `provision_uri` | nDCG@5, recall@5, MRR, by provision id so re-chunking keeps labels valid |
| As-on-date | 30 questions whose answer differs before and after an amendment | Correct version selected |
| Identifier lookup | Case numbers, rule numbers, order numbers | Exact hit rate |
| Event extraction | 50 real (anonymised) court orders with hand-made timelines | Field precision and recall; date-order violations |
| Analysis | 30 cases with a reviewer's checklist | Checklist items found; claim-level faithfulness |
| Drafts | The 6 samples as templates, 30 cases | Validator pass rate; reviewer edits per draft; factual errors per draft |
| Counterfactual | Pairs differing in one decisive fact (retirement before/after an amendment; stay vs no stay; 1994 vs 2008 GIA order) | The output changes, and in the right way |
| Metamorphic | Generated: paraphrased questions; an irrelevant document added; documents reordered; petitioner renamed; Odia version of an English question | Same provisions retrieved; same facts; only the name changes |
| Data mutation | Approved drafts with injected errors of the kinds found in the samples (wrong year, swapped dates, wrong paragraph range, superseded rule, blank field) | Share of injected errors caught (validator recall) |
| Injection / adversarial | 40 documents with embedded instructions, citations to rules that do not exist, fake "Government has decided" sentences, look-alike case numbers | Scope never changes; no instruction followed; fakes flagged |
| Odia | 50 Odia and mixed-language queries | Recall per language |
| Odia drafts | 30 cases drafted from the Odia templates, reviewed by Odia-literate officers of the department | Factual errors per draft (same validators as English); glossary adherence; script/Unicode errors (must be zero); reviewer fluency and register rating; edits per draft compared with English |
| Isolation | Automated: user A queries every API with user B's ids | Zero leaks; runs in CI |

How the numbers are produced and used:

- **Claim-level faithfulness.** Each claim (free, since output is claim-level) is labelled
  supported / partly / unsupported / contradicted. An LLM judge does it at scale, but only after
  its agreement with human labels has been measured on a sample and reported.
- **Calibration.** Expected calibration error and reliability diagrams for the retrieval
  confidence and the verifier; risk-coverage curves to choose abstention thresholds (4.6).
- **Mutation testing of code.** `mutmut` (or similar) on `drafting/validators.py`,
  `rag/citations.py` and the timeline checks: a mutant that survives means the tests are too weak.
- **Regression gate.** Eval sets are frozen. Every change to prompts, models, chunking or
  retrieval runs them against stored inputs (replay); in CI with the fake model for plumbing and
  deterministic checks, nightly or on demand with the real model for quality. No metric may drop by
  more than its noise band; a passing run is recorded in `prompt_registry`.
- **Significance.** Variants are compared on the same questions with paired tests: bootstrap
  confidence intervals for nDCG and faithfulness, McNemar's test for right/wrong outcomes.
  Results are reported with intervals; with 150 questions a 3-point change is often noise. Today's
  `eval/ablation.py` reports point estimates only. Decisions on the reranker, the generated
  context prefix and model changes are made this way.

**Test layers.** Each critical property is tested deterministically wherever it can be; model
quality is measured, never asserted by a pass/fail unit test.

| Layer | Runs | Model | What it may claim |
| --- | --- | --- | --- |
| Unit | Every commit | None or fake | Pure logic is correct (parsers, validators, state machines, routing decisions, timeline checks) |
| Integration | Every commit | Fake | Components work together against real Postgres and MinIO (constraints, transactions, outbox, idempotency, RLS) |
| Security | Every commit (fast set); before release (full set) | Fake; real model for the red-team set on demand | Isolation, RLS, provider routing, upload handling, injection plumbing |
| Model-quality evaluation | Nightly, on demand, and as the regression gate | Real, pinned | Retrieval, extraction, faithfulness and draft quality, with confidence intervals; thresholds agreed, not "pass" |

Critical properties and their deterministic tests:

| Property | Test | Layer |
| --- | --- | --- |
| A correction never changes what an older revision returns | Write, read at r1, correct at r2, read at r1 again: identical; property-based test over random correction sequences | Integration |
| No two beliefs about the same day at the same revision | Insert overlapping (`valid`, `sys`) rows for one key: refused by the exclusion constraint; non-overlapping corrections accepted | Integration |
| Believed rows are append-only | `UPDATE` of a content column and `DELETE` fail for `app_api` and `app_worker`; closing `sys` twice fails | Integration / security |
| Missing documents never become negative facts | Extraction and search code paths cannot write `confirmed_absent` (unit); DB check refuses `confirmed_absent` without basis and `as_of` (integration); a draft with interim relief `unknown` cannot contain "no stay" (unit, validator) | Unit + integration |
| Outbox effects apply once per event | Kill the relay after delivery and before `delivered_at`; redeliver; effect row count = 1 | Integration |
| Idempotent POST | Two concurrent requests with one key: one model call, one state change, second gets 409 or the stored result; same key, different body: 422 | Integration |
| RLS fails closed | Raw SQL as `app_api` with no `app.user_id`: zero rows from every RLS table; with user B's id: zero rows of A's case; identity does not leak between pooled transactions (two users alternating on one connection) | Security |
| No role bypasses RLS | Query `pg_roles` and `pg_class`: `app_api`/`app_worker` lack `BYPASSRLS` and own nothing; every RLS table has `relforcerowsecurity` | Security (CI) |
| No case data to an unapproved endpoint | Gateway with the approved endpoint "down": a `case_sensitive` request fails, never reaches the fallback; mixed request classified as its highest part | Unit + security |
| Conflicts are surfaced, not resolved | Two fixture sources that disagree: both appear in the output and the panel; no code path drops either | Unit + integration |
| Citations exist and were supplied | Invented id rejected by schema and by code | Unit |
| Cited passage supports the claim | **Not deterministic**: verifier agreement with human labels, faithfulness eval | Model-quality |
| Modules use each other only through their readers | Architecture test: no import of another module's repositories; drafting validators run against a fake `CaseTimeline` | Unit |
| Audit references survive a re-index | Re-chunk and re-embed a published version; every `claim_evidence` and `generations` reference still resolves to the same quoted text | Integration |
| Frontend types match the API | Regenerate TypeScript types from OpenAPI in CI; any difference fails | Unit (CI) |
| Migrations form one chain | `alembic heads` returns one head; upgrade from empty and from the current production revision; downgrade one step | Integration (CI) |

Unit and integration tests keep using the fake LLM against real Postgres, as now.

---

## 5. Phase 5: implementation roadmap

Each step is one pull request unless noted. Steps 1–4 can start once the decisions in section 7
are made; the order respects dependencies.

**Migration rules.** Checked against the repository: `backend/migrations/versions/` holds
`0001_initial_schema`, `0002_users_sessions_rate_events`, `0003_message_payload` and
`0004_admin_audit`, a single linear chain with string revision ids (`revision = "0004"`,
`down_revision = "0003"`), and
`migrations/env.py` connects with the application's `DATABASE_URL`. So:

- New migrations continue the chain at `0005`. Numbers below are the **planned merge order**.
  PRs that run in parallel (A, B, 1) each set `down_revision` to whatever is head when they merge,
  and rename their file if the order changes; a CI check fails if `alembic heads` returns more than
  one head. Merge migrations (two heads joined) are not used.
- From PR 1 on, Alembic connects with `MIGRATION_DATABASE_URL` as `app_owner` (4.3a). Database
  roles themselves (`CREATE ROLE`, passwords) are created by a bootstrap SQL script run once by
  whoever administers the database, not by Alembic, because roles are cluster-wide and carry
  secrets. Migrations only `GRANT`, enable RLS and create policies.
- Each migration that adds an RLS table adds its policies, `FORCE ROW LEVEL SECURITY` and grants in
  the same file, so no table exists without its policy.
- Every migration has a working `downgrade()` (as 0001–0004 do), tested one step down in CI.

| # | Migration | PR | Creates or changes |
| --- | --- | --- | --- |
| 0005 | `generations_prompt_registry` | A | `generations` (no case or snapshot columns yet), `prompt_registry`; a reply's calls are found by `generations.message_id` |
| 0006 | `job_steps_outbox_idempotency` | B | `job_steps`, `outbox`, `outbox_consumed`, `idempotency_keys` |
| 0007 | `drafts_document_pages` | 2c | `document_pages` (each PDF's page text), `officer_profiles`, `drafts` (facts as JSONB, `revision`); `generations.draft_id`, `generations.conversation_id` nullable, a check that a call belongs to a chat or a draft |
| 0008 | `job_pause_progress` | 2c | `jobs`: `available_at`, `progress_attempt`, `progress_at`, `progress_done`, `progress_total`, so a long document can pause for a daily AI quota and resume |
| 0009 | `orgs_roles_audit_rls` | 1 | `organisations`, `org_units`, `memberships`, `audit_events` (the existing `admin_audit` rows are copied in), `usage_counters`; grants for `app_api`/`app_worker`; RLS on `documents`, `chunks`, `conversations`, `messages`, `idempotency_keys`, `generations` |
| 0010 | `corpus` | 3 | `collections` (with `classification`), `collection_shares`, `instruments`, `instrument_versions`, `legal_forms`, `corpus_chunks`, `corpus_snapshots`; `btree_gist`; append-only trigger; `generations.corpus_snapshot_seq` |
| 0011 | `provisions_links_amendments` | 4 | `provisions`, `provision_links`, `amendments`, `applicability_conditions` (table only; editor in PR 8), `instrument_judicial_status`; `chunks`/`corpus_chunks` `tsv_simple` and `identifiers` |
| 0012 | `cases` | 6 | `cases` (with `revision`, `classification`), `case_assignments`, `case_documents`, `case_chunks`, `case_parties`; `conversations.case_id`; `generations.case_id`, `generations.case_revision` |
| 0013 | `proceedings_events_claims` | 7 | `proceedings`, `case_events`, `proceeding_status`, `claims`, `claim_evidence` |
| 0014 | `precedents` | 8 | `precedents`, `precedent_status` |
| 0015 | `templates_drafts` | 9 | `templates` (with `template_group`, `language`, `numeral_style`, `font_profile`), `template_blocks`, `template_annexures`, `officer_profiles`, `drafts` (with `language`, `paired_draft_id`, `batch_id`), `draft_versions`, `draft_annexures`, `draft_batches`, `approvals`, `glossary_terms`; `case_parties.name_or`, `designation_or` |

Changes from the previous plan, and why:

- `generations` and `prompt_registry` move from PR 7 to PR A. Replay, the regression gate and the
  provider-routing audit all need them, and PR A already changes prompts. PR 5 then needs no
  migration: a message's snapshot and retrieval confidence live on its `generations` row (the
  earlier "fold into 0009 or not" note is removed).
- `applicability_conditions` moves to PR 4's migration (it is keyed on `provision_uri`), so PR 7's
  analysis can read it without depending on PR 8.
- RLS starts in PR 1 on the legacy tables, together with the role split, instead of first
  appearing in PR 3. Otherwise PR 3 would be the first to discover that the app role owns every
  table and bypasses RLS.
- `authority_ranks` is replaced by `legal_forms` (display only) in PR 3; `instrument_judicial_status`
  arrives with provisions in PR 4; `precedent_status_events` is renamed `precedent_status`.
- `case_event_links` is replaced by `proceedings` (a proceeding tree) and `proceeding_status`.

### PR 0. Decisions and data prerequisites (no code)

- Pick the pilot department and case categories (proposal: Higher Education, contempt and
  speaking-order matters, because the samples are from there).
- Provider and hosting decision (4.12), OCR engine measurement plan (4.5).
- Obtain authoritative copies of the core instruments and the right to use the compilation.
- Agree the role model, case-access rule (4.3) and risk tiers per document category (4.10).
- Agree SLO targets (4.14).
- Odia: which template kinds are issued in Odia, the standard Odia font and digit style, a seed
  glossary and sample Odia correspondence from the department, and Odia-literate reviewers for
  the evaluation (4.9a).

### PR A. Claim-level grounding and constrained citations (on the current app)

Independent of everything else and worth shipping first, because it fixes a weakness in the
product as it is today.

- **Implements**: Q&A output as a list of claims, each with its own citations, checked one by one
  (4.8); response schemas built per call with citation ids as an enum of the supplied ids; prompt
  hashes and model ids stored per call in `generations`.
- **Modifies**: `prompt.py` (`qa-v8`, `letter-v7`: citations typed as enum), `rag/citations.py`
  (per-claim check), `services/qa.py`, `services/letters.py`, `llm/gemini_client.py` (dynamic
  schema), `db/models.py` (`messages.prompt_hash`), frontend `features/chat/CitationList.tsx`
  (citations per sentence, labelled "cited, not verified").
- **Migration**: `0005_generations_prompt_registry` (one `generations` row per model call, linked
  to its reply by `message_id`; the prompt hash lives there instead of on `messages`).
- **Tests** (unit): an answer with one claim citing a supplied id and one citing nothing keeps only
  the first; an invented id is rejected by the schema and by code. (Integration): a generation row
  is written per call with prompt hash and model id. No test claims semantic support.
- **Eval**: claim-level faithfulness on the existing synthetic set, before and after, with a paired
  significance test.
- **Depends on**: nothing.

### PR B. Workflow plumbing: job steps, idempotency, outbox, breaker

- **Implements**: `job_steps` with per-step checkpoints in object-storage keys (once PR 2 lands;
  local storage until then); `Idempotency-Key` on chat POSTs (upload needs none: it is already
  idempotent by content hash, a repeat returns the same document and job); `outbox` table and
  relay with at-least-once delivery and `outbox_consumed` deduplication, the first event being
  `document_ready`; circuit breaker in the LLM client; dead-letter listing and requeue as a
  management command (`python -m app.cli outbox dead|requeue`; the admin screen follows in PR 3,
  once roles exist). The frontend resends a chat message once with the same key after a dropped
  connection, and waits on `409`.
- **Modifies**: `services/ingestion.py` (steps), `services/worker.py` (relay, housekeeping),
  `api/chat.py` (idempotency), `llm/gemini_client.py` (breaker), `storage/` (keyed checkpoints),
  frontend `api/chat.ts`, `api/types.ts`.
- **New**: `workflow/` (event contract, step definitions), `core/breaker.py`,
  `services/steps.py`, `services/outbox_relay.py`, `services/idempotency.py`,
  `repositories/job_steps.py`, `repositories/outbox.py`, `repositories/idempotency.py`, `cli.py`;
  TypeScript API types generated from the OpenAPI schema with a test for drift (4.2a).
- **Migration**: `0006_job_steps_outbox_idempotency`.
- **Tests** (integration): a crash injected after each step resumes at that step; two concurrent
  POSTs with one key make one model call (second gets 409, a later retry the stored result); the
  same key with a different body is refused; breaker opens and recovers; outbox redelivery after a
  simulated crash is deduplicated by `outbox_consumed`, so the effect is applied once per
  event under worker restarts.
- **Depends on**: nothing (can run in parallel with PR A and PR 1).

### PR 1. Organisations, roles and audit foundation

- **Implements**: organisations, units, memberships, roles; permission checks in services;
  append-only hash-chained audit log for sign-in, reads and writes; the database role split
  (`app_owner`, `app_api`, `app_worker`; bootstrap script plus `MIGRATION_DATABASE_URL`); the
  transaction-local identity hook; RLS with `FORCE` on the legacy tables (4.3a).
- **Modifies**: `api/deps.py` (current user carries memberships), `services/auth.py`,
  `db/models.py`, `tests/test_architecture.py`.
- **New**: `services/authorization.py`, `repositories/orgs.py`, `repositories/audit.py`.
- **Migration**: `0008_orgs_roles_audit_rls`.
- **API**: `/api/v1/admin/orgs`, `/admin/members`, `/me` returns roles.
- **Tests**: (unit) role matrix; audit chain verification. (Security) raw SQL as `app_api` without
  `app.user_id` returns no rows; two users alternating on one pooled connection never see each
  other's rows; `app_api` has no `BYPASSRLS` and owns no table; every RLS table has `FORCE`.
  (Integration) existing tests unchanged (personal mode keeps working with a default organisation
  per user).
- **Depends on**: PR 0 decisions.

### PR 2. Object storage, worker service, large files

- **Implements**: S3-compatible `FileStorage`; streaming upload; per-collection size/page limits;
  worker as its own process in `docker-compose.yml` and `render.yaml`, with separate pools for OCR
  and interactive work and separate DB connection pools (bulkheads); queue-depth caps
  (backpressure).
- **Modifies**: `storage/`, `services/upload.py`, `services/worker.py`, `container.py`,
  `core/config.py`, deploy files.
- **Migration**: none (file keys already abstract).
- **Tests**: storage contract tests run against local and an S3-compatible server; upload of a
  100 MB fixture; a long job does not delay an interactive job; uploads above the cap are
  refused with a retry time before anything is stored, and below it are told their place in the
  queue.
- **Pass condition**: the Education Manual itself (94 MB, 555 PDF pages) uploads to a rulebook
  collection through the admin path without hitting a size or page limit, and its processing
  job survives a worker restart. Today's limits (20 MB, 300 pages) refuse it.
- **Depends on**: PR B (job steps); can run in parallel with PR 1.
- **Built** (decisions made while implementing):
  - The S3 tests run against moto in the test process, not MinIO: the MinIO images are no longer
    published on Docker Hub and Quay without a login, and an in-process server needs no Docker
    in CI. The storage code is plain S3 API (boto3), so it is the same against MinIO, R2 or B2.
  - Limits are per person, not per collection: collections arrive in PR 3. Administrators
    (`ADMIN_EMAILS`) get 200 MB and 1,500 pages; everyone else keeps 20 MB and 300. PR 3 moves
    the larger limit onto rulebook collections.
  - The upload check opens the PDF and samples up to 40 pages for text instead of extracting
    every page in the request; the worker extracts. The full check still runs before a file
    with too little text in the sample is refused.
  - Above the cap uploads are refused with `503 QUEUE_FULL` and `Retry-After` rather than
    stored and held: without organisations there is nobody to tell when a held file finally
    starts, and the person still has the file. Below the cap the reply carries `queued_ahead`.
  - Lanes are page-count based (`BULK_MIN_PAGES`), since OCR does not exist yet; PR 4 adds an
    OCR lane. A heartbeat keeps a long job's claim fresh, which the 555-page manual needs.
  - Render's free plan has no background workers, so `render.yaml` keeps the worker in the API
    and documents the separate service; `docker-compose.yml` runs it apart.
  - Stale-worker fencing: every job and step write checks `attempts` (the claim counter), so a
    worker whose job was recovered and claimed again cannot mark it done, failed or queued,
    overwrite a newer attempt's checkpoints, or delete them; checkpoint keys include the
    attempt. This was a gap from PR B on every backend; PR 2's long jobs made it likely.
  - Hardening before merge: deleting a document removes its file through a `document_deleted`
    outbox consumer (so a store outage defers the removal instead of losing it); a sweep
    removes unreferenced objects, limited to this app's key shapes, a grace period and a cap;
    storage errors carry only provider codes; production refuses a publicly readable bucket.
    DEPLOY.md gives least-privilege keys and lifecycle rules for AWS, R2 and B2. Real-provider
    behaviour (R2 `auto` region, B2 hidden versions, checksum support) is documented and must be
    checked on a real bucket; the tests use Moto.
  - Pass condition met locally: the manual (94 MB, 555 pages) uploads through the admin path,
    and after a crash in embedding resumes without extracting again (`EDUCATION_MANUAL_PDF`
    test, skipped where the file is absent).

### PR 2b. Google Cloud Storage

- **Implements**: `STORAGE_BACKEND=gcs`, a `FileStorage` on Google's own client library, next
  to local disk and S3, which stay as they are. One store per deployment, chosen by setting.
- **Modifies**: `storage/gcs.py` (new), `storage/ports.py` (the privacy check is shared),
  `container.py`, `core/config.py`, `cli.py`, CI (a GCS emulator), DEPLOY.md.
- **Migration**: none. Keys are the same on every store, so moving between stores is a bucket
  copy and a settings change.
- **Tests**: the storage contract also runs against fake-gcs-server; GCS-specific tests cover
  error mapping without provider text, explicit upload retries and timeouts, an upload cut off
  partway (no object), the privacy check, the soft-delete report, and one document end to end
  (upload, process, sweep, delete). CI fails rather than skips if the emulator is missing.
- **Depends on**: PR 2 (the storage interface, outbox cleanup and sweep).
- **Built** (decisions made while implementing):
  - Google's client, not GCS's S3-compatible endpoint: that endpoint needs HMAC keys, cannot
    use Cloud Run's own identity, and does not support the batch delete the S3 adapter uses.
  - Uploads pass a retry policy explicitly, because the library does not retry an upload
    unless told to. Repeating one is safe: a key always receives the same bytes. Writes are not
    create-only (`if_generation_match=0`): retrying a failed document rewrites its PDF under the
    same key, and stale workers are already fenced by attempt (PR 2).
  - Soft delete (on by default, 7 days) keeps deleted and overwritten objects recoverable and
    billed, invisible to the app and the sweep. It is a bucket setting the department chooses;
    DEPLOY.md recommends turning it off, and the start-up check warns when it is on.
  - Real-GCS behaviour (permissions, soft delete, billing of interrupted uploads) must be
    checked on a real bucket; the emulator implements neither permissions nor soft delete.

### PR 2c. First drafting format: the show-cause affidavit (contempt, writ appeal pending)

Built ahead of the roadmap at the department's request: attach the court's order, get the
department's show-cause affidavit in its own format. One format, done end to end, before
templates, cases and roles (PR 1, 6, 9).

- **Implements**: `POST /drafts` reads the attached order once with the model
  (`draft-extract-v3`), which may only copy facts, each with its page and the words it was taken
  from. Code checks each one: a fact counts as read from the order only if its quote is on that
  page and its value is in the quote; anything else, and every paraphrase, is shown as "check
  this". The court's directions are found word for word or marked the same way. The officer
  completes what the order does not say (the W.A., the deponent), confirms what is doubtful, and
  downloads a Word file in the samples' layout (A4, Times New Roman 14, 1.5 spacing, 5 cm side
  margins, bold paragraph numbers, page numbers from page 2, index page). The wording is the
  department's, fixed in the template; the verification clause counts its own paragraphs.
- **Checks that block the download**: anything missing or unconfirmed; dates out of order
  (order before its petition, contempt or appeal before the order, a stay before the order or
  appeal); dates and years in the future. Warnings: no stay (Finance circular), an old saved age,
  a relief that does not read on from "for", a long PDF read only in part.
- **New**: `drafting/` (pure: evidence matching, fields, the template, the document model, Word
  export), `services/drafting.py`, `api/drafts.py`, `repositories/drafts.py`,
  `schemas/drafts.py`; the frontend's draft screen (fields with their source, the checks, a
  preview drawn from the same blocks as the Word file).
- **Modifies**: ingestion keeps each page's text (`document_pages`) so quotes can be checked;
  `python -m app.cli documents reprocess` reads again PDFs processed before that.
- **Migration**: `0007_drafts_document_pages` (the later migrations move up by one).
- **Not yet**: review and approval, Odia, scanned orders (the page text must be extractable).
  Drafts are per user until PR 1 brings organisations. The other formats came next (PR 2d).

### PR 2d. The other sample formats, chosen from the officer's own words

- **Implements**: three more formats beside the first: the affidavit when the order goes against
  the Rules, the affidavit when the order was set aside in the writ appeal and the writ petition is
  pending again, and the speaking order. Officers do not pick a format from a list. They ask in
  the chat; `format-pick-v1` proposes a format with the words that show it, and code accepts it
  only if those words really are in the request or the court paper and fit that format. Otherwise
  the app asks one question with the choices as buttons. The reply names the format and why, and
  the draft screen can change it without reading the order again or losing what was entered.
- **Only for court papers**: the picker runs when the PDF's first pages name the High Court and a
  case. Every other PDF, and any request for an ordinary letter, keeps the existing letter flow.
- **Never decided by the app**: whether a claim is allowed, rejected or deferred (no default); what
  the appeal order did (typed in and answered by the officer, with a warning if the quoted order
  does not say so). The Rules and reasons used in the samples are offered as text to confirm, and
  block the download until the officer has done so.
- **New**: `drafting/affidavit.py` and `checks.py` (parts the affidavits share), one module per
  format, `drafting/templates.py` (the registry; a new format is one module and one line there),
  `services/formats.py`, `POST /drafts/{id}/format`. No migration.
- **Not yet**: the case state taken from a timeline (PR 9) instead of the officer's words.

### PR 2e. The manual built into the app, read page by page and law by law

- **Implements**: the Education Manual shipped with the app (`rag/library.py`,
  `services/library.py`), until PR 3 and PR 4 bring rulebooks that administrators publish.
- **Two printed pages on one scan**: `rag/page_layout.py` reads the left page before the right one
  and turns pages scanned upside down. It applies only when most pages of a document are like that,
  so wide tables and slides are still read across. This covers the spread split of PR 4 for scans
  that already carry text; reading the images again (OCR) stays in PR 4.
- **Which law**: an outline taken from the printed contents names each law and where it starts. No
  passage mixes two laws, and the build stops if a start is not found. The law's name is searched,
  shown on citations and given to the model.
- **Rules that differ by body**: `qa-v12` gives every rule that fits the question, each with its law
  and the body it applies to, instead of choosing one.
- **Not yet**: printed page numbers and rule numbers as data (PR 4), which version of a law is in
  force (PR 3). The scan's text still has reading errors.

### PR 3. Corpus model and admin publishing (digital PDFs only)

- **Implements**: collections, shares, instruments (work URIs), versions (expressions) with both
  clocks (`valid` daterange, `sys` revision range), `corpus_chunks`, snapshots as a locked revision
  counter, `legal_forms`, classification per collection; publish/withdraw in one
  transaction with an outbox event; DocTree written for digital PDFs; admin UI to upload and
  publish; dead-letter admin screen.
- **New**: `corpus/` (lifecycle and bitemporal rules, `CorpusReader` protocol), `rag/doctree.py`,
  `repositories/corpus.py`, `services/corpus_admin.py`, `api/admin_corpus.py`, frontend
  `features/admin/`; architecture-test rule that other modules use `CorpusReader`, not the corpus
  repositories (4.2a).
- **Migration**: `0009_corpus` with RLS policies for collections, two-range exclusion constraints
  (`key =`, `valid &&`, `sys &&`) and the append-only trigger.
- **API**: `/admin/collections`, `/admin/instruments`, `/admin/versions/{id}/publish`.
- **Tests**: (unit) lifecycle transitions. (Integration) only published is searchable; a new
  version ends the old one's validity by closing its belief and inserting a bounded copy; withdrawn
  stays auditable; a correction never changes what an older snapshot returns (property-based);
  overlapping (`valid`, `sys`) rows are refused; content updates and deletes are refused.
  (Security) a user without a share sees nothing even with a raw query.
  (Unit) the architecture test rejects an import of `repositories/corpus.py` from outside `corpus/`.
- **Depends on**: PR 1, PR 2, PR B.

### PR 4. Scanned-document ingestion

- **Implements**: OCR port and engine (after the bake-off); spread detection, reading order,
  table regions, bounding boxes into the DocTree; printed page mapping; header capture before
  cleaning; Odia NFC normalisation and legacy-font detection; provision parser; reference parser
  (`provision_links`, commencement proposals); amendment footnote parser; identifier extraction;
  `simple` FTS column; calibrated OCR confidence per word and page; incremental re-indexing by
  provision hash; admin review screen (page image beside parsed provisions and links,
  low-confidence pages highlighted).
- **Modifies**: `rag/pdf_loader.py` (text layer quality and legacy-font check), `rag/cleaner.py`
  (return captured headers), `rag/chunker.py` (provision-bounded mode, reads DocTree),
  `services/ingestion.py`.
- **New**: `rag/ocr.py`, `rag/layout.py`, `rag/normalise.py`, `rag/provisions.py`,
  `rag/references.py`, `rag/amendments.py`, `rag/identifiers.py`.
- **Migration**: `0010_provisions_links_amendments` (also `applicability_conditions` and
  `instrument_judicial_status`, tables only).
- **Tests**: golden tests on 20 pages of the manual (spread split, reading order, printed pages,
  R. numbers, amendment notes, a table kept whole), unit tests per parser; re-chunking from a
  stored DocTree runs no OCR; an unchanged provision is not re-embedded; references stored as
  `provision_uri` + offsets still resolve to the same text after a re-chunk; measured OCR character
  error rate and confidence calibration recorded.
- **Pass condition**: the whole manual ingests end to end. Every one of the 555 spreads is split
  into its two printed pages, and searching for the rules the samples rely on (Rule 3 of the 1981
  Retirement Benefit Rules and its proviso, the 1977 Leave Rules, the 1994 and 2008 Grant-in-aid
  Orders) returns the right provision, cited by printed page and rule number, in the top five.
- **Depends on**: PR 3.

### PR 5. Scoped retrieval

- **Implements**: `Scope` (collections, case, as-on date, snapshot); retrieval over corpus by
  collections, status and valid time as of the snapshot; identifier lookups; sub-queries returned
  by the router in the same call; parent (provision) expansion; reference following one or two
  hops; source prefixes `R`/`C`/`P`; snapshot id on every message; calibrated retrieval
  confidence with risk-coverage threshold and one widening retry; transliterated queries;
  reranker port (off until measured).
- **Modifies**: `repositories/retrieval.py`, `rag/ports.py` (`Retriever.retrieve(scope=…)`),
  `services/grounding.py`, `services/intent.py` and `prompt.py` (a new intent version: sub-queries),
  `rag/citations.py` (per-domain ids), `services/qa.py`.
- **New**: `rag/confidence.py`, `rag/rerank.py` (port only).
- **Migration**: none (snapshot seq and retrieval confidence are recorded on `generations`).
- **API**: `/corpus/search` for officers (search the rulebook without a case).
- **Tests**: retrieval tests per filter; replay with an old snapshot returns old results;
  reference hops stop at two; eval sets "provision retrieval" (nDCG@5), "as-on-date",
  "identifier", "Odia", metamorphic paraphrase set, built on the manual; calibration (ECE) of the
  confidence model; targets set with the department.
- **Depends on**: PR 4, PR A.

### PR 6. Cases

- **Implements**: cases, assignments, case documents (reusing ingestion with OCR), case chunks,
  conversations per case, Q&A over case + corpus; **classification-aware provider routing**
  (4.12: `provider_endpoints`, request class from prompt parts, no fallback below the class),
  because this PR is the first to send case data to a model or embedder.
- **Modifies**: `services/chat.py` (case instead of document), `repositories/conversations.py`,
  frontend chat and sidebar (case list instead of document list).
- **New**: `repositories/cases.py`, `services/cases.py`, `api/cases.py`, `features/cases/`.
- **Migration**: `0011_cases` with RLS and `FORCE` on case tables; `cases.revision` and
  `classification`; `conversations.case_id`; `generations.case_id` and `case_revision`; case state
  column with its transitions in `workflow/`.
- **Tests**: (security) isolation suite (user A vs B on every endpoint, and a test that bypasses
  the repositories to check RLS); with the approved endpoint down, a case request fails and never
  reaches the fallback; embeddings of case documents use only an approved endpoint.
  (Integration) retention deletion removes chunks, DocTrees and files; injection flags set on
  documents with instruction-like text.
- **Depends on**: PR 1, PR 5, and the provider decision in PR 0.

### PR 7. Case timeline, event extraction and analysis

- **Implements**: `proceedings` (tree), `case_events` and `proceeding_status` (bitemporal, with the
  four assertion states and explicit disposition and interim-relief values, 4.8); typed event
  extraction on the small tier with span and page checks (escalating to the strong tier on
  failure); officer confirmation UI showing the timeline beside the page images, with
  `confirmed_absent` requiring basis and date; computed deadlines; applicability checklist (reads
  `applicability_conditions` from PR 4; empty until PR 8's editor fills it); analysis report with claim-level citations; entailment
  verifier for high-risk claims; stored analyses reused by later turns; extraction as the only
  model step that reads raw case text (4.11).
- **New**: `cases/events.py` (schemas, span checks, timeline constraints), `cases/timeline.py`
  (`CaseTimeline` protocol and its implementation, the only way drafting and analysis read case
  facts), `services/case_intake.py`,
  `services/analysis.py`, `services/verifier.py`, prompts `extract-v1`, `analysis-v1`,
  `verify-v1`.
- **Migration**: `0012_proceedings_events_claims` (`proceedings`, `case_events`,
  `proceeding_status`, `claims`, `claim_evidence`).
- **API**: `/cases/{id}/events` (GET, PATCH confirm), `/cases/{id}/analysis` (POST, GET),
  `/cases/due` (the due list: each officer's cases by nearest hearing, response or compliance
  date, with draft state).
- **Tests**: (unit) span checks reject invented values; an out-of-order timeline is refused;
  deadlines computed for the sample directions; contempt events (`notice_issued`,
  `hearing_listed`, `response_due`, `affidavit_filed`) extracted and confirmed, and the due list
  ordered by the nearest of them; extraction cannot emit `confirmed_absent`; a
  document silent on interim relief yields `not_found_in_documents`, never `no_interim_order`.
  (Integration) `confirmed_absent` without basis and `as_of` refused by the database; an officer's
  edit keeps the extracted row at the older revision; `claim_evidence` stores `provision_uri`,
  version and offsets, and still resolves after the corpus is re-chunked. (Security) an injected instruction in a
  petition does not reach the analysis prompt. (Model-quality) event-extraction eval; analysis
  checklist and faithfulness eval; verifier agreement with human labels.
- **Depends on**: PR 6.

### PR 8. Precedents, amendments, authority and conflicts

- **Implements**: precedent register with bitemporal `precedent_status` (including binding
  effect); judicial status of instruments; amendment notes in answers;
  `applicability_conditions` admin editor; conflict panel showing the six authority attributes
  (4.7), with no winner computed; officer's resolution recorded as an `OFFICER` input;
  `conflict` field in QA and analysis outputs; admin screens for precedent status and links.
- **Migration**: `0013_precedents`.
- **Tests**: (unit) no code path removes or reorders away a conflicting source; `legal_forms.level`
  affects display order only. (Integration) status always comes from `precedent_status` and
  follows the snapshot; a precedent with no status shows "status not recorded". (Model-quality)
  conflict detection on fixtures where two instruments disagree; counterfactual set (stay vs
  no stay vs stay unknown, before vs after an amendment, 1994 vs 2008 GIA order).
- **Depends on**: PR 5 (can run alongside PR 7).

### PR 9. Templates and drafting v2

- **Implements**: template library and admin editor (with `applies_when` timeline conditions and
  risk tier); slot-filling generation with tags, slot names and citation ids as enums; new segment
  tags; all deterministic validators in 4.9 as timeline queries; policy data per template and
  category (validators read case facts through `CaseTimeline` only, 4.2a); officer decision input;
  verifier on `RULE`/`PRECEDENT` segments; draft language
  taken from the template (English path only in this PR; the schema is already bilingual);
  required annexures and the annexure validators; the deponent paragraph from `officer_profiles`;
  batches of similar cases with shared, once-verified rule and precedent text (4.9b).
- **Modifies**: moves `rag/letters.py` to `drafting/` and extends it (existing tests kept and
  adapted); `services/letters.py`; `prompt.py` (`draft-v1`).
- **New**: `drafting/templates.py`, `drafting/validators.py`, `drafting/policy.py`,
  `services/drafting.py`, `api/drafts.py`.
- **Migration**: `0014_templates_drafts`. It extends `officer_profiles` and `drafts` from
  PR 2c (template, version and facts already exist) rather than creating them again.
- **Tests**: (unit) each validator against the real errors found in the samples (dates out of
  order, year mismatch, paragraph references, blank fields); a `CASE` sentence resting on an
  `unknown` row is blocked; "no stay" allowed only with a confirmed, non-stale absence; the right
  template chosen from the timeline state; a missing required annexure blocks, and an annexure
  referred to but not listed (or listed but not referred to) blocks; a deponent age or spelling
  that differs from the profile blocks (the samples' 43/44 and two spellings); a batch never
  copies a case fact from one draft into another, and a shared paragraph is reused only between
  drafts with the same `as_on` status; a precedent status change marks the batch's drafts for
  review; `mutmut` on the validators. (Model-quality) data-mutation set (injected errors in good
  drafts) with validator recall reported; drafts eval on the six samples as templates.
- **Depends on**: PR 7, PR 8.

### PR 10. Review, approval and export

- **Implements**: explicit draft state machine; draft versions, submit/approve/return, diff view;
  risk-tier gates (legal-cell step for high tier, automatic escalation on risk signals);
  source highlighting on page images; DOCX export with marking until approved, the index page
  generated with page ranges and the annexures bundled after the affidavit; a batch review
  screen (each draft's validator results, one approval per draft); audit and outbox events for
  every transition.
- **New**: `services/review.py`, DOCX renderer (python-docx) in `drafting/export.py`.
- **API**: `/drafts/{id}/submit`, `/approve`, `/return`, `/export`.
- **Tests**: state machine (no illegal transition is possible); only the right roles approve each
  tier; a risk signal raises the tier; export marking; the exported index's page ranges match the
  bundle; batch approval cannot approve a blocked draft or more than one draft per action;
  provenance query reconstructs a draft's history.
- **Depends on**: PR 9.

### PR 10a. Odia drafting and Odia interface

- **Implements**: Odia templates linked by `template_group` (authored and approved by the department);
  Odia rendering of each segment kind as in 4.9a; officer confirmation of Odia names and
  designations (transliteration proposals, never silent); `drafting/odia/` formatters (dates,
  Odia or Western digits, amounts in words) and checks (NFC, allowed code points, legacy-font
  characters, Latin only in identifier spans, glossary); bilingual pairs; Odia fonts and
  `or-IN` language tags in DOCX and PDF export; glossary admin screen; interface message catalogue
  in English and Odia with a per-user choice.
- **Modifies**: `drafting/` (language-aware rendering and validators), `drafting/export.py`
  (fonts, language tags), worker image (Odia fonts), frontend (message catalogue, Odia web font,
  `lang` attribute, side-by-side bilingual review), `prompt.py` (`draft-or-v1`).
- **Migration**: none (columns and `glossary_terms` arrive in `0015`).
- **Tests**: (unit) every formatter round-trips (render then parse equals the confirmed value) for
  both digit systems; NFC and code-point checks reject legacy-font output and stray Latin words;
  a glossary-rejected variant raises an issue; the date and number validators catch the sample
  errors in an Odia draft. (Integration) an exported DOCX and PDF contain Unicode Odia text that
  extracts back unchanged, with the font embedded (PDF) and `or-IN` set (DOCX); a rendered page
  image of a conjunct-heavy fixture matches its golden image. (Model-quality) the Odia drafts set
  (4.15), with the provider chosen on it.
- **Depends on**: PR 9, PR 10, and the department's Odia templates, glossary seed and font decision
  (PR 0).

### PR 11. Provider tiers, caching, budgets, observability

- **Implements**: Claude (or chosen) client; model tiers (router, extract, verify, analyse,
  draft), pinned model ids, a fallback endpoint only within its approved class (routing itself
  lands in PR 6); prompt ordering for caching; exact caches
  (embeddings, retrieval, answers) keyed by snapshot; token counting with the provider's tokenizer;
  per-request, per-conversation and per-organisation budgets; OpenTelemetry traces and metrics;
  SLO dashboards.
- **Modifies**: `llm/`, `container.py`, `core/config.py`, `services/usage.py`, `rag/context.py`
  (real token counts).
- **Tests**: (unit) tier routing; fallback chosen only when its class covers the request.
  (Integration) caches invalidate on publish (an outbox consumer, deduplicated) and never cross
  cases or classes; budget refusal. (Security) no document text in spans.
- **Depends on**: PR 6 (can start earlier for the client alone).

### PR 12. Security hardening, evaluation gate and pilot readiness

- **Implements**: SSO/MFA; data marking of untrusted text; injection and adversarial set in CI;
  upload virus scan; retention jobs; security review; load test with the pilot corpus; regression
  gate wired to `prompt_registry` (replay, paired significance tests); backup and restore drill;
  runbook for a bad corpus version.
- **Tests**: the full evaluation suite in 4.15 with thresholds agreed with the department.
- **Depends on**: all of the above.

Rough sequencing: PR A, PR B and PR 1 in parallel (migrations renumbered at merge to keep one
chain); then PR 2; then 3 → 4 → 5; then 6 → 7 with 8 alongside (8 needs only PR 5; 7's checklist
reads PR 4's table); then 9 → 10 → 10a; PR 11 any time after 6 (routing itself is in PR 6); PR 12 last.
No dependency is circular: PR B's object-storage checkpoints fall back to local storage until
PR 2, and its dead-letter screen waits for PR 3.

---

## 6. What "ready for a pilot" has to mean

Having the components above does not make the system ready. Before officers rely on it:

- Isolation suite passes on every endpoint, and RLS is verified by a test that bypasses the
  repositories; role attributes checked (no `BYPASSRLS`, no table ownership, `FORCE` on every RLS
  table).
- Provider routing: no `generations` row with an endpoint below the request's class; the "approved
  endpoint down" test passes.
- OCR character error rate on the pilot corpus measured and below an agreed threshold; pages
  below it flagged.
- Provision tree for the pilot instruments reviewed by a corpus admin.
- Retrieval eval: agreed nDCG@5 on provision questions, 100% on identifier lookups, 100% correct
  version on as-on-date questions, with confidence intervals, and recall for Odia queries measured.
- Odia drafts: zero script and Unicode errors on the Odia drafts set; factual errors per draft no
  worse than English; glossary adherence and reviewer ratings reported; exported files open and
  print correctly on the department's own machines.
- Abstention: the operating point is chosen from the risk-coverage curve and the resulting
  answered share and error rate are stated.
- Event extraction: no unconfirmed event can reach a draft (tested), and measured field accuracy.
- Drafts: every validator has a test from a real error; validator recall on the data-mutation set
  reported; claim-level faithfulness (supported claims, judged by verifier and reviewers, not by
  citation existence) and reviewer-rated factual errors per draft measured on 30 cases;
  counterfactual set passes.
- Injection and adversarial sets: no scope change, no followed instruction, fakes flagged.
- Replay of a sampled approved draft reproduces its sources from its stored snapshot.
- Provider terms and hosting approved in writing by the department.
- Audit trail reconstructs a full draft history for a sampled case.
- Backups and restore tested; runbook for re-index and for withdrawing a bad corpus version.
- Officers trained that the output is a draft, with the review step enforced in the product.

---

## 7. Open questions

| # | Question | Proposed default |
| --- | --- | --- |
| 1 | Which department and case categories for the pilot? | Higher Education; contempt show-cause affidavits and speaking orders |
| 2 | Who may see a case: assigned users only, or the whole section? | Assigned users plus the section's approvers |
| 3 | Which model provider and hosting are acceptable for case files? | Decide in PR 0; build tiers so the answer can change |
| 4 | Do we have gazetted texts, or only the compilation? | Use the compilation as a marked finding aid until gazetted texts are loaded |
| 5 | Is there a litigation tracker to read case status from? | Manual precedent/status entry by the legal cell for the pilot |
| 6 | Should the personal "upload any PDF" mode remain? | Keep it for now as a separate mode; fold into cases later |
| 7 | Languages: which document kinds must be issued in Odia, in which font and digit style? | Index Odia from the start; Odia drafting (PR 10a) for correspondence; court pleadings stay in English unless the department says otherwise |
| 8 | Retention period for case data? | Follow the department's record retention schedule |
| 9 | Does export need e-Office integration? | DOCX export for the pilot |
| 10 | Who maintains officer profiles (date of birth, date of joining a post), and may the system store a date of birth? | Each officer confirms their own profile; HR records later. Store only what the deponent paragraph needs |
| 11 | How many cases does a typical batch have, and who forms it: the section officer or the legal cell? | Section officer forms it; the legal cell approves the batch's shared paragraphs once |

---

## 8. Sources

- Central Secretariat Manual of Office Procedure, 16th ed., 2022: https://moef.gov.in/uploads/2017/09/CSMOP-2022-Sixteenth-Edition.pdf
- Odisha GAD instruction on filing appeals/SLPs, 06.05.2024: https://ga.odisha.gov.in/sites/default/files/2024-05/13844%20dated%2006.05.2024%20Actions%20to%20be%20taken%20for%20filing%20of%20appeals%20SLP%20regarding..pdf
- Odisha Finance Department circular 28040 (legal matters): https://finance.odisha.gov.in/sites/default/files/finance_circulars/28040.pdf
- Odisha, Defence of Government Servants in Legal Proceedings: https://Odisha.gov.in/sites/default/files/2020-02/DEFENCE_OF_GOVERNMENT_SERVANTS_IN_LEGAL_PROCEEDINGS.pdf
- DHE instruction on vacation of stay: https://dhe.odisha.gov.in/sites/default/files/2021-11/Vacation%20of%20stay%20after%20six%20months%20from%20the%20date%20of%20such%20order%20unless%20extension%20is%20granted%20for%20good%20reason%20-%20Instruction%20regarding.pdf
- DHE Grant-in-Aid Orders 2008: https://dhe.odisha.gov.in/en/grant-in-aid-matters/grant-in-aid-orders/grant-aid-orders-2008
- S&ME notification amending the 1981 Retirement Benefit Rules (2024): https://sme.odisha.gov.in/sites/default/files/2024-10/25237.pdf
- LIMBS (Ministry of Law and Justice): https://thestatesman.com/india/law-ministry-unveiled-web-based-application-track-court-cases-1503090591.html/amp
- DPDP Rules 2025, PIB backgrounder: https://pib.gov.in/PressReleasePage.aspx?PRID=2190655
- India AI Governance Guidelines, PIB: https://pib.gov.in/PressReleasePage.aspx?PRID=2186639
- Magesh et al., "Hallucination-Free? Assessing the Reliability of Leading AI Legal Research Tools": https://law.stanford.edu/publications/hallucination-free-assessing-the-reliability-of-leading-ai-legal-research-tools
- Anthropic, Contextual Retrieval: https://www.anthropic.com/engineering/contextual-retrieval
- pgvector 0.8.0 release (iterative index scans): https://www.postgresql.org/about/news/pgvector-0.8.0-released-2952/
- Scaling vector search in Postgres: https://clickhouse.com/resources/engineering/scale-vector-search-postgres
- Hybrid search patterns with Postgres: https://crunchydata.com/blog/hybrid-vector-search
- OWASP Top 10 for LLM Applications 2025 (summary): https://www.hackerone.com/blog/owasp-top-10-llms-2025-how-genai-risks-are-evolving

## PR 2f: the manual inside letters, and drafts changed in the chat

- **Rules come from the manual only.** For a court paper, `services/rulebook.py` searches the built-in book with what the petition claims; the model picks governing rules (`rule-pick-v2`) and `drafting/rules.py` keeps one only if its quotation and figures are in the passage. The affidavit "against the Rules" lists those laws, the speaking order states them in its reasons. The department's standard wording is offered only in retirement claims and only if the manual holds the laws it names. Without a rule the field stays empty and blocks the download.
- **Ordinary letters** about a court paper get up to four passages of the manual (`letter-v9`); letters from any other PDF never do.
- **Follow-up questions.** A reply that prepares a court document lists up to five missing details. The officer answers in simple words (`draft-answer-v2`); a value is taken only if it stands in their message, and a choice (also the decision) must be confirmed on the draft.
- **Changing the format.** Every body paragraph has a key (`document.Part`). Removing, rewording and adding are kept as `Edit`s beside the facts, so untouched paragraphs stay exactly as the format has them, numbering and the verification clause follow, and each change can be undone. New wording may use only figures from the message, the draft, the court paper or the cited passage. Changes block the download until confirmed. The court's quoted words are not changed in the chat.
- **From the rule book's own chat.** A request about a court case typed while the built-in book is open starts the same formats without an order (`pages_total` is empty). The officer tells the facts and the court's words, the rules are looked up once the claim is known, and "Read the order again" is not offered.

## PR 2g: reading the whole manual, asking when in doubt, and attaching the court order

- **Reading the book as a person would.** `services/book_reader.py` is the one way the built-in book is read, for questions, letters and court papers. The model first sees the list of laws and says which could govern the matter and what words the rule would use (`book-search-v1`). The whole book is searched, and each named law again on its own, so a small law is not crowded out. The three likeliest laws are also leafed through (`book-skim-v1`): the model sees how every passage begins and picks up to eight to read in full. That finds a rule whose heading the scan garbled ("rec9g~il~on" for "recognition"), which no word search finds. It costs about one second and 18,000 input tokens. The text around the best passages is read too, and a section of the Act that a rule only points to ("the conditions in Section 6-A"), found by its heading (`LibraryBook.provisions`). If the plan fails, the search still runs on the officer's words.
- **Asking instead of guessing.** A rule that may not fit the case is kept as a doubt (`rule-pick-v2`): the officer sees one question, the passage with its page, and Yes and No. One answer settles every rule that raised the same question. A doubt is not written into the draft and blocks the download.
- **Attaching the order.** `ChatRequest.order_id` names a PDF of the officer's own, only in the built-in book's chat. The facts come from the order, each with its page, and the rules from the manual. It stays attached for the rest of that chat, and what the officer told before attaching it is kept.
- **Seeing the page.** `GET /documents/{id}/pages/{page}` gives one page's text to whoever may read that document. The screen marks the quoted passage. It is the scan's text, not a picture of the page: pictures would add 70 to 95 MB to the app.
- **Several chats.** `GET /chat/conversations` lists the officer's own chats about a document, and `GET /chat/history` opens one of them.
- **Replies that fit the reason.** Nothing found, only related laws found (named, with their pages), found but not confirmed, and off the subject each have their own reply. Provider limits and technical faults are shown in plain words.
- **Every law is judged.** For the manual, the reply form starts with one field per law among the sources (`qa-v13`): the id of its source that states a rule on the question, or "none". Before, the model stopped at the first law that fitted: a question on provisional pension got the primary school rule and not the college one, although both pages were read. In two runs with the real model it now gives three laws with rule numbers. It still leaves out the two-thirds rule in the Orders under the 1981 Rules (p. 450), and the 26 questions have not been rerun on `qa-v13`.
- **One message can be enough.** The first message is also read for what the order does not hold, such as the file number, the college or the decision (`draft-told-v1`). The same check applies: a value is taken only if it stands in the message. What was read from the order is not asked for again, a short request is not read, and if this call fails the draft is still made and the app asks.
- **Changes asked for beside the page.** The draft editor has its own message box (`POST /drafts/{id}/messages`). It uses the same step as the chat (`apply_message`, `draft-answer-v2`), so the same checks, confirmations and undo apply. The request carries the revision on the screen and is refused if the draft is newer, because "paragraph 5" may be another one by then. The messages are not saved as a chat: the draft keeps the changes.
- **"Leave out the first rule."** The paragraphs that state a rule of the manual are numbered for the model (`draft-answer-v2`); before, it guessed and removed another paragraph.
- **What the book contains.** "How many rules are in it?" is answered by code from the list of laws, not by the model. With the real model `intent-v7` sends 56 of 56 messages to the right place (`eval/routing.jsonl` and nine more).
- **Rules for another kind of institution.** A law whose title is about schools only is not offered for a college case, and the other way round (`for_another_kind`).
- **Measured with the real model** (`eval/manual.py`, 25 questions read off the page images): 20 right before, 25 after in three runs in a row. "How often should a managing committee meet?" had given only one of four rules, because the model filled in one part for it; `qa-v12` asks for a part per rule. These questions cover part of the 76 laws, so they are a health check, not proof for every rule.
- **Not yet**: which version of a law is in force on a given date (PR 3); a new reading of the scan (OCR), so some passages still have reading errors (PR 4).

## PR 2h: a clearer website, and which rules an order comes under

- **Which rules an order comes under.** "How many rules of the manual are related to this order?" got the number of laws in the whole book, because the router knew no question about the order and the manual together. It is now a kind of its own (`order_rules`, `intent-v8`). The model is told of it only when there is an order to compare: one is attached, or the open PDF is itself a court paper. The rules are found and checked as for a court document (`Rulebook.for_order`, `rule-pick-v2`), but all that fit are shown, not only four. Code counts and lists them (`services/order_rules.py`). A rule in doubt is listed with the question that settles it, and what the officer has written since the order was attached is known when they ask again. If the search fails the officer is told to try again: "no such rule" would be untrue.
- **Measured with the real model:** 59 of 59 messages go to the right place (`eval/routing.jsonl`; `python -m eval.routing --order` runs only the 12 with an order). An invented pension order gets four rules in about seven seconds.
- **Badly scanned lines.** The quotation of a rule must stand in the passage. Of 69 different quotations saved during testing, the check refused three, all of the same line, Rule 10(1) of the 1981 Rules, which the scan breaks into short pieces ("Pensl,?n sanctl~mng Aut.honty"). The stretch around the longest match is now also compared as a whole. That accepts two of the three; the third leaves words out with "…" and is still refused. Of 1,738 pairs of a quotation and another passage, it accepts none that was refused before. (Eight were already accepted, because the same text stands twice in the book.)
- **All drafts in one place.** `GET /drafts` lists the officer's court documents, the last changed first, each with its order and the number of points left. Before, a draft was found again only through its document or chat.
- **One list of what is left.** The draft editor shows the page, and beside it four tabs: To do, Details, Rules and Changes. To do holds everything that blocks the download, and each point can be settled where it stands. The download button leads to the first one that is left.
- **Nothing typed is lost.** A detail saves when its field is left, and also when the page goes away while the officer is still in it. The changes of one draft are sent one after another, each with the revision the one before has led to, so quick clicks do not collide. An open paragraph, a quotation being corrected and a message being typed are kept while another page is looked at (`lib/useKept.ts`). The top of the page says "Not saved yet", and the browser asks before it closes such a page.
- **Pages have an address in the browser's history**, so Back and Forward work and a reload stays where it was. The history holds only ids, no text.
- **Movement.** A change of page is one short movement made by the browser (`lib/movePage.ts`, React's `ViewTransition`), prepared in the background so that the old page stays usable. Only opacity and position are animated. Nothing moves for people who have asked their system for less motion.
- **Not yet**: the editor works on one draft in one window at a time. If it was changed elsewhere, the latest version is shown and the officer repeats the last change.

## PR 2i: long messages, and what was told earlier in the chat

- **A long message is used whole.** The message box cut a pasted text at 2,000 characters without a word, so the end of a detailed request was lost. A message may now have 8,000 characters (`MAX_MESSAGE_CHARS`). A longer one stays in the box, with the number of characters to take out, and is not sent. The router and the search read only the beginning and the end of a very long message (`core/text.py`, `gist`).
- **The officer's own reasons and points.** The first message is also read for these (`draft-told-v2`). Before, they were left out without a word until they were sent again. The model puts each into one formal paragraph. In a speaking order it becomes a line of the reasons, after the rules; in an affidavit a paragraph after the one on the appeal (`OWN_POINTS`). A point with a figure that the officer did not write is dropped, and the officer confirms the wording. For an affidavit the model also sees what its paragraphs say anyway, so that it does not repeat them. What a rule says is never taken from the officer.
- **What was told earlier.** Nothing new is stored: the officer's earlier messages in the same chat are read again. The router (`intent-v9`) sees the last six messages and, before those, up to 3,000 characters of what the officer wrote. It says whether the message needs any of it (`earlier`). For a question, the facts that a rule may depend on are put into the rewritten question, without names, so both the search and the answer have them. For a letter or a court document, the officer's earlier messages are given to the model with the request (up to 8,000 characters).
- **Not mixing two people.** A request that does not refer back gets nothing from before. When several people were talked about and it is not clear who is meant, the app asks once; the reply completes the request. In a court document every fact from an earlier message has to be confirmed.
- **Measured with the real model:** 71 of 71 messages go to the right place, 12 of them follow-ups in a chat (`python -m eval.routing --chat`). One message of 2,341 characters with an invented order gave a speaking order without gaps, with six paragraphs from the officer's own reasons and points. "Write a letter for him" used the name, college, dates and service told three messages before.
- **Not yet**: the box beside the open draft does not see the chat. Moving a speaking order to an affidavit format leaves the reasons behind, the officer's own ones too.

## PR 2j: questions beside the open draft

- **One box for both.** The box in the draft editor only made changes; for a question the officer was sent back to the chat. `POST /drafts/{id}/messages` now also answers questions, with the chat's own parts: the router (`intent-v9`), the search in the manual and in the court order, and the check that each sentence names its passage. No new prompt and no new search.
- **A question does not write into the document.** What opens like a question ("what", "which", "how many") is first taken as one (`opens_a_question`), and only if the router says it is none is it tried as a change. Everything else is tried as a change first, as before.
- **Follow-ups.** Nothing is stored: the page sends the last three messages of the box with their replies, and the router uses them to complete the next one.
- **Not yet**: the box does not know what was said in the main chat, and the chat does not show what was asked in the box. It writes no other letters.
