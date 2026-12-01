"""Integration evidence/safety regressions; no pi service or model is needed."""
import hashlib
import json
from pathlib import Path
import runpy
import select
import subprocess
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import collect as C
import detect_changes as D
import judge_status as J
from pi_collect import collect_pi


def session(tmp_path, messages):
    records = [{'type': 'session', 'id': 'pi-session', 'cwd': str(tmp_path), 'timestamp': '2026-01-01T00:00:00Z', 'version': 3}]
    parent = None
    for i, original in enumerate(messages):
        message = {**original, 'timestamp': i + 1}
        if message.get('role') == 'user':
            text = message['content'][0]['text']
            marker = {'type': 'custom', 'id': f'd{i}', 'parentId': parent, 'customType': 'spec-input-delivery',
                      'data': {'sessionId': 'pi-session', 'text': text, 'sha256': hashlib.sha256(text.encode()).hexdigest(),
                               'source': 'interactive', 'messageTimestamp': i + 1, 'evidence': True}}
            records.append(marker)
            parent = marker['id']
        entry = {'type': 'message', 'id': f'e{i}', 'parentId': parent, 'timestamp': f'2026-01-01T00:00:{i:02d}Z', 'message': message}
        records.append(entry)
        parent = entry['id']
    path = tmp_path / 'session.jsonl'
    path.write_text(''.join(json.dumps(r) + '\n' for r in records))
    return path, records


def user(text='Make the button blue please'):
    return {'role': 'user', 'content': [{'type': 'text', 'text': text}]}


def tool(name, arguments, call_id='call'):
    return {'role': 'assistant', 'content': [{'type': 'toolCall', 'id': call_id, 'name': name, 'arguments': arguments}]}


def result(text='', **fields):
    return {'role': 'toolResult', 'toolCallId': 'call', 'toolName': 'bash', 'content': [{'type': 'text', 'text': text}], **fields}


def proposal(seq=2, **fields):
    return {'op': 'add', 'spec_file': 'button.md', 'section': '3. 동작', 'new_text': '- Button is blue.',
            'frontmatter': {'name': 'Button', 'targets': ['button.py']},
            'evidence': [{'session_id': 'pi-session', 'seq': seq, 'quote': 'button blue please'}], **fields}


@pytest.mark.parametrize('message,ok,code', [
    (result('3 passed', isError=False), True, 0),
    (result('3 failed\nCommand exited with code 2', isError=False), False, 2),
    (result('3 failed', isError=True), False, 1),
    (result('Command aborted', isError=False), False, 1),
    (result('ok', details={'exitCode': 7}), False, 7),
])
def test_bash_uses_real_completion_not_assistant_claims(tmp_path, message, ok, code):
    path, records = session(tmp_path, [user(), tool('bash', {'command': 'pytest -q'}), message,
                                     {'role': 'assistant', 'content': [{'type': 'text', 'text': 'All tests passed!'}]}])
    rows = C.collect(str(path))
    command = next(r for r in rows if r['kind'] == 'command_run')
    assert (command['ok'], command['exit_code']) == (ok, code)
    source = records[command['seq']]['message']
    assert source['role'] == 'toolResult'
    assert source['toolCallId'] == message['toolCallId']
    assert rows[-1]['final']


@pytest.mark.parametrize('failed', [False, True])
def test_only_completed_edit_results_can_be_implementation(tmp_path, failed):
    path, _ = session(tmp_path, [user(), tool('edit', {'path': str(tmp_path / 'button.py'), 'oldText': 'red', 'newText': 'blue'}), result('edit failed' if failed else 'Successfully replaced text', isError=failed)])
    events = collect_pi(str(path))
    change = next(e for e in events if e['kind'] == 'file_change')
    assert change['file'] == 'button.py'
    assert change['status'] == ('error' if failed else 'applied')
    spec = str(tmp_path / 'spec')
    D.apply(events, spec, [proposal()], {0}, 'test-human')
    report = J.judge(events, spec)
    assert report['items'][0]['status'] == ('planned' if failed else 'implemented')


def test_attempted_write_without_result_is_not_a_change(tmp_path):
    path, _ = session(tmp_path, [user(), tool('write', {'path': 'button.py', 'content': 'blue'})])
    assert not any(e['kind'] == 'file_change' for e in collect_pi(str(path)))


def test_custom_followup_reminder_and_compaction_are_not_user_evidence(tmp_path):
    path, records = session(tmp_path, [user(), {'role': 'custom', 'customType': 'handoff-reminder', 'content': 'Make everything red'}, user('Synthetic follow up requirement')])
    delivery = next(record for record in records if record.get('id') == 'd2')
    delivery['data'].update(source='extension', evidence=False)
    records.append({'type': 'compaction', 'id': 'summary', 'parentId': 'e2', 'timestamp': '2026-01-01T00:00:03Z', 'summary': 'User wants red'})
    path.write_text(''.join(json.dumps(r) + '\n' for r in records))
    users = [e for e in collect_pi(str(path)) if e['kind'] == 'user_message']
    assert [e['text'] for e in users] == ['Make the button blue please']
    seq = next(i for i, record in enumerate(records) if record.get('id') == 'e2')
    assert not D.verify(collect_pi(str(path)), str(tmp_path / 'spec'), [proposal(
        seq=seq, evidence=[{'session_id': 'pi-session', 'seq': seq, 'quote': 'Synthetic follow up requirement'}])])['results'][0]['ok']


def test_active_branch_excludes_abandoned_requirements_and_edits(tmp_path):
    path, records = session(tmp_path, [user(), user('Abandoned requirement'), tool('write', {'path': 'button.py', 'content': 'wrong'}), result('saved')])
    marker = {'type': 'custom', 'id': 'active-delivery', 'parentId': 'e0', 'customType': 'spec-input-delivery',
              'data': {'sessionId': 'pi-session', 'text': 'Active branch requirement',
                       'sha256': hashlib.sha256(b'Active branch requirement').hexdigest(), 'messageTimestamp': 99,
                       'source': 'interactive', 'evidence': True}}
    records.extend([marker, {'type': 'message', 'id': 'active', 'parentId': marker['id'],
                            'timestamp': '2026-01-01T00:00:09Z', 'message': {**user('Active branch requirement'), 'timestamp': 99}}])
    path.write_text(''.join(json.dumps(r) + '\n' for r in records))
    rows = collect_pi(str(path), ['d0', 'e0', 'active-delivery', 'active'])
    assert [e['text'] for e in rows if e['kind'] == 'user_message'] == ['Make the button blue please', 'Active branch requirement']
    assert not any(e['kind'] == 'file_change' for e in rows)
    assert [e['seq'] for e in rows if e['kind'] == 'user_message'] == [2, len(records) - 1]
    with pytest.raises(ValueError, match='single ancestry'):
        collect_pi(str(path), ['d0', 'e0', 'e2'])
    assert collect_pi(str(path), []) == rows[:1]


@pytest.mark.parametrize('escape', ['../spec-sibling/escape.md', '/tmp/escape.md', '..\\escape.md'])
def test_detector_rejects_prefix_sibling_and_absolute_escapes(tmp_path, escape):
    path, _ = session(tmp_path, [user()])
    check = D.verify(collect_pi(str(path)), str(tmp_path / 'spec'), [proposal(spec_file=escape)])
    assert not check['results'][0]['ok']


def test_detector_rejects_symlink_target_directory_and_log(tmp_path):
    path, _ = session(tmp_path, [user()])
    events = collect_pi(str(path))
    spec = tmp_path / 'spec'
    spec.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (spec / 'linked').symlink_to(outside, target_is_directory=True)
    assert not D.verify(events, str(spec), [proposal(spec_file='linked/escape.md')])['results'][0]['ok']
    (spec / 'linked').unlink()
    log = outside / 'log'
    log.write_text('untouched')
    (spec / '_log.jsonl').symlink_to(log)
    with pytest.raises(ValueError, match='Symlink'):
        D.apply(events, str(spec), [proposal()], {0}, 'human')
    assert log.read_text() == 'untouched'


def test_cancelled_pipeline_cannot_be_verified_from_partial_pass_output(tmp_path):
    path, _ = session(tmp_path, [user(), tool('bash', {'command': 'pytest -q | tail -20'}),
                               result('3 passed\nCommand aborted', isError=True)])
    command = next(e for e in collect_pi(str(path)) if e['kind'] == 'command_run')
    assert command['cancelled']
    assert J.test_outcome(command, [])[0] is False


def test_legacy_source_only_provenance_is_not_original_input_evidence(tmp_path):
    path, records = session(tmp_path, [user()])
    marker = records[1]
    marker.update(customType='spec-input-source', data={'source': 'interactive'})
    path.write_text(''.join(json.dumps(r) + '\n' for r in records))
    events = collect_pi(str(path))
    assert not any(event['kind'] == 'user_message' for event in events)
    assert 'plain text' in D.build_material(events, str(tmp_path / 'spec'))['provenance_notes'][0]['reason']


@pytest.mark.parametrize('field,value', [
    ('text', 'expanded invented requirement'), ('sha256', 'forged'), ('messageTimestamp', 999),
    ('sessionId', 'other-session'), ('source', 'extension'), ('evidence', False),
])
def test_delivery_binding_validates_original_text_hash_timestamp_session_and_source(tmp_path, field, value):
    path, records = session(tmp_path, [user()])
    records[1]['data'][field] = value
    path.write_text(''.join(json.dumps(record) + '\n' for record in records))
    events = collect_pi(str(path))
    assert not any(event['kind'] == 'user_message' for event in events)
    assert not D.verify(events, str(tmp_path / 'spec'), [proposal()])['results'][0]['ok']
    assert events[0]['evidence_notes']


def test_untracked_or_replayed_user_messages_cannot_reuse_delivery_binding(tmp_path):
    path, records = session(tmp_path, [user()])
    replay = {**records[-1], 'id': 'replay', 'parentId': 'e0'}
    records.append(replay)
    path.write_text(''.join(json.dumps(record) + '\n' for record in records))
    events = collect_pi(str(path))
    assert len([event for event in events if event['kind'] == 'user_message']) == 1
    assert events[0]['evidence_notes'][0]['seq'] == 3
    # Removing the only binding makes even the original plain user untracked.
    records[2]['parentId'] = None
    path.write_text(''.join(json.dumps(record) + '\n' for record in [records[0], *records[2:]]))
    assert not any(event['kind'] == 'user_message' for event in collect_pi(str(path)))


def test_delivery_binding_on_abandoned_branch_cannot_authorize_same_text_on_active_branch(tmp_path):
    path, records = session(tmp_path, [user()])
    records.append({**records[-1], 'id': 'other-user', 'parentId': None})
    path.write_text(''.join(json.dumps(record) + '\n' for record in records))
    events = collect_pi(str(path), ['other-user'])
    assert not any(event['kind'] == 'user_message' for event in events)


BRIDGE = Path(__file__).resolve().parents[3] / 'extension' / 'spec' / 'bridge.py'
BRIDGE_WORKER = """
import json, runpy, sys
bridge = runpy.run_path(sys.argv[1])
print('READY', flush=True)
try:
    result = {'ok': True, 'result': bridge['main'](json.loads(sys.argv[2]))}
except Exception as error:
    result = {'ok': False, 'error': str(error)}
print(json.dumps(result), flush=True)
"""


@pytest.mark.parametrize('operation', ['apply', 'mark', 'status'])
def test_bridge_writers_wait_for_the_same_real_project_os_lock(tmp_path, operation):
    path, records = session(tmp_path, [user()])
    spec = tmp_path / 'spec'
    spec.mkdir()
    bridge = runpy.run_path(str(BRIDGE))
    material = D.build_material(collect_pi(str(path)), str(spec))
    request = {'op': operation, 'cwd': os.path.realpath(tmp_path), 'sessionFile': str(path),
               'sessionId': 'pi-session', 'activeIds': [record['id'] for record in records[1:]],
               'material': material, 'proposals': [proposal()], 'indices': [0],
               'fingerprint': bridge['fingerprint'](str(spec))}
    process = None
    try:
        with D.project_lock(str(spec)):
            process = subprocess.Popen([sys.executable, '-I', '-c', BRIDGE_WORKER, str(BRIDGE), json.dumps(request)],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            assert process.stdout.readline().strip() == 'READY'
            assert not select.select([process.stdout], [], [], 0.15)[0]
            assert process.poll() is None
            assert list(spec.iterdir()) == []
        output, error = process.communicate(timeout=5)
        assert process.returncode == 0, error
        response = json.loads(output)
        assert response['ok'], response
        expected_file = {'apply': 'button.md', 'mark': D.LOG, 'status': J.STATUS_FILE}[operation]
        assert (spec / expected_file).exists()
    finally:
        if process and process.poll() is None:
            process.kill()
            process.communicate()


def test_concurrent_process_approvals_recheck_fingerprint_inside_lock(tmp_path):
    path, records = session(tmp_path, [user()])
    spec = tmp_path / 'spec'
    bridge = runpy.run_path(str(BRIDGE))
    material = D.build_material(collect_pi(str(path)), str(spec))
    base = {'op': 'apply', 'cwd': os.path.realpath(tmp_path), 'sessionFile': str(path), 'sessionId': 'pi-session',
            'activeIds': [record['id'] for record in records[1:]], 'material': material,
            'indices': [0], 'fingerprint': bridge['fingerprint'](str(spec))}
    processes = []
    try:
        with D.project_lock(str(spec)):
            for text in ('- First independently reviewed change.', '- Second independently reviewed change.'):
                request = {**base, 'proposals': [proposal(new_text=text)]}
                process = subprocess.Popen([sys.executable, '-I', '-c', BRIDGE_WORKER, str(BRIDGE), json.dumps(request)],
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                processes.append(process)
                assert process.stdout.readline().strip() == 'READY'
            assert all(process.poll() is None for process in processes)
        responses = []
        for process in processes:
            output, error = process.communicate(timeout=5)
            assert process.returncode == 0, error
            responses.append(json.loads(output))
        assert sum(response['ok'] for response in responses) == 1
        rejected = next(response for response in responses if not response['ok'])
        assert 'changed after review' in rejected['error']
        log = [json.loads(line) for line in (spec / D.LOG).read_text().splitlines()]
        assert len([record for record in log if record.get('decision') == 'approved']) == 1
        content = (spec / 'button.md').read_text()
        assert ('First independently' in content) != ('Second independently' in content)
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.communicate()
