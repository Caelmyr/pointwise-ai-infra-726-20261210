# Service boundaries

`byte_frames` decodes transport boundaries with a durable bounded cursor. `judgment_wire` validates events and preserves exact text. `session_log` atomically writes chunk receipts, decoded events, and fault offsets. `vote_fold` groups isolated pairs and tracks judge revisions. `verdict_gate` evaluates support and agreement. `preference_export` stores stable chosen/rejected rows or review evidence. `release_index` binds an export to a channel, intent and generation and verifies data on read.

A parser restart reads both the cursor and prior write receipts. A detached forecast bundle can be compared to a new one while the active generation continues to serve the published evidence window. Each accepted frame is stored with byte start and end bounds so an older cutoff can only see records that had ended by then.

## Three consumer views of one evidence window

1. **Human preview** — an `immediate` bundle evaluates the latest revision of every vote. It is published with `use=review`; consumers receive the review queue, reasons and stability proof, never chosen/rejected rows. Preview may run before any pair is sealed.
2. **Training release** — a `sealed` bundle evaluates only the revisions named by each pair's seal. Pairs whose seal is complete and whose jurors clear the rule become confirmed `Preference` rows; unsealed pairs, missing pinned revisions, post-seal substitutes and conflicting ballots stay out of training and appear on the review queue instead.
   - `scope=sample` publishes the confirmed rows immediately so the first training batch is not delayed; not-ready pairs are held for review and arrive in a later generation.
   - `scope=batch` runs the all-or-nothing gate (`preference_export.batch_gate`). Publishing fails unless every pair in the cutoff window is confirmed, so a consumer that must read an entire batch never observes two different sizes across reads. The same sealed bundle can first be previewed on a review channel and, once the gate opens, published on a batch channel.
3. **Historical readback** — `release_index.readback` reconstructs, per pair, the seal-pinned verdict and its reasons, the content hash of the actual downstream `Preference` row (or `null` while in review), plus the bundle evidence hash and a release integrity flag. Releases and bundles are content-addressed and re-verified on every read, so a stored generation always points at the exact evidence and rule it was decided under.

Channel `use` and release `scope` cannot change between generations; optimistic concurrency is enforced through the `expected` active version. Re-publishing an identical bundle/use/scope returns the existing version instead of minting a new generation.
