from collections import Counter
from .contracts import Ballot, Folded


def fold(events):
    ballots, ids = {}, {}
    echoes = invalid = 0
    for _, event in events:
        ballot = ballots.setdefault(event.pair, Ballot(event.pair))
        other = ids.get(event.event)
        if other:
            if other == event:
                echoes += 1
            else:
                ballot.faults.add('event-identity-conflict')
                ballots[other.pair].faults.add('event-identity-conflict')
                invalid += 1
            continue
        ids[event.event] = event
        ballot.events += 1
        if event.kind == 'pair':
            _place(ballot, event, 'template', 'pair-content-conflict')
        elif event.kind == 'seal':
            _place(ballot, event, 'seal', 'seal-conflict')
        else:
            revisions = ballot.votes.setdefault(event.terms['judge'], {})
            identity = event.terms['rev']
            previous = revisions.get(identity)
            if previous is None:
                revisions[identity] = event
            elif previous.fingerprint != event.fingerprint:
                ballot.faults.add('judge-revision-conflict')
            elif event.event < previous.event:
                revisions[identity] = event
    return Folded(tuple(row for _, row in sorted(ballots.items())), len(ids), echoes, invalid)


def _place(ballot, event, slot, reason):
    previous = getattr(ballot, slot)
    if previous is None or previous.fingerprint == event.fingerprint and event.event < previous.event:
        setattr(ballot, slot, event)
    elif previous.fingerprint != event.fingerprint:
        ballot.faults.add(reason)


def seal_alignment(ballot):
    if not ballot.sealed:
        return {'status': 'unsealed', 'pending': {}, 'ignored_newer': {}, 'ready': {}}
    wanted = ballot.seal.terms['revisions']
    ready, missing, newer = {}, {}, {}
    for judge, rev in wanted.items():
        available = ballot.votes.get(judge, {})
        if rev in available:
            ready[judge] = available[rev]
        else:
            missing[judge] = rev
        later = sorted(value for value in available if value > rev)
        if later:
            newer[judge] = later
    return {'status': 'waiting' if missing else 'complete', 'ready': ready, 'pending': missing, 'ignored_newer': newer}


def audit_ballots(folded):
    flags = Counter()
    rows = []
    for ballot in folded.ballots:
        coverage = seal_alignment(ballot)
        flags[coverage['status']] += 1
        rows.append({'pair': ballot.key, 'has_pair': bool(ballot.template), 'available_judges': list(ballot.latest),
                     'status': coverage['status'], 'faults': sorted(ballot.faults), 'waiting': coverage['pending'],
                     'post_seal_revisions': coverage['ignored_newer']})
    return {**folded.counts(), 'seal_status': dict(sorted(flags.items())), 'details': rows}


def vote_movements(ballot):
    changes = []
    for judge, group in sorted(ballot.votes.items()):
        previous = None
        for number, item in sorted(group.items()):
            label = item.terms['choice']
            if previous is not None and previous != label:
                changes.append({'judge': judge, 'rev': number, 'before': previous, 'after': label})
            previous = label
    return changes


def audit_revisions(ballot):
    examined = seal_alignment(ballot)
    answer = []
    clauses = ballot.seal.terms['revisions'] if ballot.seal is not None else {}
    for judge in sorted(ballot.votes.keys() | clauses.keys()):
        revisions = sorted(ballot.votes.get(judge, {}))
        current = clauses.get(judge)
        answer.append({'judge': judge, 'stored': revisions, 'sealed': current,
                       'not_received': judge in examined['pending'], 'post_seal': examined['ignored_newer'].get(judge, [])})
    return answer


def completion_matrix(folded):
    rows = []
    for ballot in folded.ballots:
        status = seal_alignment(ballot)
        needed = len(ballot.seal.terms['revisions']) if ballot.sealed else 0
        rows.append({'pair': ballot.key, 'template_available': ballot.template is not None,
                     'specified': needed, 'available': len(status['ready']), 'unresolved': len(status['pending']),
                     'unlisted_judges': sorted(ballot.votes.keys() - ballot.seal.terms['revisions'].keys()) if ballot.sealed else [],
                     'judges': audit_revisions(ballot)})
    return rows


def revision_integrity(folded):
    result = []
    for ballot in folded.ballots:
        for judge, revisions in sorted(ballot.votes.items()):
            keys = sorted(revisions)
            intervals = [[left + 1, right - 1] for left, right in zip(keys, keys[1:]) if right - left > 1]
            if keys[0] > 1:
                intervals.insert(0, [1, keys[0] - 1])
            if intervals:
                result.append({'pair': ballot.key, 'judge': judge, 'unseen_ranges': intervals})
    return result


def ballot_lookup(folded, pair):
    return next((ballot for ballot in folded.ballots if ballot.key == pair), None)


def known_pairs(folded):
    return sorted(row.key for row in folded.ballots if row.template is not None)
