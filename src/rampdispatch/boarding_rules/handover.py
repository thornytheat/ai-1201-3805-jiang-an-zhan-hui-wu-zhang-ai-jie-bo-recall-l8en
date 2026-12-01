from dataclasses import replace
from .contracts import clean_time


def handover_facts(finding, request):
    catalog = finding.candidate.row['attributes']

    connection = request.facts['connect_by']
    arrivals = clean_time(catalog['arrives'], 'arrives')
    departure = clean_time(catalog['departs'], 'departs')
    origin = request.facts.get('stop')
    same_stop = origin == catalog.get('stop')
    leg = 0 if same_stop else catalog['walk_from'][origin]
    remaining = (connection - arrivals).total_seconds()/60
    platform = (departure - request.at).total_seconds()/60
    assist = 'ramp-liaison' if platform < 12 or not same_stop else 'posted-boarding-point'
    return dict(finding.facts, walk_metres=leg, departure_buffer_minutes=platform,
                onward_connection_margin_minutes=remaining, boarding_instruction=assist)



def attach_handover(finding, request):
    if not finding.eligible:
        return finding
    facts = handover_facts(finding, request)
    return replace(finding, facts=facts)


def explain_limits(findings):
    descriptions = []
    for inspected in findings:
        if not inspected.eligible:
            descriptions.append(inspected.reason)
    return tuple(sorted(set(descriptions)))


from datetime import timedelta


def proof_end(row, request):
    anchor = request.at
    expires = anchor + timedelta(minutes=20)
    event = 'desk-recheck-period'
    that = row.get('attributes', {})
    stops = [('valid_until', row.get('valid_until'), 'published-effective-window')]
    stops.append(('departs', that.get('departs'), 'departure-clock'))
    for field, raw, explanation in stops:
        if raw is None:
            continue
        time = clean_time(raw, field)
        if time is None:
            return None, 'invalid_proof_expiry'
        if time < expires:
            expires, event = time, explanation
    if expires <= anchor:
        return None, event
    return expires, event


def validity_evidence(finding, request):
    if not finding.eligible:
        return finding
    closes, explanation = proof_end(finding.candidate.row, request)
    if closes is None:
        return replace(finding, eligible=False, reason=explanation, facts=None)
    payload = dict(finding.facts or {}, proof_expires=closes.isoformat(), proof_boundary=explanation)
    return replace(finding, facts=payload)
