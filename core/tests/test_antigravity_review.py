"""Independent offline review. Run beside test_antigravity_sessions.py."""
import json
from unittest.mock import Mock
import pytest
from abel_core import guest_hook, ipc, sessions, agents
from abel_core.desk import Desk
from abel_core.desk_store import DeskStore, DeskError
from abel_core.tmux import Pane

A = 'abc12345-1234-4567-89ab-0123456789ab'
B = 'def12345-1234-4567-89ab-0123456789ab'

@pytest.fixture
def local(tmp_path):
    mux = Mock()
    mux.panes.return_value = [Pane('t1', False, None, 'bwrap', True)]
    d = Desk(DeskStore(tmp_path/'desk.db'), mux, Mock(), shell='/bin/sh', kinds=lambda: agents.BUILT_IN)
    folder = tmp_path/'lab'
    folder.mkdir()
    project = d.project_new(str(folder), 'lab')
    d.store.add_agent(project.id, 'agy', 'Antigravity 1', str(folder))
    d.store.launch('t1', 'a'*32)
    d.states.started('t1')
    yield d
    d.close()

def emit(d, event, root=A):
    msg = ipc._parse(json.dumps(dict(type='session', source='antigravity', terminal='t1', launch='a'*32, event=event, id=root)).encode())
    assert isinstance(msg, ipc._SessionEvent)
    assert d.accepts_report(msg.terminal, msg.launch, msg.source)
    return d.report(msg.terminal, msg.source, msg.id, msg.event)

def test_second_root_cannot_leave_composer_ready(local):
    emit(local, 'started')
    emit(local, 'working')
    emit(local, 'done')
    emit(local, 'started', B)
    emit(local, 'working', B)
    assert local.store.terminal('t1').session == A
    local.tmux.typed_outside.return_value = False
    local.tmux.takes_a_block.return_value = True
    local.tmux.enter.return_value = True
    try:
        local.compose_send('t1','Synthetic follow-up for A')
    except DeskError:
        pass
    assert (local.tmux.paste.call_count, local.tmux.enter.call_count) == (0, 0)
    local.tmux.enter.assert_not_called()

@pytest.mark.parametrize('fields', [
    {'terminationReason':'NO_TOOL_CALL'},
    {'fullyIdle': True, 'terminationReason':'USER_CANCELED'},
    {'fullyIdle': True, 'terminationReason':'MAX_TOKEN_BUDGET_EXCEEDED'},
    {'fullyIdle': True, 'terminationReason':'MAX_INVOCATIONS'},
    {'fullyIdle': True, 'terminationReason':'MAX_FORCED_INVOCATIONS'},
    {'fullyIdle': True, 'terminationReason':'UNKNOWN_REASON'},
])
def test_unconfirmed_stop_is_not_normal_completion(local,fields,monkeypatch):
    monkeypatch.setattr(sessions,'WORTH_TELLING_S',0)
    emit(local,'working')
    try:
        event, root = guest_hook.antigravity_event('done',dict(conversationId=A,rootConversationId=A,**fields))
    except ValueError:
        return
    _, notice = emit(local,event,root)
    assert not notice or 'is done' not in notice
    assert local.states.of('t1')[0] != 'done'

def test_regular_lifecycle(local):
    emit(local,'started')
    assert local.states.of('t1')[0]=='starting'
    assert local.store.terminal('t1').session==A
    assert not local.accepts_report('t1','b'*32,'antigravity')
    assert not local.accepts_report('t1','a'*32,'codex')
    emit(local,'working')
    assert local.states.of('t1')[0]=='working'
    emit(local,'done')
    assert local.states.of('t1')[0]=='done'
