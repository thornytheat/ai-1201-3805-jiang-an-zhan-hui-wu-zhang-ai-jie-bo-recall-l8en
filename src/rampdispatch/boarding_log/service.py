import json
from secrets import token_hex
from .contracts import audience_signature, input_signature, same_edition, same_principal, ticket_id
from ..mobility_brief.contracts import InputProblem
from ..shuttle_revision.contracts import ShiftConflict, serialize


LOG_DDL = """
CREATE TABLE IF NOT EXISTS shuttle_receipts (
    ticket TEXT PRIMARY KEY, subject TEXT NOT NULL, scope TEXT NOT NULL,
    audience TEXT NOT NULL, generation INTEGER NOT NULL, cursor INTEGER NOT NULL,
    safety_epoch INTEGER NOT NULL, request_hash TEXT NOT NULL, created TEXT NOT NULL,
    result TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS shuttle_subject_receipts ON shuttle_receipts(scope, subject, cursor, created);
"""

REPLAY_DDL = """
CREATE TABLE IF NOT EXISTS shuttle_replay_index (
    subject TEXT NOT NULL, request_id TEXT NOT NULL,
    request_hash TEXT NOT NULL, ticket TEXT NOT NULL,
    PRIMARY KEY (subject, request_id)
);
"""


def setup(con):
    con.executescript(LOG_DDL)
    con.executescript(REPLAY_DDL)
    con.executescript(OPERATIONS_DDL)
    con.executescript(FOLLOWUP_DDL)



def look_up(con, ticket):
    return con.execute('SELECT * FROM shuttle_receipts WHERE ticket=?', (ticket,)).fetchone()


def replay_decision(con, request, principal, editions, payload):
    """Return the still-valid recorded receipt for a retried request, else None.

    Keyed on (subject, request_id) rather than on the resolved scope, so a retry
    of the same request reproduces the original shortlist even if the
    conversation's destination has since been changed.
    """
    if request.request_id is None:
        return None
    row = con.execute('SELECT ticket FROM shuttle_replay_index WHERE subject=? AND request_id=?',
                      (principal.subject, request.request_id)).fetchone()
    if row is None:
        return None
    existing = look_up(con, row['ticket'])
    if existing is None:
        return None
    view = editions.view(con, request.at, existing['scope'])
    if not same_edition(existing, view):
        return None
    if not same_principal(existing, principal):
        raise ShiftConflict('receipt_identity_conflict', head=view.cursor)
    if existing['request_hash'] != input_signature(payload):
        raise ShiftConflict('request_id_reused', head=view.cursor)
    recorded = json.loads(existing['result'])
    if safety_changed(recorded, view) or potential_expiry(recorded, request.at):
        raise ShiftConflict('request_receipt_expired', head=view.cursor)
    return recorded


def check_replay(con, request, principal, view, payload):
    identity = ticket_id(request, principal, view) if request.request_id is not None else token_hex(14)
    existing = look_up(con, identity)
    if existing is None:
        return identity, None
    if not same_principal(existing, principal) or not same_edition(existing, view):
        raise ShiftConflict('receipt_identity_conflict', head=view.cursor)
    if existing['request_hash'] != input_signature(payload):
        raise ShiftConflict('request_id_reused', head=view.cursor)
    recorded = json.loads(existing['result'])
    if safety_changed(recorded, view) or potential_expiry(recorded, request.at):
        raise ShiftConflict('request_receipt_expired', head=view.cursor)
    return identity, recorded


def file_receipt(con, evidence, request, principal, view, payload, ticket):
    result = dict(evidence, receipt=ticket)
    con.execute('INSERT INTO shuttle_receipts VALUES (?,?,?,?,?,?,?,?,?,?)',
                (ticket, principal.subject, request.scope, audience_signature(principal.groups),
                 view.generation, view.cursor, view.safety_epoch, input_signature(payload),
                 request.at.isoformat(), serialize(result)))
    if request.request_id is not None:
        con.execute('INSERT INTO shuttle_replay_index VALUES (?,?,?,?) '
                    'ON CONFLICT(subject, request_id) DO UPDATE SET '
                    'request_hash=excluded.request_hash, ticket=excluded.ticket',
                    (principal.subject, request.request_id, input_signature(payload), ticket))
    store_duty_projection(con, ticket, result)
    return result


def open_receipt(con, ticket, principal, view):
    stored = look_up(con, ticket)
    if stored is not None and same_principal(stored, principal) and same_edition(stored, view):
        saved = json.loads(stored['result'])
        if not safety_changed(saved, view):
            return saved
    return None


def summarize(con, principal, scope, view):
    counters = {}
    for row in con.execute('SELECT result FROM shuttle_receipts WHERE scope=? AND subject=? AND audience=? AND cursor=? LIMIT 500',
                           (scope, principal.subject, audience_signature(principal.groups), view.cursor)):
        action = json.loads(row['result'])['action']
        counters[action] = counters.get(action, 0) + 1
    return {'counts': counters, 'cursor': view.cursor, 'generation': view.generation,
            'duty_readings': duty_readings(con, scope, principal, view.cursor),
            'recent_handovers': handover_history(con, principal, scope, view.cursor)}


OPERATIONS_DDL = """
CREATE TABLE IF NOT EXISTS shuttle_duty_projection (
    receipt TEXT NOT NULL REFERENCES shuttle_receipts(ticket) ON DELETE CASCADE,
    choice_id TEXT NOT NULL, choice_position INTEGER NOT NULL,
    label TEXT NOT NULL, source TEXT, operational_value REAL,
    wheelchair_tie_downs REAL,
    connector_departure TEXT,
    transfer_arrival TEXT,
    PRIMARY KEY(receipt, choice_id)
);
"""


def operational_evidence(item):
    source = item['evidence']
    wheelchair_tie_downs = source.get('wheelchairs')
    connector_departure = source.get('departs')
    transfer_arrival = source.get('arrives')
    return (
        wheelchair_tie_downs,
        connector_departure,
        transfer_arrival,
    )


def store_duty_projection(con, ticket, outcome):
    for position, choice in enumerate(outcome['accessible_transfers'], start=1):
        detail = operational_evidence(choice)
        con.execute(
            'INSERT INTO shuttle_duty_projection VALUES (?,?,?,?,?,?,?,?,?)',
            (ticket, choice['id'], position, choice['label'], choice['source'], choice['value'], *detail),
        )


def duty_readings(con, scope, principal, cursor):
    return dict(con.execute("""
        SELECT COUNT(*) AS offered_choices,
            SUM(wheelchair_tie_downs) AS wheelchair_tie_downs,
            MIN(connector_departure) AS first_connector_departure,
            MAX(connector_departure) AS last_connector_departure,
            MIN(transfer_arrival) AS first_transfer_arrival,
            MAX(transfer_arrival) AS last_transfer_arrival
        FROM shuttle_duty_projection offer
        JOIN shuttle_receipts review ON review.ticket=offer.receipt
        WHERE review.scope=? AND review.subject=? AND review.audience=? AND review.cursor=?
        """, (scope, principal.subject, audience_signature(principal.groups), cursor)).fetchone())


from ..mobility_brief.contracts import key


FOLLOWUP_DDL = """
CREATE TABLE IF NOT EXISTS shuttle_duty_acceptance (
    origin TEXT NOT NULL REFERENCES shuttle_receipts(ticket),
    shuttle_choice TEXT NOT NULL, operator_subject TEXT NOT NULL,
    checked_at TEXT NOT NULL, boarding_instruction TEXT NOT NULL,
    PRIMARY KEY(origin, shuttle_choice)
);
CREATE INDEX IF NOT EXISTS shuttle_handover_clock ON shuttle_duty_acceptance(checked_at);
"""


def register_handover(con, receipt, choice, scope, view, principal, moment):
    key(choice, 'shuttle_choice')
    source = open_receipt(con, receipt, principal, view)
    if source is None or source['venue'] != scope:
        raise InputProblem('unknown_or_invalidated_receipt', 'receipt')
    limit = source['decision_window']['valid_by_choice'].get(choice)
    if limit is not None and not source['as_of'] <= moment.isoformat() < limit:
        raise InputProblem('handover_outside_current_proof_window', 'choice')
    if choice in view.masked:
        raise ShiftConflict('shuttle_choice_on_operational_hold', head=view.cursor)
    candidates = [entry for entry in source['accessible_transfers'] if entry['id'] == choice]
    if len(candidates) != 1:
        raise InputProblem('not_on_shuttle_decision', 'choice')
    evidence = candidates[0]['evidence']
    if 'boarding_instruction' not in evidence:
        raise InputProblem('missing_boarding_instruction', 'evidence')
    marker = serialize(evidence['boarding_instruction'])
    sql = ('INSERT OR IGNORE INTO shuttle_duty_acceptance '
           '(origin,shuttle_choice,operator_subject,checked_at,boarding_instruction) VALUES (?,?,?,?,?)')
    status = con.execute(sql, (receipt, choice, principal.subject, moment.isoformat(), marker))
    recorded = con.execute('SELECT * FROM shuttle_duty_acceptance WHERE origin=? AND shuttle_choice=?',
                           (receipt, choice)).fetchone()
    return {'receipt': receipt, 'shuttle_choice': choice, 'action': 'confirm-boarding', 'label': '接驳登车交接',
             'first_checked_at': recorded['checked_at'], 'changed':status.rowcount == 1,
             'boarding_instruction':json.loads(recorded['boarding_instruction']), 'cursor':view.cursor}


def handover_history(con, principal, scope, cursor):
    query = """SELECT h.shuttle_choice, h.checked_at, h.boarding_instruction
        FROM shuttle_duty_acceptance h JOIN shuttle_receipts r ON r.ticket=h.origin
        WHERE r.scope=? AND r.subject=? AND r.audience=? AND r.cursor=?
        ORDER BY h.checked_at DESC, h.shuttle_choice LIMIT 40"""
    values = con.execute(query, (scope, principal.subject, audience_signature(principal.groups), cursor))
    return [dict(row) | {'boarding_instruction':json.loads(row['boarding_instruction'])} for row in values]



def safety_changed(result, view):
    return any(choice['id'] in view.masked for choice in result.get('accessible_transfers', ()))


def potential_expiry(result, at):
    deadline = result.get('decision_window', {}).get('earliest_recheck_at')
    return deadline is not None and at.isoformat() >= deadline
