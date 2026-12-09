# Operator interface

The binary stream uses byte `0x1e`, one UTF-8 JSON object, and byte `0x0a` per record. Escaped newline characters inside JSON strings belong to the payload. Offsets are zero-based and the stop of a frame is exclusive. UTF-8 or JSON errors stay local to their frame.

- `pair` records carry `event`, `pair`, `kind`, `prompt`, `left`, and `right`. The latter two are the model responses being compared.
- `vote` records carry `event`, `pair`, `kind`, `judge`, `rev`, `choice`, and `note`. Choices are `left`, `right`, `tie`, and `abstain`.
- `seal` records carry `event`, `pair`, `kind`, and `revisions`, an object mapping judge ids to positive revisions.
- `/api/open` takes `{stream, limit?}`. `/api/feed` takes `{stream, sequence, encoded, final?}` with Base64 carrying arbitrary binary. The first sequence is 0. A retry uses identical bytes and `final`. `/api/inspect` reports faults, progress and evidence.
- `/api/bundle` takes `{stream, until?, rule?}`. `until` is a byte cutoff. `rule` accepts `jurors` and `margin`. `/api/publish` takes `{channel, expected, bundle, use?}` and returns the consumer payload. Supported uses are `training` and `review`. `GET /api/preference?channel=train&version=1` reads a generation. `GET /healthz` is the health probe.
