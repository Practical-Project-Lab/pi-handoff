"""pi v3 JSONL -> canonical Spec evidence, restricted to the active ancestry."""
import hashlib
import json
import os
import re

from collect import mask, relpath, result_text, tail, mark_final, nlines


def active_entries(records, active_ids=None):
    indexed = {r['id']: (i, r) for i, r in enumerate(records) if r.get('id') and r.get('type') != 'session'}
    if active_ids is None:
        leaf = next((r['id'] for r in reversed(records) if r.get('id') in indexed), None)
        active_ids, seen = [], set()
        while leaf is not None:
            if leaf in seen or leaf not in indexed:
                raise ValueError('Invalid pi session ancestry')
            seen.add(leaf)
            active_ids.append(leaf)
            leaf = indexed[leaf][1].get('parentId')
        active_ids.reverse()
    out, parent = [], None
    for entry_id in active_ids:
        if entry_id not in indexed:
            raise ValueError('Active pi entry is missing from the session file')
        seq, entry = indexed[entry_id]
        if entry.get('parentId') != parent:
            raise ValueError('Active pi entries are not a single ancestry')
        out.append((seq, entry))
        parent = entry_id
    return out


def command_result(message):
    text = result_text(message.get('content'))
    details = message.get('details') or {}
    code = details.get('exitCode', details.get('exit_code'))
    failure = re.search(r'Command exited with code\s+(-?\d+)\s*$', text)
    cancelled = bool(details.get('cancelled')) or bool(re.search(r'Command (?:aborted|cancelled)\s*$', text, re.I))
    if failure:
        code = int(failure.group(1))
    if message.get('isError') or cancelled:
        return code if code not in (None, 0) else 1, False, text
    if code is not None:
        return code, code == 0, text
    # pi's bash tool resolves only on successful exit, and throws on failure.
    # A persisted toolResult without isError is the authoritative completion.
    return 0, True, text


def collect_pi(path, active_ids=None):
    with open(path, encoding='utf-8') as source:
        records = [json.loads(line) for line in source if line.strip()]
    header = next((r for r in records if r.get('type') == 'session'), None)
    if not header:
        raise ValueError('Missing pi session header')
    sid, cwd = header['id'], header['cwd']
    rows = [{'kind': 'session', 'session_id': sid, 'agent': 'pi', 'cwd': cwd,
             'started_at': header.get('timestamp'), 'source': os.path.abspath(path)}]
    branch = active_entries(records, active_ids)
    deliveries = {}
    for seq, entry in branch:
        if entry.get('type') == 'custom' and entry.get('customType') == 'spec-input-delivery':
            data = entry.get('data') or {}
            timestamp = data.get('messageTimestamp')
            if data.get('sessionId') == sid and timestamp is not None:
                deliveries.setdefault(timestamp, []).append((seq, data))
    pending, turn, used_bindings = {}, 0, set()
    for seq, entry in branch:
        if entry.get('type') != 'message':
            continue
        msg = entry.get('message') or {}
        role = msg.get('role')
        base = {'session_id': sid, 'turn': turn, 'seq': seq, 'ts': entry.get('timestamp')}
        if role == 'user':
            content = msg.get('content')
            text = content if isinstance(content, str) else '\n'.join(
                block.get('text', '') for block in content or [] if block.get('type') == 'text')
            text_hash = hashlib.sha256(text.encode()).hexdigest()
            bindings = [(position, data) for position, data in deliveries.get(msg.get('timestamp'), [])
                        if position < seq and position not in used_bindings and data.get('text') == text
                        and data.get('sha256') == text_hash]
            trusted = (len(bindings) == 1 and bindings[0][1].get('evidence') is True
                       and bindings[0][1].get('source') in ('interactive', 'rpc'))
            used_bindings.update(position for position, _ in bindings)
            synthetic = bool(msg.get('synthetic')) or msg.get('source') == 'extension'
            if not trusted or synthetic or not text.strip() or text.startswith(('<system-reminder>', 'The conversation history before this point was compacted')):
                rows[0].setdefault('evidence_notes', []).append({
                    'seq': seq, 'reason': 'Not evidence: unbound, expanded, synthetic or ambiguous delivery; restate requirements directly in plain text.'})
                continue
            turn += 1
            rows.append({'kind': 'user_message', **base, 'turn': turn, 'text': mask(text)})
        elif role == 'assistant' and turn:
            for block in msg.get('content') or []:
                if block.get('type') == 'toolCall':
                    pending[block['id']] = (block.get('name'), block.get('arguments') or {}, base.copy())
                elif block.get('type') == 'text' and block.get('text', '').strip():
                    rows.append({'kind': 'agent_message', **base, 'text': mask(block['text']), 'final': False})
        elif role == 'toolResult' and msg.get('toolCallId') in pending:
            name, args, call_base = pending.pop(msg['toolCallId'])
            code, ok, output = command_result(msg)
            # Completion time, not tool-call time, orders implementation/test evidence.
            call_base.update(seq=seq, ts=entry.get('timestamp'))
            if name == 'bash':
                rows.append({'kind': 'command_run', **call_base, 'cmd': mask(args.get('command', '')),
                             'exit_code': code, 'ok': ok, 'out_tail': mask(tail(output)),
                             'cancelled': bool((msg.get('details') or {}).get('cancelled')) or bool(re.search(r'Command (?:aborted|cancelled)\s*$', output, re.I))})
            elif name in ('edit', 'write') and args.get('path'):
                ranges = [[1, max(1, nlines(args.get('content', '')))]] if name == 'write' else []
                diff = (msg.get('details') or {}).get('diff', '')
                if name == 'edit':
                    changed = [int(n) for n in re.findall(r'^\+\s*(\d+)\s', diff, re.M)]
                    ranges = [[n, n] for n in changed]
                rows.append({'kind': 'file_change', **call_base, 'file': relpath(args['path'], cwd),
                             'op': 'update', 'status': 'applied' if ok else 'error', 'ranges': ranges})
        elif role == 'bashExecution' and turn:
            code = msg.get('exitCode')
            rows.append({'kind': 'command_run', **base, 'cmd': mask(msg.get('command', '')),
                         'exit_code': code, 'ok': code == 0 and not msg.get('cancelled'),
                         'out_tail': mask(tail(msg.get('output', ''))), 'cancelled': bool(msg.get('cancelled'))})
    return mark_final(rows)
