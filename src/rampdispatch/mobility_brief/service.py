from datetime import datetime, timezone
from dataclasses import replace
from .contracts import InputProblem, Request, checked_facts, instant, key, tokenize


def parse(payload, fields, *, clock=None):
    if not isinstance(payload, dict):
        raise InputProblem('expected_object', 'request')
    allowed = {'text', 'subject', 'venue', 'at', 'facts', 'limit', 'conversation', 'request_id'}
    if extra := sorted(payload.keys() - allowed):
        raise InputProblem('unknown_request_field', extra[0])
    text = payload.get('text', '')
    if not isinstance(text, str) or len(text) > 1000:
        raise InputProblem('invalid_query_length', 'text')
    conversation = payload.get('conversation')
    if conversation is not None:
        key(conversation, 'conversation')
    venue = payload.get('venue')
    if venue is None:
        if conversation is None:
            raise InputProblem('invalid_identifier', 'venue')
        scope = None
    else:
        scope = key(venue, 'venue')
    subject = key(payload.get('subject'), 'subject')
    at = instant(payload['at']) if 'at' in payload else (clock or datetime.now(timezone.utc))
    limit = payload.get('limit', 5)
    if type(limit) is not int or not 1 <= limit <= 30:
        raise InputProblem('limit_out_of_range', 'limit')
    request_id = payload.get('request_id')
    if request_id is not None:
        key(request_id, 'request_id')
    facts = checked_facts(payload.get('facts', {}), fields)
    apply_operational_fact_limits(facts, at)
    return Request(
        text, subject, scope, at, tokenize(text),
        facts,
        limit, conversation, request_id,
    )


def with_context(current, earlier_text):
    inherited = tuple(term for term in tokenize(earlier_text) if not term.excluded)
    return replace(current, terms=(*inherited, *current.terms))


def eligible_terms(request):
    forbidden = {term.value for term in request.terms if term.excluded}
    included = tuple(dict.fromkeys(term.value for term in request.terms if not term.excluded))
    return tuple(part for part in included if part not in forbidden), forbidden


def apply_operational_fact_limits(facts, moment):
    max_walk = facts.get('max_walk')
    if max_walk is not None and not 0 <= max_walk <= 2000:
        raise InputProblem('outside_max_walk_range', 'max_walk')
    wheelchairs = facts.get('wheelchairs')
    if wheelchairs is not None and not 0 <= wheelchairs <= 10:
        raise InputProblem('outside_wheelchairs_range', 'wheelchairs')
    transfer = facts.get('connect_by')
    if transfer is not None and transfer <= moment:
        raise InputProblem('connection_already_closed', 'connect_by')
    capacity = facts.get('wheelchairs')
    if capacity is not None and not capacity.is_integer():
        raise InputProblem('wheelchair_count_not_integral', 'wheelchairs')


def classified_intent(request):
    return 'securement-needed' if request.facts.get('wheelchairs', 1) else 'step-free'
