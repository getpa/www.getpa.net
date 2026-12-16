import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import publications as pubs
import research_import as importer
import research_profile as profile
import research_sync as sync


class ImportTest(unittest.TestCase):
    def test_researchmap_poster_exclusion_preserves_orcid_export(self):
        data = copy.deepcopy(sync.sources()['profile'])
        poster = data['presentations'][0]
        poster['excluded_services'] = ['researchmap']
        rows = [r for r in profile.forms(data) if r['id'] == poster['id']]
        self.assertEqual([r['service'] for r in rows], ['orcid'])

    def test_paper_and_poster_with_identical_titles_are_distinct(self):
        self.assertLess(importer.matching_score(
            {'title': 'Same research', 'type': 'conference-paper'},
            {'title': 'Same research', 'work_type': 'conference-poster'}), 0)

    def test_full_funding_keeps_grant_number_amount_and_account(self):
        account = '0009-0004-9912-6283'
        record = {'orcid-identifier': {'path': account}, 'activities-summary': {}}
        funding = {'path': '/' + account + '/funding/42', 'put-code': 42,
                   'title': {'title': {'value': 'Project'}}, 'type': 'grant',
                   'organization': {'name': 'University', 'address': {'city': 'City', 'country': 'JP'}},
                   'visibility': 'public', 'amount': {'value': '1200.0', 'currency-code': 'JPY'},
                   'external-ids': {'external-id': [{'external-id-type': 'grant_number',
                       'external-id-value': 'G-42', 'external-id-relationship': 'self'}]}}
        result = importer.orcid_records(record, [], [funding])[0]
        self.assertEqual(result['fields']['grant_number'], 'G-42')
        self.assertEqual(result['fields']['amount'], 1200)
        self.assertEqual(result['remote_id'], '42')
        funding['path'] = '/another-account/funding/42'
        with self.assertRaises(ValueError):
            importer.orcid_records(record, [], [funding])

    def test_researchmap_poster_and_software_are_observable(self):
        fields = importer.rm_fields({'presentation_title': {'ja': '発表'},
            'presenters': {'ja': [{'name': 'Author'}]}, 'presentation_type': 'poster_presentation',
            'event': {'ja': '大会'}, 'publication_date': '2026-03', 'display': 'disclosed'}, 'presentations')
        self.assertEqual(fields['work_type'], 'conference-poster')
        self.assertEqual(fields['authors'], ['Author'])
        fields = importer.rm_fields({'work_title': {'ja': 'ソフトウェア'},
            'creators': {'ja': [{'name': 'Author'}]},
            'see_also': [{'@id': 'https://example.org/software'}]}, 'works')
        self.assertEqual(fields['url'], 'https://example.org/software')

    def test_different_department_and_degree_do_not_match(self):
        wanted = {'organization': 'University', 'role': 'RA', 'department': 'Leading programme'}
        other = {'organization': 'University', 'role': 'RA', 'department': 'IT Centre'}
        self.assertLess(importer.matching_score(wanted, other), 0)
        self.assertLess(importer.matching_score({'organization': 'University', 'role': 'Ph.D.'},
                                               {'organization': 'University', 'role': 'Master of Engineering'}), 0)

    def test_orcid_null_arrays_are_supported(self):
        w = {'put-code': 1, 'title': {'title': {'value': '和文'}},
             'external-ids': {'external-id': None}, 'contributors': {'contributor': None}}
        self.assertEqual(pubs.orcid_snapshot([w], '0009-0004-9912-6283')['records'][0]['fields']['title'], '和文')

    def test_new_sections_map_to_supported_service_sections(self):
        data = sync.sources()
        forms = sync.forms(data)
        sections = {f['section'] for f in forms}
        for expected in ('education', 'degrees', 'association_memberships', 'membership',
                         'committee_memberships', 'service', 'awards', 'distinction',
                         'teaching_experience', 'presentations', 'works'):
            self.assertIn(expected, sections)
        teaching_ids = {r['id'] for r in data['profile']['teaching']}
        self.assertFalse(any(f['service'] == 'orcid' and f['id'] in teaching_ids for f in forms))
        # Academic thesis outputs remain excluded; degree information is separate.
        self.assertFalse(any('thesis' in r['type'] for r in data['publications']['publications']))

    def test_dataset_can_be_edited_and_exported_without_inventing_sample_results(self):
        data = sync.sources()['profile']
        self.assertEqual(data['research_data'], [])
        data = copy.deepcopy(data)
        r = copy.deepcopy(data['software'][0])
        r.update(id='fixture-dataset', kind='research-data', work_type='data-set', title={'ja': '検証用データ'})
        data['research_data'].append(r)
        rows = [f for f in profile.forms(data) if f['id'] == 'fixture-dataset']
        self.assertEqual({f['section'] for f in rows}, {'research_data', 'work'})

    def test_date_choice_is_applied_to_funding_and_researcher(self):
        data = sync.sources()['profile']
        by_id = {r['id']: r for r in data['funding']}
        self.assertEqual(by_id['jsps-startup-2026']['start_date'][:7], '2025-07')
        self.assertEqual(by_id['jsps-kiban-a-2026']['start_date'][:7], '2024-04')
        researcher = next(r for r in data['affiliations'] if r['id'] == 'tut-researcher')
        self.assertEqual(researcher['start_date'], '2025-05')


if __name__ == '__main__':
    unittest.main()
