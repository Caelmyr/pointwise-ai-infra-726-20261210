from ..judgment_wire.contracts import checksum, stable
from ..verdict_gate.service import evaluate, review_queue, stability_report, summarize, support_margin, classify_support, review_reasons, decision_counts_by_support, stable_choice, accepts_training
from ..vote_fold.service import audit_ballots, fold, vote_movements, completion_matrix, revision_integrity, known_pairs
from .contracts import Bundle, Preference


def preference(ballot, verdict):
    if not verdict.eligible or ballot.template is None:
        return None
    raw = ballot.template.terms
    left, right = raw['left'], raw['right']
    winner, rejected = (left, right) if verdict.winner == 'left' else (right, left)
    return Preference(ballot.key, raw['prompt'], winner, rejected, verdict.revisions, verdict.winner, verdict.stable_evidence)


def prepare(stream, offset, events, policy, mode='immediate'):
    events = tuple(events)
    folded = fold(events)
    decisions = tuple(evaluate(ballot, policy, mode) for ballot in folded.ballots)
    ranked = tuple(row for ballot, decision in zip(folded.ballots, decisions) if (row := preference(ballot, decision)) is not None)
    audit = {'fold': audit_ballots(folded), 'verdicts': summarize(decisions), 'margin': support_margin(decisions, policy),
             'stability': stability_report(decisions), 'matrix': completion_matrix(folded),
             'revision_gaps': revision_integrity(folded), 'boundaries': classify_support(decisions, policy),
             'review_reasons': review_reasons(decisions), 'review_density': decision_counts_by_support(decisions), 'sealed_choices': stable_choice(decisions),
             'registered_pairs': known_pairs(folded), 'changes': {row.key: vote_movements(row) for row in folded.ballots}}
    evidence = checksum([[pos, event.serial()] for pos, event in events])
    return Bundle(stream, offset, evidence, {**policy.serial(), 'mode': mode}, ranked, decisions, audit)


def dataset(bundle, pairs=None, confirmed=False):
    scope = set(pairs) if pairs is not None else None
    chosen = [row.serial() for row in bundle.rows if (scope is None or row.pair in scope) and (not confirmed or row.confirmed)]
    return {'bundle': bundle.identity, 'content': bundle.content, 'count': len(chosen), 'rows': chosen,
            'jsonl': ''.join(stable(row) + '\n' for row in chosen)}


def review(bundle):
    return {'bundle': bundle.identity, 'review': review_queue(bundle.verdicts), 'proof': bundle.audit['stability']}


def verify(bundle):
    verdicts = {item.pair: item for item in bundle.verdicts}
    ids = set()
    invalid = []
    for item in bundle.rows:
        condition = verdicts.get(item.pair)
        if item.pair in ids or condition is None or not condition.eligible or condition.winner != item.selection:
            invalid.append(item.pair)
        ids.add(item.pair)
    missing = sorted(row.pair for row in bundle.verdicts if row.eligible and row.pair not in ids)
    return {'valid': not (invalid or missing), 'invalid': sorted(set(invalid)), 'missing': missing, 'rows': len(ids)}


def difference(before, after):
    old, new = ({item.pair: item for item in bundle.rows} for bundle in (before, after))
    return {'added': sorted(new.keys() - old.keys()), 'removed': sorted(old.keys() - new.keys()),
            'changed': [{'pair': key, 'before': old[key].selection, 'after': new[key].selection,
                         'confirmation_changed': old[key].confirmed != new[key].confirmed} for key in sorted(old.keys() & new.keys())
                        if old[key] != new[key]]}


def export_manifest(bundle):
    groups = {'confirmed': [], 'provisional': []}
    text_bytes = 0
    for row in bundle.rows:
        target = groups['confirmed'] if row.confirmed else groups['provisional']
        target.append({'pair': row.pair, 'identity': row.identity, 'selected': row.selection})
        text_bytes += len(row.prompt.encode('utf-8')) + len(row.chosen.encode('utf-8')) + len(row.rejected.encode('utf-8'))
    return {'bundle': bundle.identity, 'text_bytes': text_bytes, 'policy': bundle.policy, **groups}


def reconcile_export(bundle, seen):
    if not isinstance(seen, list) or any(not isinstance(row, str) for row in seen):
        raise ValueError('observed keys must be a list of identities')
    sent = set(seen)
    wanted = {row.pair for row in bundle.rows}
    held = {row.pair for row in bundle.verdicts if not row.eligible}
    return {'bundle': bundle.identity, 'complete': wanted == sent, 'known': sorted(wanted & sent), 'missing': sorted(wanted - sent),
            'held_but_consumed': sorted(sent & held), 'unexpected': sorted(sent - wanted - held)}


def stage_receipts(bundle):
    result = []
    by_pair = {row.pair: row for row in bundle.rows}
    for result_item in bundle.verdicts:
        row = by_pair.get(result_item.pair)
        result.append({'pair': result_item.pair, 'state': 'exported' if row is not None else 'awaiting-review',
                       'hash': row.identity if row else None, 'reasons': list(result_item.reasons),
                       'choice': row.selection if row else None, 'confirmed': result_item.stable_evidence})
    return result


def batch_chapters(bundle, maximum):
    if type(maximum) is not int or not 1 <= maximum <= 1024:
        raise ValueError('maximum chapter size outside limits')
    chapters = []
    for start in range(0, len(bundle.rows), maximum):
        window = bundle.rows[start:start + maximum]
        chapters.append({'start': start, 'stop': start + len(window), 'keys': [item.pair for item in window],
                         'content': checksum([item.serial() for item in window])})
    return chapters


def batch_gate(bundle):
    """All-or-nothing gate: every pair visible in the evidence window must be training-ready."""
    exported = {row.pair: row for row in bundle.rows}
    blocked = []
    for verdict in bundle.verdicts:
        record = exported.get(verdict.pair)
        if record is None or not record.confirmed or not verdict.stable_evidence:
            blocked.append({'pair': verdict.pair, 'reasons': list(verdict.reasons),
                            'stage': 'awaiting-review' if record is None else 'provisional'})
    ready = sorted(row.pair for row in bundle.rows if row.confirmed)
    return {'bundle': bundle.identity, 'offset': bundle.offset, 'mode': bundle.policy.get('mode'),
            'open': not blocked, 'ready_pairs': ready, 'ready_count': len(ready),
            'blocking': blocked, 'blocking_count': len(blocked),
            'window_pairs': len(bundle.verdicts)}


def strict_training(bundle):
    if any(row.eligible and not accepts_training(row) for row in bundle.verdicts):
        return False
    return all(item.confirmed for item in bundle.rows)


def readback(bundle):
    """Tie each pair's evidence, adjudication and actual exported record into one audit view."""
    exported = {row.pair: row for row in bundle.rows}
    rows = []
    for verdict in bundle.verdicts:
        record = exported.get(verdict.pair)
        rows.append({'pair': verdict.pair, 'outcome': verdict.outcome, 'winner': verdict.winner,
                     'stable_evidence': verdict.stable_evidence, 'reasons': list(verdict.reasons),
                     'revisions': verdict.revisions,
                     'preference_identity': record.identity if record is not None else None,
                     'selection': record.selection if record is not None else None,
                     'downstream': record.serial() if record is not None else None})
    return {'bundle': bundle.identity, 'stream': bundle.stream, 'offset': bundle.offset,
            'evidence': bundle.evidence, 'content': bundle.content, 'policy': bundle.policy,
            'rows': rows}


def response_histogram(bundle):
    totals = {'left': 0, 'right': 0}
    for row in bundle.rows:
        totals[row.selection] += 1
    return totals


def find_preference(bundle, pair):
    for row in bundle.rows:
        if row.pair == pair:
            return {'bundle': bundle.identity, 'hash': row.identity, 'entry': row.serial()}
    return {'bundle': bundle.identity, 'hash': None, 'entry': None}
