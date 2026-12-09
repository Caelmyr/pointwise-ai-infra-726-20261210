from collections import Counter
from ..vote_fold.service import seal_alignment
from .contracts import Verdict


def evaluate(ballot, rule, mode='immediate'):
    alignment = seal_alignment(ballot)
    votes = ballot.latest
    extra = []
    if mode == 'sealed':
        votes = alignment['ready']
        if alignment['status'] != 'complete':
            extra.append('seal-' + alignment['status'])
    elif mode != 'immediate':
        raise ValueError('unknown evaluation mode')
    counts = Counter(row.terms['choice'] for row in votes.values())
    left, right = counts['left'], counts['right']
    delta = left - right
    reasons = [*sorted(ballot.faults), *extra]
    if ballot.template is None:
        reasons.append('missing-pair')
    if left + right + counts['tie'] < rule.jurors:
        reasons.append('insufficient-jurors')
    if abs(delta) < rule.margin:
        reasons.append('insufficient-margin')
    selection = ('left' if delta > 0 else 'right') if not reasons else None
    pinned = alignment['status'] == 'complete' and all(votes.get(judge) == entry for judge, entry in alignment['ready'].items())
    pinned = pinned and len(votes) == len(alignment['ready'])
    return Verdict(ballot.key, 'review' if reasons else 'ready', selection, left, right, counts['tie'], counts['abstain'],
                   tuple(reasons), {judge: item.terms['rev'] for judge, item in votes.items()}, pinned)


def summarize(verdicts):
    resolutions = Counter(row.outcome for row in verdicts)
    waits = Counter(code for row in verdicts for code in row.reasons)
    winners = Counter(row.winner for row in verdicts if row.winner)
    return {'outcomes': dict(sorted(resolutions.items())), 'reason_counts': dict(sorted(waits.items())),
            'winner_counts': dict(sorted(winners.items())), 'confirmed': sum(row.stable_evidence for row in verdicts)}


def review_queue(verdicts):
    priority = lambda row: (not any('conflict' in code for code in row.reasons), -len(row.reasons), row.pair)
    return [row.serial() for row in sorted((item for item in verdicts if not item.eligible), key=priority)]


def compare(before, after):
    snapshots = [{row.pair: row for row in inputs} for inputs in (before, after)]
    older, current = snapshots
    changes = []
    for key in sorted(older.keys() | current.keys()):
        prior, incoming = older.get(key), current.get(key)
        if prior != incoming:
            changes.append({'pair': key, 'before': prior.serial() if prior else None, 'after': incoming.serial() if incoming else None})
    return changes


def support_margin(verdicts, policy):
    output = []
    for item in verdicts:
        observed = item.left + item.right + item.ties
        output.append({'pair': item.pair, 'jurors_remaining': max(0, policy.jurors - observed),
                       'margin_remaining': max(0, policy.margin - abs(item.left - item.right)),
                       'abstained': item.abstentions, 'direction_score': item.left - item.right})
    return output


def stability_report(verdicts):
    return {'stable': sorted(result.pair for result in verdicts if result.stable_evidence),
            'unstable_ready': sorted(result.pair for result in verdicts if result.eligible and not result.stable_evidence),
            'waiting': sorted(result.pair for result in verdicts if not result.eligible)}


def classify_support(verdicts, policy):
    output = {'quorum-at-limit': [], 'margin-at-limit': [], 'both-above-limits': []}
    for row in verdicts:
        counted = row.left + row.right + row.ties
        margin = abs(row.left - row.right)
        if counted == policy.jurors:
            output['quorum-at-limit'].append(row.pair)
        if margin == policy.margin:
            output['margin-at-limit'].append(row.pair)
        if counted > policy.jurors and margin > policy.margin:
            output['both-above-limits'].append(row.pair)
    return {key: sorted(values) for key, values in output.items()}


def review_reasons(verdicts):
    cases = {}
    for row in verdicts:
        for reason in row.reasons:
            cases.setdefault(reason, []).append(row.pair)
    return [{'reason': key, 'pairs': sorted(set(values)), 'count': len(set(values))} for key, values in sorted(cases.items())]


def has_retractions(preview, sealed):
    all_ready = {verdict.pair: verdict for verdict in preview if verdict.eligible}
    after = {verdict.pair: verdict for verdict in sealed if verdict.eligible}
    removed = sorted(all_ready.keys() - after.keys())
    reversed_ = sorted(key for key in all_ready.keys() & after.keys() if all_ready[key].winner != after[key].winner)
    confirmed = sorted(all_ready.keys() & after.keys() - set(reversed_))
    return {'withdrawn': removed, 'winner_reversed': reversed_, 'confirmed': confirmed}


def decision_counts_by_support(verdicts):
    coverage = {}
    for row in verdicts:
        respondents = row.left + row.right + row.ties + row.abstentions
        cutoff = coverage.setdefault(respondents, Counter())
        cutoff[row.outcome] += 1
    return [{'respondents': n, 'outcomes': dict(sorted(counts.items()))} for n, counts in sorted(coverage.items())]


def stable_choice(verdicts):
    order = {'left': [], 'right': []}
    for item in verdicts:
        if item.eligible and item.stable_evidence:
            order[item.winner].append(item.pair)
    return {key: sorted(values) for key, values in order.items()}


def accepts_training(verdict):
    return verdict.eligible and verdict.stable_evidence
