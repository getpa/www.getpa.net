#!/usr/bin/env python3
"""Read public researchmap/ORCID exports into observed baselines, never assume absence."""
import argparse
import datetime as dt
from difflib import SequenceMatcher
from pathlib import Path

import publications as pubs
import research_profile as profile
import research_sync as sync


def titlekey(text):
    return ''.join(c for c in str(text).casefold() if c.isalnum())


def date(value):
    if not value:
        return None
    parts = []
    for k in ('year', 'month', 'day'):
        v = (value.get(k) or {}).get('value')
        if not v:
            break
        parts.append(str(v) if not parts else str(v).zfill(2))
    return '-'.join(parts) or None


def rm_fields(raw, section):
    fields = {}
    for target, candidates in {
        'organization': ('affiliation', 'association', 'academic_society_name', 'institution_name', 'offer_organization'),
        'department': ('section', 'department'), 'role': ('job', 'committee_name'),
        'title': ('paper_title', 'award_name', 'subject_name', 'research_project_title', 'presentation_title', 'work_title'),
        'degree': ('degree',), 'course': ('course',), 'outcome': ('note',),
        'description': ('description',), 'award_date': ('award_date',),
    }.items():
        if section == 'research_projects' and target == 'organization':
            candidates = ('offer_organization',)
        for key in candidates:
            if raw.get(key):
                fields[target] = raw[key]
                break
    if 'from_date' in raw:
        fields['start_date'] = raw['from_date']
    if 'to_date' in raw:
        fields['end_date'] = None if raw['to_date'] == '9999' else raw['to_date']
        fields['ongoing'] = raw['to_date'] == '9999'
    fields['visibility'] = {'disclosed': 'public', 'researchers_only': 'limited', 'closed': 'private'}.get(raw.get('display'), 'public')
    if section in ('published_papers', 'misc'):
        lang = 'ja' if raw['paper_title'].get('ja') else 'en'
        fields = {'title': raw['paper_title'][lang],
                  'authors': [a['name'] for a in raw.get('authors', {}).get(lang, [])],
                  'publication_date': raw.get('publication_date'),
                  'venue': raw.get('publication_name', {}).get(lang, ''),
                  'category': section,
                  'doi': pubs.doi((raw.get('identifiers', {}).get('doi') or [''])[0])}
        if raw.get('published_paper_type') or raw.get('misc_type'):
            fields['publishing_type'] = raw.get('published_paper_type') or raw['misc_type']
        for source, target in [('volume', 'volume'), ('number', 'issue')]:
            if raw.get(source):
                fields[target] = raw[source]
        if raw.get('starting_page'):
            fields['pages'] = raw['starting_page'] + ('--' + raw['ending_page'] if raw.get('ending_page') else '')
        if raw.get('see_also'):
            fields['url'] = next((x['@id'] for x in raw['see_also'] if x.get('@id', '').startswith('http')), '')
    if section in ('presentations', 'works'):
        fields = {k: v for k, v in fields.items() if k in ('title', 'description', 'visibility')}
        if raw.get('publication_date'):
            fields['publication_date'] = raw['publication_date']
        author_key = 'presenters' if section == 'presentations' else 'creators'
        names = raw.get(author_key, {})
        if names:
            fields['authors'] = [r['name'] for r in names.get('ja', names.get('en', []))]
        if raw.get('event'):
            fields['venue'] = raw['event']
        if raw.get('see_also'):
            fields['url'] = raw['see_also'][0]['@id']
        if section == 'presentations':
            fields['work_type'] = {'poster_presentation': 'conference-poster',
                                   'public_discourse': 'lecture-speech'}.get(raw.get('presentation_type'), raw.get('presentation_type'))
    if section == 'awards':
        fields['authors'] = [r['name'] for r in raw.get('winners', {}).get('ja', [])]
        fields['start_date'] = raw.get('award_date')
        fields['ongoing'] = False
    if section == 'degrees':
        fields['role'] = raw['degree']
        fields['degree'] = raw['degree']
        fields['organization'] = raw['degree_institution']
        fields['award_date'] = raw['degree_date']
        fields['end_date'] = raw['degree_date']
        fields['ongoing'] = False
    if section == 'research_projects':
        fields['program'] = {lang: ' '.join(filter(None, [raw.get('system_name', {}).get(lang), raw.get('category', {}).get(lang)]))
                             for lang in ('ja', 'en') if raw.get('system_name', {}).get(lang)}
        identifiers = raw.get('identifiers', {})
        if identifiers.get('grant_number'):
            fields['grant_number'] = identifiers['grant_number'][0]
        if raw.get('overall_grant_amount', {}).get('total_cost'):
            fields['amount'] = int(raw['overall_grant_amount']['total_cost'])
            fields['currency'] = 'JPY'
        role = raw.get('research_project_owner_role')
        if role:
            fields['participation'] = {'principal_investigator': 'principal-investigator', 'coinvestigator': 'co-investigator'}.get(role, role)
    return fields


def orcid_records(record, works, funding=()):
    summary = record['activities-summary']
    result = []
    for section, container in [('employment', 'employments'), ('education', 'educations'),
                               ('membership', 'memberships'), ('service', 'services'),
                               ('distinction', 'distinctions')]:
        for group in summary.get(container, {}).get('affiliation-group', []):
            for wrapper in group.get('summaries', []):
                raw = wrapper.get(section + '-summary')
                if raw:
                    fields = {'organization': raw['organization']['name'],
                              'organization_address': raw['organization']['address'],
                              'department': raw.get('department-name') or '', 'role': raw.get('role-title') or '',
                              'start_date': date(raw.get('start-date')), 'end_date': date(raw.get('end-date')),
                              'ongoing': raw.get('end-date') is None, 'visibility': raw.get('visibility', 'public').lower()}
                    if section == 'distinction':
                        fields.update(title=raw.get('role-title') or '', award_date=fields['start_date'], ongoing=False)
                    result.append({'section': section, 'remote_id': str(raw['put-code']), 'fields': fields,
                                   'evidence': 'https://orcid.org' + raw['path'],
                                   'read_only': bool((raw.get('source') or {}).get('source-client-id'))})
    normalized = pubs.orcid_snapshot(works, record['orcid-identifier']['path'])
    for raw, normalized_work in zip(works, normalized['records']):
        if raw.get('type') in ('conference-poster', 'lecture-speech', 'public-speech', 'software', 'data-set'):
            normalized_work['fields']['work_type'] = {'public-speech': 'lecture-speech'}.get(raw['type'], raw['type'])
        normalized_work['fields']['visibility'] = raw.get('visibility', 'public').lower()
        result.append({'section': 'work', 'remote_id': normalized_work['remote_id'],
                       'fields': normalized_work['fields'], 'evidence': 'https://orcid.org' + raw['path'],
                       'read_only': bool((raw.get('source') or {}).get('source-client-id'))})
    for raw in funding:
        expected = '/' + record['orcid-identifier']['path'] + '/funding/'
        if not raw.get('path', '').startswith(expected):
            raise ValueError('ORCID funding belongs to a different account')
        fields = {'title': raw['title']['title']['value'],
                  'organization': raw['organization']['name'],
                  'organization_address': raw['organization']['address'],
                  'program': (raw.get('organization-defined-type') or {}).get('value', ''),
                  'funding_type': raw['type'],
                  'start_date': date(raw.get('start-date')), 'end_date': date(raw.get('end-date')),
                  'ongoing': raw.get('end-date') is None, 'visibility': raw['visibility'].lower()}
        for identifier in (raw.get('external-ids') or {}).get('external-id') or []:
            if identifier['external-id-type'] == 'grant_number' and identifier['external-id-relationship'] == 'self':
                fields['grant_number'] = identifier['external-id-value']
        if raw.get('amount'):
            fields.update(amount=float(raw['amount']['value']), currency=raw['amount']['currency-code'])
        if raw.get('url'):
            fields['url'] = raw['url']['value']
        result.append({'section': 'funding', 'remote_id': str(raw['put-code']), 'fields': fields,
                       'evidence': 'https://orcid.org' + raw['path'],
                       'read_only': bool((raw.get('source') or {}).get('source-client-id'))})
    return result


def matching_score(wanted, current):
    # A paper and its poster may have the same title and year but are distinct works.
    wanted_type = wanted.get('work_type') or wanted.get('type')
    current_type = current.get('work_type') or current.get('type')
    if wanted_type and current_type and wanted_type != current_type:
        return -1
    if wanted.get('grant_number') and current.get('grant_number'):
        if wanted['grant_number'] != current['grant_number']:
            return -1
    if wanted.get('doi') and current.get('doi'):
        return 10 if pubs.doi(wanted['doi']) == pubs.doi(current['doi']) else -1
    score = 0
    for key in ('title', 'organization', 'role', 'department'):
        left, right = wanted.get(key), current.get(key)
        if not left or not right:
            continue
        a = list(left.values()) if isinstance(left, dict) else [left]
        b = list(right.values()) if isinstance(right, dict) else [right]
        ratio = max(SequenceMatcher(None, titlekey(x), titlekey(y)).ratio() for x in a for y in b)
        if key == 'title' and ratio < .88:
            return -1
        if key == 'organization' and ratio < .88:
            return -1
        if key == 'role' and ratio < .65:
            return -1
        if key == 'department' and ratio < .6:
            return -1
        score += ratio * (5 if key == 'title' else 2)
    a = wanted.get('start_date') or wanted.get('publication_date')
    b = current.get('start_date') or current.get('publication_date')
    if a and b:
        if a[:4] != b[:4]:
            return -1
        score += 1
    return score


def import_public(data, state, policy, researchmap, orcid, works, funding=()):
    timestamp = dt.datetime.now(dt.timezone.utc).isoformat()
    observations = dict(state['observations'])
    rm_groups = {g['@type']: g['items'] for g in researchmap['@graph']}
    current_orcid = orcid_records(orcid, works, funding)
    record_map = {r['id']: profile.effective(r, data['profile'])
                  for section in profile.ALL_SECTIONS for r in data['profile'][section]}
    record_map.update({r['id']: r for r in data['publications']['publications']})
    for form in sync.forms(data):
        source = record_map[form['id']]
        if form['service'] == 'researchmap':
            section = form['section']
            rows = rm_groups.get(section, [])
            if section == 'affiliations':
                rows = [{**r, 'rm:id': 'R000085521:affiliation:' + str(i), '@id': 'https://api.researchmap.jp/getpa'}
                        for i, r in enumerate(researchmap.get('affiliations', []))]
            if section == 'degrees':
                rows = [{**r, 'rm:id': 'R000085521:degree:' + str(i), '@id': 'https://api.researchmap.jp/getpa'}
                        for i, r in enumerate(researchmap.get('degrees', []))]
            candidates = []
            external_id = source.get('researchmap_id') or source.get('researchmap', {}).get('id')
            for raw in rows:
                fields = rm_fields(raw, section)
                score = 100 if external_id and str(raw['rm:id']) == str(external_id) else matching_score(form['fields'], fields)
                if score >= (4 if section in ('published_papers', 'misc') else 2):
                    candidates.append((score, raw['rm:id'], fields, raw['@id'], False))
        else:
            external_id = source.get('orcid_put_code') or source.get('orcid', {}).get('put_code')
            candidates = [(100 if external_id and str(external_id) == r['remote_id'] else matching_score(form['fields'], r['fields']),
                           r['remote_id'], r['fields'], r['evidence'], r['read_only'])
                          for r in current_orcid if r['section'] == form['section']]
            candidates = [r for r in candidates if r[0] >= (4 if form['section'] == 'work' else 2)]
        candidates.sort(key=lambda r: r[0], reverse=True)
        if not candidates or (len(candidates) > 1 and candidates[0][0] - candidates[1][0] < .15):
            continue
        score, remote_id, before, evidence, read_only = candidates[0]
        observations[form['key']] = {'status': 'found', 'account': sync.account(form['service'], data, policy),
                                     'remote_id': str(remote_id), 'before': before, 'observed_at': timestamp,
                                     'evidence': evidence, 'read_only': read_only, 'public_only': True,
                                     'match_score': score}
    # Never produce competing writes to one remote item from two local records.
    groups = {}
    for key, observed in observations.items():
        service, section, _ = key.split(':', 2)
        groups.setdefault((service, section, observed.get('remote_id')), []).append(key)
    for keys in groups.values():
        if len(keys) > 1:
            ordered = sorted(keys, key=lambda k: observations[k].get('match_score', 0), reverse=True)
            keep = ordered[0] if observations[ordered[0]].get('match_score', 0) - observations[ordered[1]].get('match_score', 0) > .15 else None
            for key in keys:
                if key != keep:
                    del observations[key]
    return {'schema_version': 1, 'observations': observations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--researchmap', required=True)
    parser.add_argument('--orcid', required=True)
    parser.add_argument('--orcid-works', required=True)
    parser.add_argument('--orcid-funding', help='Optional full public ORCID funding records')
    parser.add_argument('--out', default='build/imported-public-state.json')
    args = parser.parse_args()
    data = sync.sources()
    state = pubs.read(sync.ROOT / 'sync/state.json')
    policy = pubs.read(sync.ROOT / '.github/sync/policy.json')
    output = import_public(data, state, policy, pubs.read(args.researchmap), pubs.read(args.orcid), pubs.read(args.orcid_works),
                           pubs.read(args.orcid_funding) if args.orcid_funding else ())
    pubs.write(args.out, pubs.dump(output))
    print('Observed public existing items:', len(output['observations']))


if __name__ == '__main__':
    main()
