import copy
import csv
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location('publications', Path(__file__).parents[1] / 'scripts/publications.py')
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


class PublicationsTest(unittest.TestCase):
    def setUp(self):
        self.data = m.load_data()
        self.p = copy.deepcopy(next(p for p in self.data['publications'] if p['id'] == '2026-jssej-steam'))
        self.p['researchmap'].pop('id', None)
        self.p.pop('orcid', None)  # Fixture represents a work with no saved external IDs.

    def snapshot(self, service='researchmap', fields=None, complete=True):
        return {'schema_version': 1, 'service': service, 'account': 'test', 'complete': complete,
                'categories': ['published_papers', 'misc'],
                'records': [{'remote_id': '123', 'fields': fields or m.desired(self.p, service)}]}

    def test_japanese_roundtrip_csv_and_bibtex(self):
        rows = list(csv.reader(io.StringIO(m.rm_csv(self.p))))
        self.assertEqual(rows[0], ['published_papers'])
        values = dict(zip(rows[1], rows[2]))
        self.assertEqual(values['タイトル(日本語)'], self.p['title'])
        self.assertEqual(values['著者(日本語)'].split(','), self.p['authors'])
        self.assertEqual(values['ID'], 'null')
        self.assertIn(self.p['title'], m.bibtex(self.p, self.data['owner']))

    def test_csv_native_snapshot_and_update_by_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'export.csv'
            path.write_text(m.rm_csv(self.p, 'update', '123'), encoding='utf-8')
            snap = m.csv_snapshot([path], 'me', True)
            status, _, _ = m.match(self.p, snap, 'researchmap')
            self.assertEqual(status, 'unchanged')
            self.p['title'] += ' 改訂'
            self.assertEqual(m.match(self.p, snap, 'researchmap')[0], 'update')
            output = m.rm_csv(self.p, 'update', '123')
            self.assertIn('update,doc,123', output)
            self.assertNotIn('公開の有無', output)
            self.assertNotIn('査読の有無', output)

    def test_missing_and_partial_snapshots_are_not_adds(self):
        self.assertEqual(m.match(self.p, None, 'orcid')[0], 'unknown')
        snap = self.snapshot('orcid', complete=False)
        snap['records'] = []
        self.assertEqual(m.match(self.p, snap, 'orcid')[0], 'unknown')
        snap['complete'] = True
        self.assertEqual(m.match(self.p, snap, 'orcid')[0], 'add')

    def test_researchmap_completeness_is_per_category(self):
        snap = self.snapshot()
        snap['categories'] = ['misc']
        snap['records'] = []
        self.assertEqual(m.match(self.p, snap, 'researchmap')[0], 'unknown')

    def test_duplicate_doi_is_conflict(self):
        snap = self.snapshot()
        snap['records'].append({'remote_id': '456', 'fields': m.desired(self.p, 'researchmap')})
        self.assertEqual(m.match(self.p, snap, 'researchmap')[0], 'conflict')

    def test_same_title_different_doi_is_conflict(self):
        snap = self.snapshot()
        snap['records'][0]['fields']['doi'] = '10.1234/other'
        self.assertEqual(m.match(self.p, snap, 'researchmap')[0], 'conflict')

    def test_category_mismatch_is_conflict(self):
        snap = self.snapshot()
        snap['records'][0]['fields']['category'] = 'misc'
        self.assertEqual(m.match(self.p, snap, 'researchmap')[0], 'conflict')

    def test_missing_saved_id_is_conflict(self):
        self.p['researchmap']['id'] = 'not-present'
        self.assertEqual(m.match(self.p, self.snapshot(), 'researchmap')[0], 'conflict')

    def test_similar_titles_are_reviewed_before_insert(self):
        snap = self.snapshot()
        snap['records'][0]['fields']['title'] += '（改訂）'
        snap['records'][0]['fields']['doi'] = ''
        self.assertEqual(m.match(self.p, snap, 'researchmap')[0], 'conflict')

    def test_empty_doi_never_clears_external_doi(self):
        self.assertEqual(m.differences({'doi': ''}, {'doi': '10.1234/abc'}), {})

    def test_more_precise_external_date_is_preserved(self):
        self.assertEqual(m.differences({'publication_date': '2026'}, {'publication_date': '2026-06-15'}), {})

    def test_bilingual_csv_matches_english_title_without_doi(self):
        p = copy.deepcopy(self.p)
        p.update(title='English translation', language='en', doi='')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'export.csv'
            path.write_text('published_papers\nID,タイトル(日本語),タイトル(英語),出版年月,掲載種別\n'
                            '12,和文原題,English translation,2026,scientific_journal\n', encoding='utf-8')
            snap = m.csv_snapshot([path], 'me', True)
            status, candidates, _ = m.match(p, snap, 'researchmap')
            self.assertEqual(status, 'update')
            self.assertEqual(candidates[0]['fields']['title'], p['title'])
            self.assertNotIn('title', m.differences(m.desired(p, 'researchmap'), candidates[0]['fields']))

    def test_structured_changes_regenerate_site_citation(self):
        self.assertEqual(m.site_citation(self.p), self.p['legacy_citation'])
        self.p['title'] = '新しい題名'
        self.p['authors'] = ['著者 A', '著者 B']
        citation = m.site_citation(self.p)
        self.assertIn('新しい題名', citation)
        self.assertIn('著者 A, 著者 B', citation)
        self.assertNotEqual(citation, self.p['legacy_citation'])

    def test_invalid_account_snapshot_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'snapshot.json'
            path.write_text(m.dump(self.snapshot()), encoding='utf-8')
            with self.assertRaises(ValueError):
                m.snapshot_load(path, 'researchmap', 'someone-else')

    def test_orcid_full_work_normalization_retains_source(self):
        work = {'put-code': 123, 'title': {'title': {'value': self.p['title']}},
                'publication-date': {'year': {'value': '2026'}, 'month': {'value': '2'}},
                'type': 'journal-article', 'source': {'source-name': {'value': 'Crossref'}},
                'external-ids': {'external-id': [
                    {'external-id-type': 'doi', 'external-id-value': '10.1234/PARENT', 'external-id-relationship': 'part-of'},
                    {'external-id-type': 'doi', 'external-id-value': 'https://doi.org/10.1234/SELF', 'external-id-relationship': 'self'}]}}
        snap = m.orcid_snapshot([work], 'me')
        record = snap['records'][0]
        self.assertFalse(snap['complete'])
        self.assertEqual(record['fields']['doi'], '10.1234/self')
        self.assertEqual(record['fields']['publication_date'], '2026-02')
        self.assertEqual(record['source']['source-name']['value'], 'Crossref')

    def test_approval_hash_blocks_edited_data_and_unresolved_entries(self):
        plan = m.make_plan(self.data, {s: None for s in m.SERVICES})
        changed = copy.deepcopy(self.data)
        changed['publications'][0]['title'] += 'changed'
        with self.assertRaises(ValueError):
            m.verify_plan(plan, changed)
        approval = {'plan_hash': plan['plan_hash'], 'approved_by': 'test',
                    'evidence': 'fixture only', 'keys': [plan['entries'][0]['key']]}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                m.bundle(self.data, plan, approval, Path(tmp) / 'bundle')

    def test_bundle_contains_only_approved_adds_and_manual_orcid_updates(self):
        data = copy.deepcopy(self.data)
        data['publications'] = [self.p]
        snap = self.snapshot('orcid')
        snap['records'][0]['fields']['title'] = 'Old title'
        plan = m.make_plan(data, {'orcid': snap, 'researchmap': None})
        approval = {'plan_hash': plan['plan_hash'], 'approved_by': 'test fixture',
                    'evidence': 'test fixture', 'keys': ['orcid:' + self.p['id']]}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'bundle'
            m.bundle(data, plan, approval, out)
            self.assertEqual(list(out.rglob('*.bib')), [])
            manual = m.read(out / 'orcid/manual-updates.json')
            self.assertEqual(manual[0]['status'], 'update')
            m.receipt(out, approval['keys'], 'fixture observed result', Path(tmp) / 'receipt.json')
            (out / 'orcid/manual-updates.json').write_text('tampered')
            with self.assertRaises(ValueError):
                m.receipt(out, approval['keys'], 'fixture', Path(tmp) / 'bad.json')

    def test_bibtex_special_characters_and_literal_names(self):
        self.p['title'] = '和文 {A & B}_50% $x$ #1'
        bib = m.bibtex(self.p, self.data['owner'])
        self.assertIn(r'和文 \{A \& B\}\_50\% \$x\$ \#1', bib)
        self.assertIn('author = {{森田 裕介} and {内山 慎太郎}', bib)

    def test_site_is_reproducible(self):
        self.assertEqual(m.generate_site(self.data, check=True), [])


if __name__ == '__main__':
    unittest.main()
