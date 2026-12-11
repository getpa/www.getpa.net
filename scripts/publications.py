#!/usr/bin/env python3
"""Canonical publications, site generation, and reviewed external export bundles.

Python 3.9+, standard library only. No external writes or credential storage.
"""
import argparse
import csv
import datetime as dt
import hashlib
import html
import io
import json
from pathlib import Path
import re
import sys
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data/publications.json'
SERVICES = ('researchmap', 'orcid')
TYPES = {'journal-article': 'article', 'conference-paper': 'inproceedings',
         'master-thesis': 'mastersthesis', 'bachelor-thesis': 'misc', 'preprint': 'unpublished'}
RM_TYPES = {'published_papers': {'scientific_journal', 'international_conference_proceedings',
            'research_institution', 'symposium', 'research_society', 'in_book',
            'master_thesis', 'doctoral_thesis', 'others'}, 'misc': {'technical_report',
            'summary_international_conference', 'summary_national_conference', 'others'}}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def dump(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + '\n'


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def doi(value):
    return re.sub(r'^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)', '',
                  str(value or '').strip(), flags=re.I).lower()


def norm(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', html.unescape(str(value)))).casefold()


def load_data(path=DATA):
    data = read(path)
    if data.get('schema_version') != 1:
        raise ValueError('Unsupported schema_version')
    ids, filenames, dois = set(), set(), set()
    for p in data['publications']:
        key = p['id']
        if not re.fullmatch(r'[A-Za-z0-9_-]+', key) or key in ids:
            raise ValueError(f'Invalid/duplicate id: {key}')
        ids.add(key)
        for field in ('title', 'venue'):
            if not isinstance(p[field], str) or not p[field].strip():
                raise ValueError(f'{key}: missing {field}')
        if p['language'] not in ('ja', 'en') or p['type'] not in TYPES:
            raise ValueError(f'{key}: unsupported language/type')
        if not p['authors'] or any(not isinstance(a, str) or not a.strip() for a in p['authors']):
            raise ValueError(f'{key}: missing authors')
        date = p['publication_date']
        if not re.fullmatch(r'\d{4}(?:-\d{2}(?:-\d{2})?)?', date):
            raise ValueError(f'{key}: invalid date')
        dt.date.fromisoformat(date + ('-01-01' if len(date) == 4 else '-01' if len(date) == 7 else ''))
        dt.date.fromisoformat(p['site']['date'])
        filename = p['site']['filename']
        if Path(filename).name != filename or not filename.endswith('.md') or filename in filenames:
            raise ValueError(f'{key}: invalid/duplicate site filename')
        filenames.add(filename)
        if not p['site']['permalink'].startswith('/publication/'):
            raise ValueError(f'{key}: invalid permalink')
        rm = p['researchmap']
        if rm['category'] not in RM_TYPES or rm['publishing_type'] not in RM_TYPES[rm['category']]:
            raise ValueError(f'{key}: unsupported researchmap category/type')
        if p.get('doi'):
            d = doi(p['doi'])
            if not re.fullmatch(r'10\.\d{4,9}/\S+', d) or d in dois:
                raise ValueError(f'{key}: invalid/duplicate DOI')
            dois.add(d)
        for field in ('volume', 'issue', 'pages'):
            if field in p and not isinstance(p[field], str):
                raise ValueError(f'{key}: {field} must be a string')
    return data


def citation_fields(p):
    return {k: p.get(k) for k in ('title', 'authors', 'venue', 'publication_date',
                                 'type', 'volume', 'issue', 'pages')}


def site_citation(p):
    # Keep migrated display exactly until structured bibliographic metadata changes.
    if p['site'].get('citation_source_hash') == digest(citation_fields(p)):
        return p['legacy_citation']
    text = ', '.join(p['authors']) + ', "' + p['title'] + '." ' + p['venue']
    if p.get('volume'):
        text += ', ' + p['volume'] + ('(' + p['issue'] + ')' if p.get('issue') else '')
    if p.get('pages'):
        text += ', pp. ' + p['pages'].replace('--', '-')
    text += ', ' + p['publication_date'][:4] + '.'
    return html.escape(text, quote=False).replace('"', '&quot;')


def site_text(p):
    fields = {'title': p['title'], 'collection': 'publications',
              'permalink': p['site']['permalink'], 'date': p['site']['date'],
              'venue': p['venue'], 'citation': site_citation(p)}
    if p.get('url'):
        fields['paperurl'] = p['url']
    if p['site'].get('excerpt'):
        fields['excerpt'] = p['site']['excerpt']
    order = p['site']['field_order']
    lines = ['---']
    for key in list(order) + [k for k in fields if k not in order]:
        if key not in fields:
            continue
        value = fields[key]
        if key in ('collection', 'permalink', 'date') or key in p['site'].get('bare_fields', []):
            scalar = value
        elif key == 'title':
            scalar = json.dumps(value, ensure_ascii=False)
        else:
            scalar = "'" + value.replace("'", "''") + "'"
        lines.append(f'{key}: {scalar}')
    return '\n'.join(lines) + '\n---' + p['site']['body']


def generate_site(data, check=False):
    expected = {p['site']['filename'] for p in data['publications']}
    extra = {p.name for p in (ROOT / '_publications').glob('*.md')} - expected
    if extra:
        raise ValueError(f'Unmanaged site files; migrate first (not deleted): {sorted(extra)}')
    changed = []
    for p in data['publications']:
        path = ROOT / '_publications' / p['site']['filename']
        text = site_text(p)
        if not path.exists() or path.read_text(encoding='utf-8') != text:
            changed.append(path.name)
            if not check:
                write(path, text)
    if check and changed:
        raise ValueError(f'Site files out of date: {changed}')
    return changed


def bib_escape(value):
    escapes = {'\\': r'\textbackslash{}', '{': r'\{', '}': r'\}',
               '%': r'\%', '&': r'\&', '_': r'\_', '#': r'\#', '$': r'\$',
               '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'}
    return ''.join(escapes.get(c, c) for c in value.replace('\n', ' '))


def bibtex(p, owner):
    kind = TYPES[p['type']]
    fields = {'title': bib_escape(p['title']),
              'author': ' and '.join('{' + bib_escape(a) + '}' for a in p['authors']),
              'year': p['publication_date'][:4],
              'url': bib_escape(p.get('url') or owner['website'] + p['site']['permalink']),
              'language': 'japanese' if p['language'] == 'ja' else 'english'}
    venue_key = {'article': 'journal', 'inproceedings': 'booktitle',
                 'mastersthesis': 'school'}.get(kind, 'howpublished')
    fields[venue_key] = bib_escape(p['venue'])
    for source, target in [('doi', 'doi'), ('volume', 'volume'), ('issue', 'number'), ('pages', 'pages')]:
        if p.get(source):
            fields[target] = bib_escape(p[source])
    if len(p['publication_date']) >= 7:
        fields['month'] = p['publication_date'][5:7]
    if p['type'] == 'preprint':
        fields['note'] = 'Preprint'
    return '@' + kind + '{' + p['id'] + ',\n' + ''.join(
        f'  {k} = {{{v}}},\n' for k, v in fields.items()) + '}\n'


def desired(p, service):
    value = {k: p[k] for k in ('title', 'authors', 'publication_date', 'venue')}
    value['doi'] = doi(p.get('doi'))
    for key in ('volume', 'issue', 'pages'):
        if p.get(key):
            value[key] = p[key]
    if p.get('url'):
        value['url'] = p['url']
    if service == 'researchmap':
        value.update({k: p['researchmap'][k] for k in ('category', 'publishing_type')})
    else:
        value['type'] = p['type']
    return value


RM_COLUMNS = {'title': 'タイトル', 'authors': '著者', 'venue': '誌名',
              'publication_date': '出版年月', 'doi': 'DOI', 'volume': '巻', 'issue': '号',
              'publishing_type': '掲載種別', 'url': 'URL'}


def rm_csv(p, action='add', remote_id=None):
    # One file per item: omit unknown columns, including OA and visibility fields.
    # update/doc changes only the supplied fields; no forced merge or deletion.
    values = desired(p, 'researchmap')
    row = {'アクション名': 'update' if action == 'update' else 'insert',
           'アクションタイプ': 'doc' if action == 'update' else 'merge',
           'ID': str(remote_id) if remote_id else 'null'}
    lang = '日本語' if p['language'] == 'ja' else '英語'
    for field, label in RM_COLUMNS.items():
        value = values.get(field)
        if value:
            if field in ('title', 'authors', 'venue'):
                label += f'({lang})'
            row[label] = ','.join(value) if isinstance(value, list) else value
    row['記述言語'] = 'jpn' if p['language'] == 'ja' else 'eng'
    if p.get('pages'):
        pages = re.split(r'--|–|-', p['pages'])
        row['開始ページ'] = pages[0]
        if len(pages) == 2:
            row['終了ページ'] = pages[1]
    out = io.StringIO(newline='')
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow([p['researchmap']['category']])
    writer.writerow(row.keys())
    writer.writerow(row.values())
    return out.getvalue()


def csv_snapshot(paths, account, complete):
    records, categories = [], set()
    for path in paths:
        rows = list(csv.reader(io.StringIO(Path(path).read_text(encoding='utf-8-sig'))))
        category = rows[0][0]
        if category not in RM_TYPES:
            raise ValueError(f'Unsupported CSV category: {category}')
        categories.add(category)
        for raw in rows[2:]:
            if not raw or not any(raw):
                continue
            row = dict(zip(rows[1], raw))
            clean = lambda x: '' if x in ('null', 'NULL', '') else x
            row = {k: clean(v) for k, v in row.items()}
            get = lambda k: row.get(k + '(日本語)') or row.get(k + '(英語)') or row.get(k, '')
            title = get('タイトル')
            if not row.get('ID') or not title:
                raise ValueError('Snapshot CSV needs ID and title for every row')
            fields = {'title': title, 'publication_date': get('出版年月'),
                      'venue': get('誌名'), 'doi': doi(get('DOI')),
                      'category': category, 'publishing_type': get('掲載種別')}
            authors = get('著者')
            if authors:
                fields['authors'] = [a.strip() for a in authors.strip('[]').split(',')]
            for field, column in [('volume', '巻'), ('issue', '号'), ('url', 'URL')]:
                if get(column):
                    fields[field] = get(column)
            if get('開始ページ'):
                fields['pages'] = get('開始ページ') + ('--' + get('終了ページ') if get('終了ページ') else '')
            localized = {}
            for lang, label in [('ja', '日本語'), ('en', '英語')]:
                local = dict(fields)
                for field, column in [('title', 'タイトル'), ('venue', '誌名'), ('authors', '著者')]:
                    value = row.get(column + '(' + label + ')')
                    if value:
                        local[field] = [a.strip() for a in value.strip('[]').split(',')] if field == 'authors' else value
                localized[lang] = local
            records.append({'remote_id': row['ID'], 'fields': fields, 'by_language': localized,
                            'titles': [row[k] for k in ('タイトル(日本語)', 'タイトル(英語)') if row.get(k)]})
    return {'schema_version': 1, 'service': 'researchmap', 'account': account,
            'captured_at': now(), 'complete': complete, 'categories': sorted(categories),
            'records': records}


def snapshot_load(path, service, account):
    if not path:
        return None
    s = read(path)
    if s.get('schema_version') != 1 or s.get('service') != service or s.get('account') != account:
        raise ValueError(f'{service}: snapshot schema/service/account mismatch')
    seen = set()
    for r in s['records']:
        identity = (r['fields'].get('category'), str(r['remote_id']))
        if identity in seen or not r['remote_id'] or not r['fields'].get('title'):
            raise ValueError(f'{service}: duplicate/invalid snapshot record')
        seen.add(identity)
    return s


def orcid_snapshot(works, account, complete=False):
    """Normalize full ORCID v3 work JSON objects, retaining source/put-code."""
    records = []
    type_map = {'journal-article': 'journal-article', 'conference-paper': 'conference-paper',
                'preprint': 'preprint', 'dissertation': 'master-thesis',
                'dissertation-thesis': 'master-thesis'}
    for w in works:
        if w.get('path') and not w['path'].startswith('/' + account + '/'):
            raise ValueError('ORCID work belongs to a different account')
        title = w.get('title', {}).get('title', {}).get('value')
        if not title or w.get('put-code') is None:
            raise ValueError('ORCID input requires full work objects with title and put-code')
        fields = {'title': title}
        pubdate = w.get('publication-date') or {}
        parts = [str((pubdate.get(k) or {}).get('value') or '') for k in ('year', 'month', 'day')]
        date = []
        for value in parts:
            if not value:
                break
            date.append(value if not date else value.zfill(2))
        if date:
            fields['publication_date'] = '-'.join(date)
        fields['doi'] = ''
        for identifier in ((w.get('external-ids') or {}).get('external-id') or []):
            if identifier.get('external-id-type', '').lower() == 'doi' and identifier.get('external-id-relationship') == 'self':
                fields['doi'] = doi(identifier['external-id-value'])
        if w.get('journal-title'):
            fields['venue'] = w['journal-title']['value']
        if w.get('url'):
            fields['url'] = w['url']['value']
        contributors = (w.get('contributors') or {}).get('contributor') or []
        authors = [(c.get('credit-name') or {}).get('value') for c in contributors
                   if (c.get('contributor-attributes') or {}).get('contributor-role') in ('author', None)]
        if authors and all(authors):
            fields['authors'] = authors
        if w.get('type') in type_map:
            fields['type'] = type_map[w['type']]
        translated = (w.get('title') or {}).get('translated-title') or {}
        records.append({'remote_id': str(w['put-code']), 'fields': fields,
                        'titles': [title] + ([translated['value']] if translated.get('value') else []),
                        'source': w.get('source'), 'visibility': w.get('visibility'),
                        'raw_type': w.get('type')})
    return {'schema_version': 1, 'service': 'orcid', 'account': account,
            'captured_at': now(), 'complete': complete, 'records': records}


def fetch_orcid(account):
    """Read-only anonymous API; absence cannot exclude private works."""
    import urllib.request
    import time
    if not re.fullmatch(r'\d{4}-\d{4}-\d{4}-\d{3}[\dX]', account):
        raise ValueError('Invalid ORCID iD')

    def get(suffix):
        request = urllib.request.Request(f'https://pub.orcid.org/v3.0/{account}/{suffix}',
                                         headers={'Accept': 'application/json',
                                                  'User-Agent': 'getpa-publications/1.0'})
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    summary = get('works')
    codes = {str(w['put-code']) for g in summary.get('group', []) for w in g['work-summary']}
    works = []
    for code in sorted(codes):
        time.sleep(.15)
        works.append(get('work/' + code))
    return orcid_snapshot(works, account)


def match(p, snapshot, service):
    if snapshot is None:
        return 'unknown', [], '現状未取得。未登録とは判定しません。'
    wanted = desired(p, service)
    records = [{**r, 'fields': r.get('by_language', {}).get(p['language'], r['fields'])}
               for r in snapshot['records']]
    mapped = p.get(service, {}).get('id') if service == 'researchmap' else p.get('orcid', {}).get('put_code')
    if mapped:
        candidates = [r for r in records if str(r['remote_id']) == str(mapped) and
                      (service != 'researchmap' or r['fields'].get('category') == wanted['category'])]
        if not candidates:
            return 'conflict', [], '保存済み外部IDが現状に見つかりません。'
    else:
        candidates = [r for r in records if
                      (wanted['doi'] and doi(r['fields'].get('doi')) == wanted['doi']) or
                      any(norm(t) == norm(p['title']) for t in r.get('titles', [r['fields']['title']]))]
    if len(candidates) > 1:
        return 'conflict', candidates, '一致候補が複数あります。登録元・重複を確認。'
    if not candidates:
        # Similar titles must be reviewed before an insert, even in a full snapshot.
        from difflib import SequenceMatcher
        similar = [r for r in records if SequenceMatcher(None, norm(p['title']), norm(r['fields']['title'])).ratio() > .85]
        if similar:
            return 'conflict', similar, '似たタイトルが存在します。別業績か確認。'
        full = snapshot.get('complete') is True and (service != 'researchmap' or
                wanted['category'] in snapshot.get('categories', []))
        return ('add' if full else 'unknown'), [], ('追加候補' if full else '部分取得のため追加判定できません。')
    remote = candidates[0]['fields']
    if service == 'researchmap' and remote.get('category') != wanted['category']:
        return 'conflict', candidates, '業績区分が異なります。区分を合わせるか画面で移動。'
    if wanted['doi'] and remote.get('doi') and wanted['doi'] != doi(remote['doi']):
        return 'conflict', candidates, 'タイトルは一致しますがDOIが異なります。'
    changes = differences(wanted, remote)
    return ('update' if changes else 'unchanged'), candidates, '取得値と共通データの比較（未取得項目も確認対象）'


def differences(wanted, remote):
    # Empty local DOI is unknown, never a request to clear remote metadata.
    return {k: {'before': remote.get(k), 'after': v} for k, v in wanted.items()
            if v not in ('', None, []) and norm(remote.get(k)) != norm(v)
            and not (k == 'publication_date' and str(remote.get(k, '')).startswith(str(v)))}


def make_plan(data, snapshots):
    accounts = {'orcid': data['owner']['orcid'], 'researchmap': snapshots['researchmap']['account']
                if snapshots['researchmap'] else None}
    entries = []
    for service in SERVICES:
        for p in data['publications']:
            status, candidates, reason = match(p, snapshots[service], service)
            before = candidates[0]['fields'] if len(candidates) == 1 else {}
            entries.append({'key': service + ':' + p['id'], 'service': service, 'id': p['id'],
                            'status': status, 'reason': reason, 'candidates': candidates,
                            'changes': differences(desired(p, service), before),
                            'review_notes': p.get('review_notes', [])})
    plan = {'schema_version': 1, 'data_hash': digest(data), 'accounts': accounts,
            'snapshot_details': {s: {k: v.get(k) for k in ('captured_at', 'complete', 'categories')}
                                 if v else None for s, v in snapshots.items()},
            'snapshot_hashes': {s: digest(v) if v else None for s, v in snapshots.items()},
            'entries': entries}
    plan['plan_hash'] = digest(plan)
    return plan


def verify_plan(plan, data):
    clean = {k: v for k, v in plan.items() if k != 'plan_hash'}
    if digest(clean) != plan.get('plan_hash') or digest(data) != plan['data_hash']:
        raise ValueError('Plan/data changed. Generate a new plan and obtain approval again.')


def report(plan, data):
    by_id = {p['id']: p for p in data['publications']}
    lines = ['# 業績反映の確認', '', f"計画: `{plan['plan_hash']}`", '',
             'このレポートは送信・登録を行いません。unknown/conflictは承認用出力から除外します。',
             'ORCIDの既存項目は画面で編集。別組織が登録した項目は登録元で修正します。', '']
    for service in SERVICES:
        entries = [e for e in plan['entries'] if e['service'] == service]
        counts = {s: sum(e['status'] == s for e in entries) for s in
                  ('add', 'update', 'unchanged', 'unknown', 'conflict')}
        lines += [f'## {service}', '', '対象アカウント: ' + str(plan['accounts'][service]), '',
                  '現状取得: `' + json.dumps(plan['snapshot_details'][service], ensure_ascii=False) + '`',
                  '', str(counts), '']
        for e in entries:
            lines += [f"### {e['key']} — {e['status']}", '', by_id[e['id']]['title'], '', e['reason'], '']
            for note in e['review_notes']:
                lines.append('- 確認: ' + note)
            if e['candidates']:
                lines += ['', '外部候補: `' + json.dumps(e['candidates'], ensure_ascii=False) + '`']
            lines += ['', '```json', dump(e['changes']).rstrip(), '```', '']
    return '\n'.join(lines)


def export_drafts(data, out):
    out = Path(out)
    write(out / 'README.txt', '未承認の全件候補。既存項目の照合前に一括インポートしないでください。\n'
          'researchmapは各CSVを整合性チェック。ORCIDは既存項目をBibTeXで更新しません。\n')
    for p in data['publications']:
        write(out / 'researchmap' / (p['id'] + '.csv'), rm_csv(p))
    pubs = data['publications']
    for i in range(0, len(pubs), 40):
        write(out / f'orcid/works-{i // 40 + 1:02}.bib', '\n'.join(bibtex(p, data['owner']) for p in pubs[i:i+40]))


def bundle(data, plan, approval, out):
    verify_plan(plan, data)
    if approval.get('plan_hash') != plan['plan_hash'] or not approval.get('approved_by') or not approval.get('evidence'):
        raise ValueError('Approval must identify this plan, the approver and approval evidence')
    keys = approval['keys']
    lookup = {e['key']: e for e in plan['entries']}
    if not keys or len(set(keys)) != len(keys):
        raise ValueError('Select unique, nonempty approval keys')
    if any(k not in lookup or lookup[k]['status'] not in ('add', 'update') for k in keys):
        raise ValueError('Only resolved add/update entries may be approved')
    out = Path(out)
    if out.exists():
        raise ValueError('Bundle output must be a new directory (avoid stale files)')
    pubs = {p['id']: p for p in data['publications']}
    additions, manual = [], []
    for key in keys:
        e = lookup[key]
        p = pubs[e['id']]
        if e['service'] == 'researchmap':
            remote_id = e['candidates'][0]['remote_id'] if e['status'] == 'update' else None
            write(out / 'researchmap' / (p['id'] + '.csv'), rm_csv(p, e['status'], remote_id))
        elif e['status'] == 'add':
            additions.append(p)
        else:
            manual.append(e)
    for i in range(0, len(additions), 40):
        write(out / f'orcid/add-{i // 40 + 1:02}.bib', '\n'.join(bibtex(p, data['owner']) for p in additions[i:i+40]))
    write(out / 'orcid/manual-updates.json', dump(manual))
    write(out / 'approval.json', dump(approval))
    write(out / 'plan.json', dump(plan))
    write(out / 'README.txt', '承認された対象のみ。researchmap: 自動更新のチェックを外し整合性チェック後に反映。\n'
          'ORCID: add-*.bibは追加のみ。manual-updates.jsonは既存項目の画面編集。\n'
          '取り込み後にタイトル、和文、著者、業績種別、公開範囲と各項目IDを確認。\n'
          '成功項目だけを証跡付きreceiptに記録。CSV更新でも省略された外部項目は管理対象外。\n')
    manifest = {str(p.relative_to(out)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(out.rglob('*')) if p.is_file()}
    write(out / 'manifest.json', dump(manifest))


def receipt(bundle_dir, keys, evidence, out):
    path = Path(bundle_dir)
    manifest = read(path / 'manifest.json')
    for name, hash_value in manifest.items():
        if hashlib.sha256((path / name).read_bytes()).hexdigest() != hash_value:
            raise ValueError('Bundle modified after approval')
    approval = read(path / 'approval.json')
    if not set(keys) <= set(approval['keys']) or not evidence.strip():
        raise ValueError('Receipt must reference approved keys and observed evidence')
    write(out, dump({'plan_hash': approval['plan_hash'], 'recorded_at': now(),
                     'keys': keys, 'evidence': evidence,
                     'note': 'Operator-reported result. Re-export remote data to verify.'}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', default=str(DATA))
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('validate')
    p = sub.add_parser('site')
    p.add_argument('--check', action='store_true')
    p = sub.add_parser('drafts')
    p.add_argument('--out', required=True)
    p = sub.add_parser('snapshot-researchmap')
    p.add_argument('--input', nargs='+', required=True)
    p.add_argument('--account', required=True)
    p.add_argument('--complete', action='store_true')
    p.add_argument('--out', required=True)
    p = sub.add_parser('plan')
    p.add_argument('--researchmap')
    p.add_argument('--researchmap-account')
    p.add_argument('--orcid')
    p.add_argument('--out', required=True)
    p = sub.add_parser('snapshot-orcid')
    p.add_argument('--input', nargs='+', required=True, help='Full v3 /work JSON files, or JSON array')
    p.add_argument('--complete', action='store_true', help='Only after checking private works too')
    p.add_argument('--out', required=True)
    p = sub.add_parser('fetch-orcid')
    p.add_argument('--out', required=True)
    p = sub.add_parser('bundle')
    p.add_argument('--plan', required=True)
    p.add_argument('--approval', required=True)
    p.add_argument('--out', required=True)
    p = sub.add_parser('receipt')
    p.add_argument('--bundle', required=True)
    p.add_argument('--keys', nargs='+', required=True)
    p.add_argument('--evidence', required=True)
    p.add_argument('--out', required=True)
    args = parser.parse_args()
    try:
        data = load_data(args.data)
        if args.command == 'validate':
            print(f"Validated {len(data['publications'])} publications")
        elif args.command == 'site':
            print('Site changes:', len(generate_site(data, args.check)))
        elif args.command == 'drafts':
            if Path(args.out).exists():
                raise ValueError('Draft output must be a new directory')
            export_drafts(data, args.out)
        elif args.command == 'snapshot-researchmap':
            write(args.out, dump(csv_snapshot(args.input, args.account, args.complete)))
        elif args.command == 'plan':
            if args.researchmap and not args.researchmap_account:
                raise ValueError('--researchmap-account is required with --researchmap')
            snapshots = {s: snapshot_load(getattr(args, s), s, data['owner']['orcid']
                         if s == 'orcid' else args.researchmap_account) for s in SERVICES}
            plan = make_plan(data, snapshots)
            write(Path(args.out) / 'plan.json', dump(plan))
            write(Path(args.out) / 'review.md', report(plan, data))
            print('Plan:', plan['plan_hash'])
        elif args.command == 'snapshot-orcid':
            works = []
            for path in args.input:
                value = read(path)
                works.extend(value if isinstance(value, list) else [value])
            write(args.out, dump(orcid_snapshot(works, data['owner']['orcid'], args.complete)))
        elif args.command == 'fetch-orcid':
            write(args.out, dump(fetch_orcid(data['owner']['orcid'])))
        elif args.command == 'bundle':
            bundle(data, read(args.plan), read(args.approval), args.out)
        elif args.command == 'receipt':
            receipt(args.bundle, args.keys, args.evidence, args.out)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f'Error: {exc}\n')


if __name__ == '__main__':
    main()
