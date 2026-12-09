# Service boundaries

`byte_frames` decodes transport boundaries with a durable bounded cursor. `judgment_wire` validates events and preserves exact text. `session_log` atomically writes chunk receipts, decoded events, and fault offsets. `vote_fold` groups isolated pairs and tracks judge revisions. `verdict_gate` evaluates support and agreement. `preference_export` stores stable chosen/rejected rows or review evidence. `release_index` binds an export to a channel, intent and generation and verifies data on read.

A parser restart reads both the cursor and prior write receipts. A detached forecast bundle can be compared to a new one while the active generation continues to serve the published evidence window. Each accepted frame is stored with byte start and end bounds so an older cutoff can only see records that had ended by then.
