#!/usr/bin/env python3
"""PR-reviewed handoff for Codex browser updates. Never writes to remote services."""
import argparse
import datetime as dt
import json
from pathlib import Path
import re

import publications as pubs
import research_profile as prof

ROOT = Path(__file__).resolve().parents[1]


def sources():
    return {'publications': pubs.load_data(), 'profile': prof.load()}


def forms(data):
    result = prof.forms(data['profile'])
    for p in data['publications']['publications']:
        for service in pubs.SERVICES:
            section = p['researchmap']['category'] if service == 'researchmap' else 'work'
            result.append({'key': f'{service}:{section}:{p["id"]}', 'id': p['id'],
                           'service': service, 'section': section,
                           'fields': pubs.desired(p, service), 'review_notes': p.get('review_notes', [])})
    keys = [r['key'] for r in result]
    if len(keys) != len(set(keys)):
        raise ValueError('Duplicate sync keys')
    return result


def seal(request):
    request = {k: v for k, v in request.items() if k != 'plan_hash'}
    return {**request, 'plan_hash': pubs.digest(request)}


def compare(wanted, before):
    # Only explicit known values are managed; missing local metadata is not a deletion.
    changes = pubs.differences(wanted, before)
    for k in list(changes):
        if wanted[k] is None or wanted[k] == {} or wanted[k] == before.get(k):
            del changes[k]
    return changes


def prepare(data, state, policy, source_commit, at=None):
    at = at or dt.datetime.now(dt.timezone.utc)
    if state.get('schema_version') != 1:
        raise ValueError('Unsupported sync state schema')
    operations, blocked, unchanged = [], [], []
    for form in forms(data):
        key = form['key']
        observation = state['observations'].get(key)
        if observation is None:
            blocked.append({**form, 'reason': '現状未確認。本人アカウントで既存項目・登録元・公開範囲を確認してください。'})
            continue
        try:
            age = at - dt.datetime.fromisoformat(observation['observed_at'])
            if age.total_seconds() < 0 or age.days >= policy['observation_max_age_days']:
                raise ValueError('Observation expired')
            if not account(form['service'], data, policy) or not observation.get('evidence') or observation.get('account') != account(form['service'], data, policy):
                raise ValueError('Observation account/evidence missing')
            if observation['status'] not in ('found', 'absent'):
                raise ValueError('Observation is ambiguous')
            if observation['status'] == 'found' and not observation.get('remote_id'):
                raise ValueError('Observed item needs remote_id')
            if observation['status'] == 'absent' and observation.get('before'):
                raise ValueError('Absent item has existing fields')
        except (ValueError, KeyError, TypeError) as exc:
            blocked.append({**form, 'reason': str(exc)})
            continue
        before = observation.get('before', {})
        if form['service'] == 'orcid' and observation['status'] == 'absent' and form['section'] in ('employment', 'funding'):
            address = form['fields'].get('organization_address') or {}
            missing = []
            if not address.get('city') or not address.get('country'):
                missing.append('organization_address.city/country')
            if form['section'] == 'funding' and not form['fields'].get('funding_type'):
                missing.append('funding_type')
            if missing:
                blocked.append({**form, 'reason': 'ORCID新規登録の必須値を共通データで確認: ' + ', '.join(missing)})
                continue
        changes = compare(form['fields'], before)
        if observation.get('read_only') and changes:
            blocked.append({**form, 'reason': '他の組織が登録した項目。登録元で修正する必要があります。'})
            continue
        if observation['status'] == 'found' and not changes:
            unchanged.append(key)
            continue
        operations.append({**form, 'action': 'add' if observation['status'] == 'absent' else 'update',
                           'before': before, 'changes': changes,
                           'remote_id': observation.get('remote_id'),
                           'account': observation['account'], 'observed_at': observation['observed_at'],
                           'observation_evidence': observation['evidence']})
    return seal({'schema_version': 2, 'repository': policy['repository'],
                 'source_commit': source_commit, 'data_hash': pubs.digest(data),
                 'state_hash': pubs.digest(state), 'policy_hash': pubs.digest(policy),
                 'accounts': {s: account(s, data, policy) for s in pubs.SERVICES},
                 'operations': operations, 'blocked': blocked, 'unchanged': unchanged})


def account(service, data, policy):
    return data['publications']['owner']['orcid'] if service == 'orcid' else policy.get('researchmap_profile')


def validate_request(request, data, state, policy):
    if request.get('schema_version') != 2 or request != seal(request):
        raise ValueError('Request integrity check failed')
    for field, value in [('data_hash', data), ('state_hash', state), ('policy_hash', policy)]:
        if request[field] != pubs.digest(value):
            raise ValueError(field + ' changed; create a new approval PR')
    if request['repository'] != policy['repository']:
        raise ValueError('Repository mismatch')
    valid = {f['key']: f for f in forms(data)}
    keys = set()
    for op in request['operations']:
        if op['key'] in keys or op['key'] not in valid or op['action'] not in ('add', 'update'):
            raise ValueError('Invalid/duplicate operation')
        keys.add(op['key'])
        if op['fields'] != valid[op['key']]['fields'] or not op['account']:
            raise ValueError('Operation does not match current canonical data/account')
        observed = state['observations'].get(op['key'], {})
        action = {'found': 'update', 'absent': 'add'}.get(observed.get('status'))
        if (op['action'] != action or op['before'] != observed.get('before', {}) or
                op['remote_id'] != observed.get('remote_id') or
                op['observed_at'] != observed.get('observed_at') or
                op['account'] != account(op['service'], data, policy) or
                op['changes'] != compare(op['fields'], op['before'])):
            raise ValueError('Operation does not match the observed baseline')


def check_reviews(pr, reviews, files, policy):
    if not pr.get('merged') or pr['base']['repo']['full_name'] != policy['repository']:
        raise ValueError('Only a merged request in the configured repository can authorize writes')
    if pr['head']['repo']['full_name'] != policy['repository']:
        raise ValueError('Fork requests cannot authorize writes')
    if pr['base']['ref'] != pr['base']['repo']['default_branch']:
        raise ValueError('Request must target the default branch')
    if pr['user']['login'] not in policy['request_authors'] or not pr['head']['ref'].startswith(policy['branch_prefix']):
        raise ValueError('Not a sync request created by the configured bot')
    if {f['filename'] for f in files} != set(policy['request_files']) or any(f['status'] not in ('added', 'modified') for f in files):
        raise ValueError('Approval PR must contain only the generated request and review')
    # Comments do not cancel an approval; dismissed and changes-requested reviews do.
    latest = {}
    for r in sorted(reviews, key=lambda r: r.get('submitted_at') or ''):
        if r['state'] != 'COMMENTED':
            latest[r['user']['login']] = r
    approved = [r for who, r in latest.items() if who in policy['approvers'] and
                r['state'] == 'APPROVED' and r['commit_id'] == pr['head']['sha'] and
                who != pr['user']['login']]
    if not approved:
        raise ValueError('No current approval by the owner for the exact PR head')
    return {'pull_request': pr['html_url'], 'pull_number': pr['number'],
            'approved_head': pr['head']['sha'], 'merge_commit': pr['merge_commit_sha'],
            'review_url': approved[-1]['html_url'], 'review_id': approved[-1]['id'],
            'approved_by': approved[-1]['user']['login'],
            'approved_at': approved[-1]['submitted_at']}


def handoff(request, proof, data, state, policy):
    validate_request(request, data, state, policy)
    evidence = check_reviews(proof['pull_request'], proof['reviews'], proof['files'], policy)
    # The workflow/desktop fetches this content from the approved immutable head.
    if proof['approved_request'] != request:
        raise ValueError('Local request is not the exact request approved on GitHub')
    valid_until = []
    for op in request['operations']:
        valid_until.append(dt.datetime.fromisoformat(op['observed_at']) + dt.timedelta(days=policy['observation_max_age_days']))
    if valid_until and min(valid_until) <= dt.datetime.now(dt.timezone.utc):
        raise ValueError('Observations expired; refresh and obtain approval on a new plan')
    return {'schema_version': 1, 'plan_hash': request['plan_hash'], 'approval': evidence,
            'status': 'ready' if request['operations'] else 'needs-observation',
            'allowed_origins': policy['allowed_origins'], 'accounts': request['accounts'],
            'operations': request['operations'], 'blocked': request['blocked'],
            'rules': ['Before each save re-read the live account/item and compare the approved before values.',
                      'If metadata/source/visibility has drifted, stop that item and prepare a new approval PR.',
                      'Only listed operations are authorized; never delete or force-merge.',
                      'Use UI only; stop on sign-in, MFA, CAPTCHA, read-only source or missing required fields.',
                      'Verify saved values and remote ID on the live page; report partial failures honestly.']}


def review(request):
    lines = ['# 研究者情報の反映PR', '', 'このPRの最新版を本人がApproveし、マージすると、記載範囲のブラウザ反映を承認します。',
             '追加コミット・別の計画は再承認が必要です。パスワード等は含めません。', '',
             f'計画: `{request["plan_hash"]}`', '',
             f'反映候補 {len(request["operations"])}件 / 現状確認待ち {len(request["blocked"])}件 / 一致 {len(request["unchanged"])}件', '',
             '確認待ちは書き込みの承認対象に含まれません。承認後も現状が変わっていれば反映を止めます。', '']
    for op in request['operations']:
        lines += [f'## {op["key"]}: {op["action"]}', '', f'対象アカウント: `{op["account"]}`', '',
                  '```json', pubs.dump(op['changes']).rstrip(), '```', '']
        lines += ['- 確認: ' + n for n in op.get('review_notes', [])]
    if request['blocked']:
        lines += ['', '## 現状確認待ち（書き込み対象外）', '']
        lines += [f'- `{r["key"]}`: {r["reason"]}' for r in request['blocked']]
    return '\n'.join(lines) + '\n'


def record_result(request, approved, result, state, policy):
    if approved['plan_hash'] != request['plan_hash'] or result['plan_hash'] != request['plan_hash']:
        raise ValueError('Result/approval plan mismatch')
    if approved['operations'] != request['operations'] or not approved.get('approval', {}).get('review_url'):
        raise ValueError('Handoff does not match approved operations')
    operations = {o['key']: o for o in approved['operations']}
    observations = dict(state['observations'])
    seen = set()
    for item in result['items']:
        key = item['key']
        if key not in operations or key in seen or item['status'] not in ('verified', 'failed', 'blocked'):
            raise ValueError('Invalid result item')
        seen.add(key)
        if item['status'] != 'verified':
            continue
        op = operations[key]
        if not item.get('evidence') or not item.get('remote_id') or not item.get('verified_at'):
            raise ValueError('Verified result needs live evidence, remote ID and timestamp')
        if compare(op['fields'], item['after']):
            raise ValueError('Saved values do not match approved values')
        observations[key] = {'status': 'found', 'account': op['account'],
                             'remote_id': item['remote_id'], 'before': item['after'],
                             'observed_at': item['verified_at'], 'evidence': item['evidence']}
    return {'schema_version': 1, 'observations': observations}


def observe(data, state, policy, incoming):
    valid = {f['key']: f for f in forms(data)}
    updated = dict(state['observations'])
    for key, item in incoming['observations'].items():
        if key not in valid or item.get('account') != account(valid[key]['service'], data, policy):
            raise ValueError('Observation key/account mismatch')
        if not item.get('evidence') or not item.get('account') or item['status'] not in ('found', 'absent'):
            raise ValueError('Observation requires live evidence and found/absent status')
        timestamp = dt.datetime.fromisoformat(item['observed_at'])
        if timestamp.tzinfo is None or timestamp > dt.datetime.now(dt.timezone.utc):
            raise ValueError('Observation requires a real timezone-aware timestamp')
        if item['status'] == 'found' and (not item.get('remote_id') or not isinstance(item.get('before'), dict)):
            raise ValueError('Found observation requires remote ID and before fields')
        if item['status'] == 'absent' and (item.get('before') or item.get('remote_id')):
            raise ValueError('Absent observation cannot have existing fields/remote ID')
        updated[key] = item
    return {'schema_version': 1, 'observations': updated}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare')
    p.add_argument('--source-commit', required=True)
    p.add_argument('--out', default='sync/pending')
    p = sub.add_parser('handoff')
    p.add_argument('--proof', required=True)
    p.add_argument('--request', default='sync/pending/request.json')
    p.add_argument('--out', default='build/research-sync-handoff.json')
    p = sub.add_parser('record-result')
    p.add_argument('--request', default='sync/pending/request.json')
    p.add_argument('--handoff', required=True)
    p.add_argument('--result', required=True)
    p.add_argument('--out', default='build/recorded-sync')
    p = sub.add_parser('observe')
    p.add_argument('--input', required=True)
    p.add_argument('--out', default='build/observed-state.json')
    sub.add_parser('validate')
    args = parser.parse_args()
    try:
        data = sources()
        policy = pubs.read(ROOT / '.github/sync/policy.json')
        state = pubs.read(ROOT / 'sync/state.json')
        if args.command == 'prepare':
            request = prepare(data, state, policy, args.source_commit)
            pubs.write(Path(args.out) / 'request.json', pubs.dump(request))
            pubs.write(Path(args.out) / 'review.md', review(request))
            print(f'Plan {request["plan_hash"]}: {len(request["operations"])} operations; {len(request["blocked"])} need observation')
        elif args.command == 'handoff':
            request = pubs.read(args.request)
            value = handoff(request, pubs.read(args.proof), data, state, policy)
            pubs.write(args.out, pubs.dump(value))
            print(value['status'])
        elif args.command == 'record-result':
            request, approved, result = pubs.read(args.request), pubs.read(args.handoff), pubs.read(args.result)
            validate_request(request, data, state, policy)
            new_state = record_result(request, approved, result, state, policy)
            pubs.write(Path(args.out) / 'state.json', pubs.dump(new_state))
            pubs.write(Path(args.out) / 'receipt.json', pubs.dump({'approval': approved['approval'], **result}))
        elif args.command == 'observe':
            pubs.write(args.out, pubs.dump(observe(data, state, policy, pubs.read(args.input))))
        else:
            pubs.generate_site(data['publications'], check=True)
            prof.site(data['profile'], check=True)
            forms(data)
            print('Canonical publications, profile and generated site validated')
    except (ValueError, KeyError, TypeError, StopIteration, OSError) as exc:
        parser.exit(1, f'Error: {exc}\n')


if __name__ == '__main__':
    main()
