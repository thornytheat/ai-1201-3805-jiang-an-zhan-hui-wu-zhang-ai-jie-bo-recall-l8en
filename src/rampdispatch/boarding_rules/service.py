from .handover import attach_handover, validity_evidence
from .contracts import Finding, clean_time, number, private_groups
from ..stop_recall.contracts import reachable
from ..mobility_brief.contracts import finite


def admit(candidate, view, request, groups):
    row = candidate.row
    if candidate.identity in view.masked:
        return Finding(candidate, False, 'operational_hold')
    if not reachable(row, request):
        return Finding(candidate, False, 'outside_effective_scope')
    required = private_groups(row)
    if required and required.isdisjoint(groups):
        return Finding(candidate, False, 'restricted_material')
    attributes = row.get('attributes', {})
    reason, value, evidence = check(attributes, request.facts, request.at)
    if reason:
        return Finding(candidate, False, reason)
    return attach_handover(Finding(candidate, True, 'admissible', value, 'catalog', evidence), request)


def evaluate(candidates, view, request, groups):
    return [validity_evidence(admit(candidate, view, request, groups), request) for candidate in candidates]


def check(trip, rider, at):
    departs = clean_time(trip.get('departs'), 'departs')
    arrives = clean_time(trip.get('arrives'), 'arrives')
    transfer = rider.get('connect_by')
    if departs is None or arrives is None or not at <= departs < arrives:
        return 'missing_live_departure', None, None
    if transfer is None or arrives >= transfer:
        return 'misses_connection', None, None
    need = rider.get('wheelchairs', 1)
    spaces = number(trip, 'securement_spaces', maximum=10)
    if not 0 <= need <= 10 or int(need) != need or spaces is None or need > spaces:
        return 'securement_capacity_unavailable', None, None
    if need and trip.get('ramp_inspected') is not True:
        return 'ramp_not_cleared', None, None
    if rider.get('stop') != trip.get('stop'):
        stops = trip.get('walk_from', {})
        distance = finite(stops.get(rider.get('stop'))) if isinstance(stops, dict) else None
        if distance is None or not 0 <= distance <= rider.get('max_walk', 200):
            return 'boarding_point_out_of_reach', None, None
    return None, (arrives - at).total_seconds() / 60, {'departs': departs.isoformat(), 'arrives': arrives.isoformat(), 'wheelchairs': int(need)}



def duty_review(findings, request):
    count = {}
    for finding in findings:
        if not finding.eligible:
            count[finding.reason] = count.get(finding.reason, 0) + 1
    result = {'observed':len(findings), 'admissible':len(findings)-sum(count.values())}
    if result['admissible']:
        return result
    missing = []
    intake = request.facts
    if 'stop' not in intake:
        missing.append('stop')
    if 'wheelchairs' not in intake:
        missing.append('wheelchairs')
    if 'connect_by' not in intake:
        missing.append('connect_by')
    highest = min(count, key=lambda reason: (-count[reason], reason), default='no_live_candidate')
    result.update(top_blocker=highest, unresolved_fields=missing, operator_action='请核对候车点、轮椅固定位置与接续时刻')
    return result
