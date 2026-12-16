#!/usr/bin/env python3
"""Structured career, current affiliation and funding data, including CV rendering."""
import argparse
import copy
import datetime as dt
import json
from pathlib import Path
import re

import publications as pubs

ROOT = Path(__file__).resolve().parents[1]
SECTIONS = {'careers': '職歴', 'affiliations': '所属・活動', 'funding': '研究プロジェクトなど',
            'education': 'Education / 学歴', 'awards': '受賞・表彰・助成'}
ALL_SECTIONS = tuple(SECTIONS) + ('degrees', 'memberships', 'committees', 'teaching',
                                 'presentations', 'research_data', 'software')
MAPPINGS = {'membership': ('association_memberships', 'membership'),
            'service': ('committee_memberships', 'service'),
            'education': ('education', 'education'), 'degree': ('degrees', 'education'),
            'award': ('awards', 'distinction'), 'teaching': ('teaching_experience', None),
            'presentation': ('presentations', 'work'), 'research-data': ('research_data', 'work'),
            'software': ('works', 'work')}


def effective(record, data):
    if record.get('activity_ref'):
        ref = record['activity_ref']
        base = next(p for p in data[ref['section']] if p['id'] == ref['id'])
        return {**base, **record}
    if not record.get('career_ref'):
        return record
    base = next(p for p in data['careers'] if p['id'] == record['career_ref'])
    return {**base, **record}


def metadata(record):
    return {k: v for k, v in record.items() if k != 'site'}


def display_basis(record):
    return {k: record.get(k) for k in ('organization', 'role', 'department', 'start_date',
            'end_date', 'ongoing', 'title', 'program', 'grant_number', 'participation', 'site_notes',
            'award_date', 'degree', 'description', 'url')}


def load(path=None):
    data = pubs.read(path or ROOT / 'data/profile.json')
    if data.get('schema_version') != 1:
        raise ValueError('Unsupported profile schema')
    seen = set()
    for section in ALL_SECTIONS:
        for raw in data[section]:
            if not re.fullmatch('[a-zA-Z0-9_-]+', raw['id']) or (section, raw['id']) in seen:
                raise ValueError('Invalid/duplicate profile id')
            seen.add((section, raw['id']))
            r = effective(raw, data)
            if not r['organization'].get('ja') and not r['organization'].get('en'):
                raise ValueError(r['id'] + ': organisation required')
            for date in (r.get('start_date'), r.get('end_date'), r.get('award_date')):
                if date:
                    if not re.fullmatch(r'\d{4}(?:-\d{2}(?:-\d{2})?)?', date):
                        raise ValueError('Invalid profile date')
                    dt.date.fromisoformat(date + ('-01-01' if len(date) == 4 else '-01' if len(date) == 7 else ''))
            if r.get('end_date') and (r['ongoing'] or (r.get('start_date') and r['end_date'] < r['start_date'])):
                raise ValueError(r['id'] + ': inconsistent date range')
            if r['visibility'] not in ('public', 'limited', 'private'):
                raise ValueError('Invalid visibility')
            if not isinstance(r.get('excluded_services', []), list) or set(r.get('excluded_services', [])) - set(pubs.SERVICES):
                raise ValueError('Unknown excluded service')
            address = r.get('organization_address')
            if address and address.get('country') and not re.fullmatch('[A-Z]{2}', address['country']):
                raise ValueError('Organization country must use a two-letter code')
            if section == 'funding':
                if not r['title'] or not r['program']:
                    raise ValueError('Funding title/program required')
                if r.get('amount') is not None and (not isinstance(r['amount'], (int, float)) or r['amount'] < 0 or not r.get('currency')):
                    raise ValueError('Funding amount requires currency and nonnegative amount')
                if r.get('funding_type') not in (None, 'grant', 'award', 'contract', 'salary-award'):
                    raise ValueError('Invalid ORCID funding type')
    return data


def label(value):
    return value.get('ja') or value.get('en') or ''


def cv_months(text):
    """Format CV dates to month precision, including preserved legacy text."""
    text = re.sub(r'(?<![\w/])(\d{4})/(\d{1,2})(?:/\d{1,2})?(?![\d/])',
                  lambda m: f'{m[1]}/{int(m[2]):02d}', text)
    text = re.sub(r'(\d{4})年(\d{1,2})月(?:\d{1,2}日)?',
                  lambda m: f'{m[1]}年{int(m[2]):02d}月', text)
    months = {name: i for i, name in enumerate(
        ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'), 1)}
    return re.sub(r'\b(' + '|'.join(months) + r') (\d{4})\b',
                  lambda m: f'{m[2]}/{months[m[1]]:02d}', text)


def render(raw, data, section):
    r = effective(raw, data)
    if r.get('site', {}).get('source_hash') == pubs.digest(display_basis(r)):
        return r['site']['markdown']
    dates = (r.get('start_date') or r.get('award_date') or '').replace('-', '/')
    if r['kind'] != 'degree':
        dates += '-継続中' if r['ongoing'] else '-' + r['end_date'].replace('-', '/') if r.get('end_date') else ''
    if section == 'funding':
        text = '，'.join(filter(None, [label(r['organization']), label(r['program']), r.get('grant_number')]))
        text += '．' + label(r['title'])
        role = {'principal-investigator': '代表', 'co-investigator': '分担', 'other': 'その他'}.get(r['participation'], r['participation'])
        if r['participation'] == 'co-investigator' and r.get('principal_investigator'):
            role += '，代表者：' + r['principal_investigator']
        text += '（' + role + '）．'
    elif section == 'awards':
        text = label(r['organization']) + '，' + label(r['title']) + '．'
    else:
        text = ' '.join(filter(None, [label(r['organization']), label(r['department']), label(r['role'])]))
        if r.get('title'):
            text += ' ' + label(r['title'])
    text += ''.join('\n  * ' + n for n in r.get('site_notes', []))
    return '* ' + dates + ' ' + text + '\n'


def overview_basis(data):
    return [display_basis(effective(next(r for r in data['affiliations'] if r['id'] == key), data))
            for key in data['overview']['affiliation_ids']]


def overview_text(data):
    overview = data['overview']
    if pubs.digest(overview_basis(data)) == overview['source_hash']:
        return overview['markdown']
    paragraphs = []
    for key in overview['affiliation_ids']:
        r = effective(next(r for r in data['affiliations'] if r['id'] == key), data)
        if not r['ongoing']:
            continue
        ja = ' '.join(filter(None, [r['organization'].get('ja'), r['department'].get('ja'), r['role'].get('ja')]))
        en = ', '.join(filter(None, [r['role'].get('en'), r['department'].get('en'), r['organization'].get('en')]))
        paragraphs.append(en + ' \\\n' + ja if en else ja)
    return '\n' + '\n\n'.join(paragraphs) + '\n\n'


def site(data, check=False):
    path = ROOT / '_pages/cv.md'
    original = path.read_text(encoding='utf-8')
    output = original
    for section, heading in SECTIONS.items():
        marker = heading + '\n======\n'
        if output.count(marker) != 1:
            raise ValueError('Missing/duplicate CV heading: ' + heading)
        before, rest = output.split(marker, 1)
        current, after = rest.split('\n\n', 1)
        records = data[section]
        if section == 'education' and data.get('education_cv_order'):
            records = [next(r for r in data[ref['section']] if r['id'] == ref['id']) for ref in data['education_cv_order']]
        replacement = '\n'.join(render(r, data, section).rstrip('\n') for r in records)
        output = before + marker + replacement + '\n\n' + after
    media_heading = 'メディア掲載\n======\n'
    before_media, media_rest = output.split(media_heading, 1)
    media, after_media = media_rest.split('\n\n', 1)
    output = cv_months(before_media) + media_heading + media + '\n\n' + cv_months(after_media)
    if check and output != original:
        raise ValueError('CV out of date: run python3 scripts/research_profile.py site')
    if not check:
        pubs.write(path, output)
    changed = output != original
    if data.get('overview'):
        about = ROOT / '_pages/about.md'
        text = about.read_text(encoding='utf-8')
        parts = re.split(r'^---[ \t]*$', text, maxsplit=2, flags=re.M)
        if len(parts) != 3 or parts[2].count('# Bio\n') != 1:
            raise ValueError('Unexpected about page structure')
        _, bio = parts[2].split('# Bio\n', 1)
        generated = parts[0] + '---' + parts[1] + '---' + overview_text(data) + '# Bio\n' + bio
        if check and generated != text:
            raise ValueError('About affiliations out of date: run python3 scripts/research_profile.py site')
        if not check:
            pubs.write(about, generated)
        changed = changed or generated != text
    for section in ('teaching', 'presentations'):
        for r in data[section]:
            if not r.get('site', {}).get('path'):
                continue
            target = ROOT / r['site']['path']
            if target.parts[:len(ROOT.parts)] != ROOT.parts or '..' in Path(r['site']['path']).parts:
                raise ValueError('Invalid collection path')
            generated = collection_text(r)
            old = target.read_text(encoding='utf-8') if target.exists() else None
            if check and old != generated:
                raise ValueError('Collection out of date: ' + str(target))
            if not check:
                pubs.write(target, generated)
            changed = changed or old != generated
    outputs = research_outputs(data)
    target = ROOT / '_pages/research-outputs.md'
    old = target.read_text(encoding='utf-8') if target.exists() else None
    if check and old != outputs:
        raise ValueError('Research outputs page out of date')
    if not check:
        pubs.write(target, outputs)
    return changed or old != outputs


def collection_text(r):
    if r['site'].get('source_hash') == pubs.digest(display_basis(r)) and r['site'].get('original'):
        return r['site']['original']
    fields = dict(r['site']['fields'])
    fields['title'] = label(r['title'])
    fields['venue'] = label(r['organization'])
    lines = ['---'] + [k + ': ' + json.dumps(v, ensure_ascii=False) for k, v in fields.items()]
    return ('\n'.join(lines) + '\n---\n' + r['site'].get('body', '')).rstrip() + '\n'


def research_outputs(data):
    lines = ['---', 'layout: archive', 'title: "Research data and software"',
             'permalink: /research-outputs/', 'author_profile: true', '---', '']
    for section, heading in [('research_data', '研究データ'), ('software', 'ソフトウェア')]:
        lines += ['## ' + heading, '']
        for r in data[section]:
            text = label(r['title'])
            lines += ['- ' + ('[' + text + '](' + r['url'] + ')' if r.get('url') else text)]
        lines.append('')
    return '\n'.join(lines)


def forms(data):
    """Named fields for approved browser entry, not a fictitious import API."""
    result = []
    for section in ALL_SECTIONS:
        for raw in data[section]:
            r = effective(raw, data)
            if not r.get('export_enabled'):
                continue
            if r['kind'] not in ('employment', 'research-affiliation', 'funding', *MAPPINGS):
                raise ValueError(r['id'] + ': this activity kind needs a service mapping before export is enabled')
            field_names = ('organization', 'role', 'department', 'start_date', 'end_date',
                           'ongoing', 'visibility', 'title', 'program', 'grant_number',
                           'participation', 'principal_investigator', 'amount', 'currency', 'url',
                           'award_date', 'degree', 'outcome', 'description', 'course', 'authors',
                           'doi', 'publication_date', 'work_type')
            fields = {k: copy.deepcopy(r[k]) for k in field_names if k in r}
            for service in pubs.SERVICES:
                if service in r.get('excluded_services', []):
                    continue
                if r['kind'] in MAPPINGS:
                    target = MAPPINGS[r['kind']][0 if service == 'researchmap' else 1]
                    if target is None or (r['kind'] == 'degree' and service == 'orcid' and r.get('education_ref')):
                        continue
                elif section == 'funding':
                    target = 'research_projects' if service == 'researchmap' else 'funding'
                elif service == 'orcid':
                    # A lab affiliation is not necessarily employment. Never assert it is.
                    if r['kind'] != 'employment' or r.get('career_ref'):
                        continue
                    target = 'employment'
                else:
                    target = 'affiliations' if section == 'affiliations' and r['ongoing'] else 'research_experience'
                target_fields = copy.deepcopy(fields)
                if r['kind'] in ('presentation', 'software', 'research-data'):
                    keep = ('title', 'authors', 'url', 'description', 'doi', 'publication_date', 'work_type', 'visibility')
                    target_fields = {k: v for k, v in target_fields.items() if k in keep}
                    if r['kind'] == 'presentation':
                        target_fields['venue'] = r['organization']
                context = []
                if service == 'orcid':
                    for field in ('organization', 'role', 'department', 'title', 'program', 'degree', 'description', 'course', 'outcome', 'venue'):
                        if field in target_fields:
                            target_fields[field] = (target_fields[field].get(r.get('orcid_language', 'ja')) or label(target_fields[field]))
                    # These roles are useful context, but are not editable funding-form fields.
                    for field in ('participation', 'principal_investigator'):
                        if target_fields.get(field):
                            context.append(field + ': ' + target_fields.pop(field))
                    if r.get('organization_address'):
                        target_fields['organization_address'] = r['organization_address']
                    if r.get('funding_type'):
                        target_fields['funding_type'] = r['funding_type']
                result.append({'key': f'{service}:{target}:{r["id"]}', 'service': service,
                               'section': target, 'id': r['id'], 'fields': target_fields,
                               'review_notes': r.get('notes', []) + context})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['validate', 'site', 'drafts'])
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--out', default='build/profile-forms.json')
    args = parser.parse_args()
    try:
        data = load()
        if args.command == 'site':
            print('CV changes:', site(data, args.check))
        elif args.command == 'drafts':
            pubs.write(args.out, pubs.dump(forms(data)))
        else:
            print('Validated profile:', {s: len(data[s]) for s in SECTIONS})
    except (ValueError, KeyError, StopIteration) as exc:
        parser.exit(1, f'Error: {exc}\n')


if __name__ == '__main__':
    main()
