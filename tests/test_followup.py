from copy import deepcopy

import pytest

from rampdispatch.transfer_shortlist.contracts import Principal
from rampdispatch.shuttle_revision.contracts import ShiftConflict
from rampdispatch.mobility_brief.contracts import InputProblem
from rampdispatch.mobility_brief.service import parse
from rampdispatch.settings import REQUEST_FIELDS


def turn(payload, label, *, venue='keep', facts=None, text=None, conversation='chat-1'):
    raw = deepcopy(payload)
    raw['request_id'] = label
    raw['conversation'] = conversation
    if venue != 'keep':
        if venue is None:
            raw.pop('venue')
        else:
            raw['venue'] = venue
    if facts is not None:
        raw['facts'] = facts
    if text is not None:
        raw['text'] = text
    return raw


def same_name_notice():
    return {
        'publication': 'same-name-stop-sheet',
        'expected_cursor': 1,
        'changes': [{
            'id': 'shuttle-101', 'kind': 'shuttle', 'op': 'put',
            'body': {
                'label': 'hall-named boarding point connector',
                'text': 'Ramp shuttle boarding at the stop named like the neighboring hall',
                'scope': 'quay-expo',
                'attributes': {
                    'stop': 'separate-branch',
                    'walk_from': {'ferry-gate': 60},
                    'validated_boardings': 12,
                    'departs': '2030-06-05T14:30:00Z',
                    'arrives': '2030-06-05T14:50:00Z',
                    'securement_spaces': 2,
                    'ramp_inspected': True,
                },
                'terms': ['ramp'],
            },
        }],
    }


def test_parse_allows_missing_venue_only_for_followups(payload):
    raw = deepcopy(payload)
    raw.pop('venue')
    with pytest.raises(InputProblem, match='invalid_identifier'):
        parse(raw, REQUEST_FIELDS)
    raw['conversation'] = 'chat-1'
    request = parse(raw, REQUEST_FIELDS)
    assert request.scope is None


def test_followup_inherits_destination_and_checked_facts(desk, payload, principal):
    first = desk.query(turn(payload, 't1', text='ramp'), principal)
    assert first['venue'] == 'quay-expo'
    # 乘客查过主馆后只说「少走一点」：省略目的地，只收紧步行上限
    second = desk.query(turn(payload, 't2', venue=None, text='少走一点',
                             facts={'max_walk': 40}), principal)
    assert second['venue'] == 'quay-expo'
    assert second['action'] == 'propose-ramp-transfer'
    note = second['retrieval']['followup']
    assert note['venue_inherited'] is True
    assert note['destination_reset'] is False
    assert set(note['inherited_facts']) == {'stop', 'wheelchairs', 'connect_by'}
    assert second['accessible_transfers'][0]['evidence']['walk_metres'] == 0


def test_tighter_walk_limit_overrides_the_inherited_value(desk, payload, principal):
    facts = {'stop': 'pier-one', 'max_walk': 175, 'wheelchairs': 2,
             'connect_by': '2030-06-05T15:45:00Z'}
    first = desk.query(turn(payload, 't1', facts=facts), principal)
    assert first['action'] == 'propose-ramp-transfer'
    tightened = desk.query(turn(payload, 't2', venue=None, facts={'max_walk': 40}), principal)
    assert tightened['venue'] == 'quay-expo'
    assert tightened['action'] == 'request-accessible-assistance'
    assert tightened['accessible_transfers'] == []


def test_followup_without_history_still_needs_a_destination(desk, payload, principal):
    with pytest.raises(InputProblem, match='destination_required_for_followup'):
        desk.query(turn(payload, 'lone', venue=None, conversation='fresh-chat'), principal)


def test_stop_named_like_a_hall_is_not_a_destination_change(desk, payload, principal):
    desk.publish(same_name_notice())
    desk.query(turn(payload, 't1'), principal)
    # 候车点与邻馆同名：只换候车点，不改目的地
    moved = desk.query(turn(payload, 't2', venue=None,
                            facts={'stop': 'separate-branch'}), principal)
    assert moved['venue'] == 'quay-expo'
    ids = {row['id'] for row in moved['accessible_transfers']}
    assert ids == {'shuttle-101'}
    assert moved['retrieval']['followup']['venue_inherited'] is True


def test_confirmed_new_hall_excludes_old_hall_shifts(desk, payload, principal):
    desk.query(turn(payload, 't1'), principal)
    facts = {'stop': 'ferry-gate', 'max_walk': 175, 'wheelchairs': 2,
             'connect_by': '2030-06-05T15:45:00Z'}
    switched = desk.query(turn(payload, 't2', venue='separate-branch', facts=facts), principal)
    assert switched['venue'] == 'separate-branch'
    assert {row['id'] for row in switched['accessible_transfers']} == {'shuttle-031'}
    note = switched['retrieval']['followup']
    assert note['destination_reset'] is True
    assert note['inherited_facts'] == []
    # 改馆确认后，省略目的地的补问接续新馆
    follow = desk.query(turn(payload, 't3', venue=None, facts={'max_walk': 100}), principal)
    assert follow['venue'] == 'separate-branch'
    assert {row['id'] for row in follow['accessible_transfers']} == {'shuttle-031'}


def test_destination_change_does_not_carry_old_hall_facts(desk, payload, principal):
    desk.query(turn(payload, 't1'), principal)
    bare = desk.query(turn(payload, 't2', venue='separate-branch', facts={}), principal)
    assert bare['venue'] == 'separate-branch'
    assert bare['accessible_transfers'] == []
    review = bare['retrieval']['intake_review']
    assert review['unresolved_fields'] == ['stop', 'wheelchairs', 'connect_by']


def test_history_is_isolated_between_passengers(desk, payload, principal):
    desk.query(turn(payload, 't1', conversation='shared-chat'), principal)
    stranger = Principal('other-passenger', principal.groups, True)
    raw = turn(payload, 't2', venue=None, conversation='shared-chat')
    raw['subject'] = 'other-passenger'
    with pytest.raises(InputProblem, match='destination_required_for_followup'):
        desk.query(raw, stranger)


def test_history_is_isolated_between_audiences(desk, payload, principal):
    desk.query(turn(payload, 't1', conversation='chat-a'), principal)
    reduced = Principal(principal.subject, frozenset(), True)
    with pytest.raises(InputProblem, match='destination_required_for_followup'):
        desk.query(turn(payload, 't2', venue=None, conversation='chat-a'), reduced)


def test_conversations_do_not_share_context(desk, payload, principal):
    desk.query(turn(payload, 'a1', conversation='chat-a'), principal)
    with pytest.raises(InputProblem, match='destination_required_for_followup'):
        desk.query(turn(payload, 'b1', venue=None, conversation='chat-b'), principal)


def test_retry_returns_original_receipt_after_destination_change(desk, payload, principal):
    desk.query(turn(payload, 't1'), principal)
    follow_raw = turn(payload, 't2', venue=None, facts={'max_walk': 90})
    follow = desk.query(follow_raw, principal)
    assert follow['venue'] == 'quay-expo'
    # 之后乘客确认改去新馆
    desk.query(turn(payload, 't3', venue='separate-branch',
                    facts={'stop': 'ferry-gate', 'max_walk': 175, 'wheelchairs': 2,
                           'connect_by': '2030-06-05T15:45:00Z'}), principal)
    # 原回执仍有效：同一请求重试不改换名单
    retry = desk.query(deepcopy(follow_raw), principal)
    assert retry == follow
    assert retry['receipt'] == follow['receipt']
    assert retry['venue'] == 'quay-expo'


def test_reused_request_id_with_different_payload_conflicts(desk, payload, principal):
    desk.query(turn(payload, 'same-key', conversation='chat-x'), principal)
    changed = turn(payload, 'same-key', conversation='chat-x', text='different text')
    with pytest.raises(ShiftConflict, match='request_id_reused'):
        desk.query(changed, principal)


def test_followup_keeps_signage_recall_from_earlier_text(desk, payload, principal):
    desk.query(turn(payload, 't1', text='ramp'), principal)
    outcome = desk.query(turn(payload, 't2', venue=None, text='少走一点',
                              facts={'max_walk': 90}), principal)
    note = outcome['retrieval']['followup']
    assert note['text_inherited'] is True
    tally = outcome['retrieval']['source_tally']['source_counts']
    assert tally.get('service-signage', 0) >= 1
