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
        self.assertEqual(by_id['jsps-startup-2026']['start_date'], '2025-07')
        self.assertEqual(by_id['jsps-kiban-a-2026']['start_date'], '2024-04')
        researcher = next(r for r in data['affiliations'] if r['id'] == 'tut-researcher')
        self.assertEqual(researcher['start_date'], '2025-05')


if __name__ == '__main__':
    unittest.main()
