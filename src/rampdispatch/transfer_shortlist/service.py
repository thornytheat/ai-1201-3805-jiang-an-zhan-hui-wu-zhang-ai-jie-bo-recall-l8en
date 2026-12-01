from .contracts import Selection, category, eligible, list_rejections


def selected_item(finding, *, citation=False):
    value = finding.candidate
    row = value.row
    output = {'id': value.identity, 'label': row['label'], 'channels': list(value.channels),
              'value': finding.operational, 'source': finding.source, 'evidence': finding.facts or {},
              'matched_terms': sorted(value.terms)}
    if citation:
        output['quote'] = row.get('text', '')
        output['span'] = row.get('attributes', {}).get('span')
    return output


def choose(findings, request, metadata, runtime):
    rejections = list_rejections(findings)
    approved = eligible(findings)
    ordered, measures = rank(approved, request, metadata, runtime)
    unique = []
    keys = set()
    for item in ordered:
        if item.candidate.identity in keys:
            continue
        keys.add(item.candidate.identity)
        unique.append(item)
        if len(unique) == request.limit:
            break
    evidence = dict(measures, eligible_count=len(approved), unique_selected=len(unique))
    return Selection(tuple(unique), rejections, evidence)


def decision_envelope(selection, request, view, retrieval):
    listed = [selected_item(finding, citation=False) for finding in selection.ordered]
    result = {
        'action': 'propose-ramp-transfer' if listed else 'request-accessible-assistance',
        'venue': request.scope,
        'as_of': request.at.isoformat(),
        'generation': view.generation,
        'cursor': view.cursor,
        'safety_epoch': view.safety_epoch,
        'snapshot': view.digest,
        'accessible_transfers': listed,
        'reasons': selection.reasons,
        'selection': selection.evidence,
        'retrieval': retrieval,
    }
    return result


def rank(connections, request, metadata, runtime):
    sorted_trips = sorted(connections, key=lambda trip: (trip.operational, -len(trip.candidate.channels), trip.candidate.identity))
    stops = set()
    main, alternatives = [], []
    for trip in sorted_trips:
        location = category(trip, 'stop')
        if location in stops:
            alternatives.append(trip)
        else:
            stops.add(location)
            main.append(trip)
    return [*main, *alternatives], {'different_boarding_points': len(stops), 'direct_routes_first': False}


def review_offer(selection, request):
    offers = selection.ordered
    if not offers:
        return {'offered': 0, 'handover_ready': False, 'requires_review': sorted(selection.reasons)}
    inspected = set()
    duplicate_ids = set()
    state = []
    for selected in offers:
        evidence = selected.facts or {}
        bank = selected.candidate.identity
        if bank in inspected:
            duplicate_ids.add(bank)
        inspected.add(bank)
        operational_data = {}
        if 'walk_metres' in evidence:
            operational_data['walking_m'] = evidence['walk_metres']
        if 'boarding_instruction' in evidence:
            operational_data['boarding_instruction'] = evidence['boarding_instruction']
        if 'onward_connection_margin_minutes' in evidence:
            operational_data['connection_slack'] = evidence['onward_connection_margin_minutes']
        state.append({'choice':bank, 'availability_basis':selected.source, 'handover':operational_data})
    return {'offered':len(inspected), 'handover_ready':not duplicate_ids and all(item['handover'] for item in state),
            'first_action': state[0]['handover'].get('connection_slack'), 'offer_notes':state}



def verify_handover(decision):
    audit = decision['handover']
    choices = decision['accessible_transfers']
    if len(choices) != audit['offered']:
        raise OperationalResultError('receipt_choice_tally_conflict')
    records = audit.get('offer_notes', [])
    if [offer['choice'] for offer in records] != [choice['id'] for choice in choices]:
        raise OperationalResultError('confirmation_order_differs')
    if not choices:
        return {'can_confirm':False, 'policy': 'manual_review'}
    first = records[0]['handover']
    if 'walking_m' not in first or 'boarding_instruction' not in first:
        raise OperationalResultError('missing_walking_m_or_boarding_instruction')
    if not audit['handover_ready']:
        raise OperationalResultError('invalid_connection_slack_handover')
    return {'can_confirm':True, 'policy':'plan-transfer', 'receipt_field':'walking_m',
            'primary':choices[0]['id'], 'connection_slack':first.get('connection_slack')}


class OperationalResultError(RuntimeError):
    """A choice and its acceptance evidence must agree before a receipt can be filed."""



def approval_deadline(decision):
    choices = decision['accessible_transfers']
    offer_limits = {}
    for item in choices:
        evidence = item.get('evidence', {})
        close = evidence.get('proof_expires')
        if not isinstance(close, str) or close <= decision['as_of']:
            raise OperationalResultError('shuttle_proof_has_no_live_window')
        offer_limits[item['id']] = close
    return {'earliest_recheck_at':min(offer_limits.values(), default=None), 'valid_by_choice':offer_limits}
