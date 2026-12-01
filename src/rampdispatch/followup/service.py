import json
from dataclasses import replace
from datetime import datetime

from .contracts import Resolution
from ..boarding_log.contracts import audience_signature
from ..mobility_brief.contracts import InputProblem, instant
from ..mobility_brief.service import apply_operational_fact_limits, with_context


CONVERSATION_DDL = """
CREATE TABLE IF NOT EXISTS shuttle_conversation_turns (
    conversation TEXT NOT NULL, subject TEXT NOT NULL, audience TEXT NOT NULL,
    turn INTEGER NOT NULL, scope TEXT NOT NULL,
    context_text TEXT NOT NULL, facts TEXT NOT NULL,
    receipt TEXT NOT NULL, created TEXT NOT NULL,
    PRIMARY KEY (conversation, subject, audience, turn)
);
"""

CONTEXT_TEXT_LIMIT = 1000


def setup(con):
    con.executescript(CONVERSATION_DDL)


def facts_to_json(facts):
    encoded = {}
    for name, value in facts.items():
        if isinstance(value, datetime):
            encoded[name] = {'kind': 'time', 'value': value.isoformat()}
        else:
            encoded[name] = {'kind': 'raw', 'value': value}
    return encoded


def facts_from_json(encoded):
    facts = {}
    for name, item in encoded.items():
        if item['kind'] == 'time':
            facts[name] = instant(item['value'], name)
        else:
            facts[name] = item['value']
    return facts


def latest_turn(con, conversation, principal):
    # 历史问答按会话、主体和即时授权组隔离，其他乘客或其他展区的记录不参与接续。
    return con.execute(
        'SELECT scope, context_text, facts FROM shuttle_conversation_turns '
        'WHERE conversation=? AND subject=? AND audience=? ORDER BY turn DESC LIMIT 1',
        (conversation, principal.subject, audience_signature(principal.groups))).fetchone()


def resolve(con, request, principal):
    """Resolve a follow-up request against the conversation's latest stored turn.

    An explicit venue is the only confirmed destination change: it resets the
    inherited context when it differs from the stored hall, so old-hall facts
    never leak into the new hall's shortlist. A bare stop name only ever moves
    the waiting point, even when a hall shares the same name.
    """
    last = latest_turn(con, request.conversation, principal)
    inherited_text = ''
    inherited_facts = {}
    venue_inherited = False
    destination_reset = False
    if request.scope is not None:
        venue = request.scope
        if last is not None and last['scope'] == venue:
            inherited_text = last['context_text']
            inherited_facts = facts_from_json(json.loads(last['facts']))
        else:
            destination_reset = last is not None
    else:
        if last is None:
            raise InputProblem('destination_required_for_followup', 'venue')
        venue = last['scope']
        venue_inherited = True
        inherited_text = last['context_text']
        inherited_facts = facts_from_json(json.loads(last['facts']))
    facts = {**inherited_facts, **dict(request.facts)}
    apply_operational_fact_limits(facts, request.at)
    resolved = replace(request, scope=venue, facts=facts)
    if inherited_text:
        resolved = with_context(resolved, inherited_text)
    note = {
        'conversation': request.conversation,
        'venue_inherited': venue_inherited,
        'destination_reset': destination_reset,
        'inherited_facts': sorted(name for name in inherited_facts if name not in request.facts),
        'text_inherited': bool(inherited_text),
    }
    context_text = f'{inherited_text} {request.text}'.strip()[-CONTEXT_TEXT_LIMIT:]
    return Resolution(resolved, note, context_text)


def record_turn(con, resolution, principal, receipt):
    request = resolution.request
    if request.conversation is None:
        return
    audience = audience_signature(principal.groups)
    head = con.execute(
        'SELECT COALESCE(MAX(turn), 0) AS turn FROM shuttle_conversation_turns '
        'WHERE conversation=? AND subject=? AND audience=?',
        (request.conversation, principal.subject, audience)).fetchone()['turn']
    con.execute(
        'INSERT INTO shuttle_conversation_turns VALUES (?,?,?,?,?,?,?,?,?)',
        (request.conversation, principal.subject, audience, head + 1, request.scope,
         resolution.context_text, json.dumps(facts_to_json(request.facts), ensure_ascii=False),
         receipt, request.at.isoformat()))
