"""One-request stdio bridge. Run with Python -I; only bundled scripts enter sys.path."""
import hashlib
import json
import os
from pathlib import Path
import sys

SCRIPTS = Path(__file__).resolve().parents[2] / 'modules' / 'spec' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import detect_changes as D
import db_adapter
import judge_status as J
import pi_collect
import query as Q
import symbols


def fingerprint(spec):
    digest = hashlib.sha256()
    for base, dirs, files in os.walk(spec):
        dirs.sort()
        for name in sorted(files):
            relative = os.path.relpath(os.path.join(base, name), spec).replace('\\', '/')
            path = D.safe_path(spec, relative)
            encoded = relative.encode()
            digest.update(len(encoded).to_bytes(8, 'big'))
            digest.update(encoded)
            with open(path, 'rb') as source:
                content = source.read()
                digest.update(len(content).to_bytes(8, 'big'))
                digest.update(content)
    return digest.hexdigest()


def session_events(request):
    path = request.get('sessionFile')
    if not path:
        raise ValueError('Spec evidence needs a persisted pi session file')
    events = pi_collect.collect_pi(path, request['activeIds'])
    if events[0]['session_id'] != request['sessionId']:
        raise ValueError('Session identity mismatch')
    if os.path.realpath(events[0]['cwd']) != request['cwd']:
        raise ValueError('Session/project mismatch')
    return events


def assert_material(material, events):
    index = D.index_events(events)
    for turn in material['turns']:
        for message in turn['user_messages']:
            event = index.get((message['session_id'], message['seq']))
            if not event or event['kind'] != 'user_message' or event['text'] != message['text']:
                raise ValueError('Material is no longer on the active branch; collect it again')


def initialize_spec(spec):
    config = D.safe_path(spec, '_config.json')
    if os.path.isfile(config):
        return
    with D.project_lock(spec):
        os.makedirs(spec, exist_ok=True)
        config = D.safe_path(spec, '_config.json')
        try:
            with open(config, 'x', encoding='utf-8') as target:
                target.write('{\n  "test_commands": []\n}\n')
        except FileExistsError:
            if not os.path.isfile(config):
                raise


def main(request):
    cwd = os.path.realpath(request['cwd'])
    if cwd != request['cwd']:
        raise ValueError('Project root must be canonical')
    spec = D.safe_path(cwd, 'spec')
    # Validate every data file before upstream readers can follow symlinks.
    spec_files = D.spec_files(spec)
    op = request['op']
    if op == 'init':
        initialize_spec(spec)
        return {'ready': True}
    if op == 'query':
        result = Q.search(spec, request.get('instruction', ''), request.get('files', []))
        try:
            decisions, note = db_adapter.past_decisions(request.get('instruction', ''), request.get('files', [])), None
        except (db_adapter.HistoryError, FileNotFoundError) as error:
            # history is optional: the Spec query still answers, and says the decisions were not looked up
            decisions, note = None, f'과거 결정 조회 생략: {error}'
        markdown = Q.render(result, decisions) + (f'\n\n{note}' if note else '')
        return {'result': result, 'decisions': decisions, 'decisionsError': note, 'markdown': markdown}
    if op == 'status' and not spec_files:
        return {'markdown': 'No specs: no Spec Markdown files.', 'summary': {}}
    if op == 'surface':
        path = D.safe_path(cwd, request['file'])
        if not path.endswith(('.py', '.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.mts', '.cts')):
            raise ValueError('Public surface supports Python/JavaScript/TypeScript only; Java is unsupported')
        return {'surface': symbols.surface(path, cwd)}
    events = session_events(request)
    key = hashlib.sha256(request['sessionId'].encode()).hexdigest()[:24]
    work = D.safe_path(cwd, '.spec_work/' + key)
    if op == 'material':
        initialize_spec(spec)
        material = D.build_material(events, spec)
        os.makedirs(work, exist_ok=True)
        for name, value in [('material.json', material), ('events.jsonl', events)]:
            with open(D.safe_path(work, name), 'w', encoding='utf-8') as target:
                if name.endswith('.jsonl'):
                    target.write(''.join(json.dumps(event, ensure_ascii=False) + '\n' for event in value))
                else:
                    json.dump(value, target, ensure_ascii=False, indent=2)
        return {'material': material, 'workDir': work}
    if op in ('verify', 'apply', 'mark'):
        assert_material(request['material'], events)
    if op == 'verify':
        proposals = request['proposals']
        report = D.verify(events, spec, proposals)
        os.makedirs(work, exist_ok=True)
        with open(D.safe_path(work, 'proposals.json'), 'w', encoding='utf-8') as target:
            json.dump({'proposals': proposals}, target, ensure_ascii=False, indent=2)
        return {'report': report, 'fingerprint': fingerprint(spec)}
    if op == 'apply':
        # One OS lock spans the final review check, read/modify/write and log.
        with D.project_lock(spec):
            if fingerprint(spec) != request['fingerprint']:
                raise ValueError('Spec changed after review; verify and approve again')
            indices = request['indices']
            proposals = request['proposals']
            if not indices or any(type(i) is not int or i < 0 or i >= len(proposals) for i in indices):
                raise ValueError('Exact valid approval indices are required')
            report = D.verify(events, spec, proposals)
            if any(not report['results'][i]['ok'] for i in indices):
                raise ValueError('Selected proposal failed original engine verification')
            # Full immutable proposal snapshot, never reread a mutable proposal file.
            done = D._apply_locked(events, spec, proposals, set(indices), 'pi-ui-human')
            return {'decisions': done, 'fingerprint': fingerprint(spec)}
    if op == 'mark':
        D.mark_processed(spec, request['material'])
        return {'marked': True}
    if op == 'status':
        with D.project_lock(spec):
            config_path = D.safe_path(spec, '_config.json')
            config = json.loads(Path(config_path).read_text()) if os.path.exists(config_path) else {}
            report = J.judge(events, spec, cwd, request.get('complaints'), config.get('test_commands', []))
            with open(D.safe_path(spec, J.STATUS_FILE), 'w', encoding='utf-8') as target:
                json.dump(report, target, ensure_ascii=False, indent=2)
            return {'report': report, 'markdown': J.markdown(report)}
    raise ValueError('Unsupported Spec operation: ' + op)


if __name__ == '__main__':
    try:
        print(json.dumps({'ok': True, 'result': main(json.load(sys.stdin))}, ensure_ascii=False))
    except Exception as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False))
        sys.exit(1)
