import copy
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import publications as pubs
import research_profile as profile
import research_sync as sync


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.data = sync.sources()
        self.policy = pubs.read(sync.ROOT / '.github/sync/policy.json')
        self.state = {'schema_version': 1, 'observations': {}}
        self.form = next(f for f in sync.forms(self.data) if f['key'] == 'orcid:employment:waseda-research-associate')
        self.timestamp = dt.datetime.now(dt.timezone.utc).isoformat()

    def observation(self, status='found', fields=None):
        x = {'status': status, 'account': self.data['publications']['owner']['orcid'],
             'observed_at': self.timestamp, 'evidence': 'test fixture: not an actual observation'}
        if status == 'found':
            x.update(remote_id='123', before=fields or copy.deepcopy(self.form['fields']))
        return x

    def plan(self):
        return sync.prepare(self.data, self.state, self.policy, 'a' * 40)

    def proof(self, request):
        return {'pull_request': {'merged': True, 'number': 99, 'html_url': 'https://github.com/getpa/www.getpa.net/pull/99',
                    'merge_commit_sha': 'c' * 40, 'user': {'login': 'github-actions[bot]'},
                    'base': {'ref': 'master', 'repo': {'full_name': self.policy['repository'], 'default_branch': 'master'}},
                    'head': {'ref': 'codex/research-sync-test', 'sha': 'b' * 40,
                             'repo': {'full_name': self.policy['repository']}}},
                'reviews': [{'id': 1, 'html_url': 'https://github.com/getpa/www.getpa.net/pull/99#pullrequestreview-1',
                             'user': {'login': 'getpa'}, 'state': 'APPROVED', 'commit_id': 'b' * 40,
                             'submitted_at': self.timestamp}],
                'files': [{'filename': f, 'status': 'added'} for f in self.policy['request_files']],
                'approved_request': copy.deepcopy(request)}

    def ready(self):
        self.data['profile']['careers'][0]['organization_address'] = {'city': 'fixture city', 'country': 'JP'}
        self.form = next(f for f in sync.forms(self.data) if f['key'] == self.form['key'])
        self.state['observations'][self.form['key']] = self.observation('absent')
        plan = self.plan()
        return plan, sync.handoff(plan, self.proof(plan), self.data, self.state, self.policy)

    def test_no_observation_never_assumes_absence(self):
        p = self.plan()
        self.assertFalse(p['operations'])
        self.assertEqual(len(p['blocked']), len(sync.forms(self.data)))

    def test_found_equal_is_unchanged_absent_is_add(self):
        self.state['observations'][self.form['key']] = self.observation()
        self.assertIn(self.form['key'], self.plan()['unchanged'])
        self.data['profile']['careers'][0]['organization_address'] = None
        self.state['observations'][self.form['key']] = self.observation('absent')
        # A new employment item also needs the organisation's city/country.
        self.assertFalse(self.plan()['operations'])
        self.data['profile']['careers'][0]['organization_address'] = {'city': 'fixture city', 'country': 'JP'}
        self.assertEqual(self.plan()['operations'][0]['action'], 'add')

    def test_found_difference_is_update_with_observed_id(self):
        before = copy.deepcopy(self.form['fields'])
        before['role'] = '変更前'
        self.state['observations'][self.form['key']] = self.observation(fields=before)
        operation = self.plan()['operations'][0]
        self.assertEqual(operation['remote_id'], '123')
        self.assertEqual(operation['changes']['role']['before'], '変更前')

    def test_expired_and_wrong_account_observations_are_blocked(self):
        obs = self.observation('absent')
        obs['observed_at'] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=8)).isoformat()
        self.state['observations'][self.form['key']] = obs
        self.assertFalse(self.plan()['operations'])
        obs['observed_at'] = self.timestamp
        obs['account'] = 'someone else'
        self.assertFalse(self.plan()['operations'])

    def test_merged_bot_pr_current_owner_approval_produces_handoff(self):
        plan, handoff = self.ready()
        self.assertEqual(handoff['status'], 'ready')
        self.assertEqual(handoff['operations'], plan['operations'])
        self.assertEqual(handoff['approval']['approved_by'], 'getpa')

    def test_unmerged_self_authored_wrong_reviewer_stale_head_and_extra_files_rejected(self):
        plan, _ = self.ready()
        for mutate in [
                lambda x: x['pull_request'].update(merged=False),
                lambda x: x['pull_request']['user'].update(login='getpa'),
                lambda x: x['reviews'][0]['user'].update(login='stranger'),
                lambda x: x['reviews'][0].update(commit_id='stale'),
                lambda x: x['files'].append({'filename': 'scripts/backdoor.py', 'status': 'added'}),
                lambda x: x['pull_request']['head']['repo'].update(full_name='other/fork')]:
            proof = self.proof(plan)
            mutate(proof)
            with self.subTest(proof=proof), self.assertRaises(ValueError):
                sync.handoff(plan, proof, self.data, self.state, self.policy)

    def test_dismissed_or_changes_requested_review_cancels_approval(self):
        plan, _ = self.ready()
        for state in ('DISMISSED', 'CHANGES_REQUESTED'):
            proof = self.proof(plan)
            proof['reviews'].append({**proof['reviews'][0], 'state': state,
                                     'submitted_at': '2099-01-01T00:00:00+00:00'})
            with self.assertRaises(ValueError):
                sync.handoff(plan, proof, self.data, self.state, self.policy)

    def test_comment_after_approval_does_not_cancel_it(self):
        plan, _ = self.ready()
        proof = self.proof(plan)
        proof['reviews'].append({**proof['reviews'][0], 'state': 'COMMENTED',
                                 'submitted_at': '2099-01-01T00:00:00+00:00'})
        self.assertEqual(sync.handoff(plan, proof, self.data, self.state, self.policy)['status'], 'ready')

    def test_local_data_state_or_request_drift_requires_new_approval(self):
        plan, _ = self.ready()
        data = copy.deepcopy(self.data)
        data['profile']['careers'][0]['role']['ja'] = '変更後'
        with self.assertRaises(ValueError):
            sync.handoff(plan, self.proof(plan), data, self.state, self.policy)
        modified = copy.deepcopy(plan)
        modified['operations'][0]['remote_id'] = 'another record'
        modified = sync.seal(modified)
        with self.assertRaises(ValueError):
            sync.validate_request(modified, self.data, self.state, self.policy)
        proof = self.proof(plan)
        proof['approved_request']['plan_hash'] = 'different'
        with self.assertRaises(ValueError):
            sync.handoff(plan, proof, self.data, self.state, self.policy)

    def test_partial_result_records_only_verified_items(self):
        plan, handoff = self.ready()
        result = {'plan_hash': plan['plan_hash'], 'items': [{'key': self.form['key'], 'status': 'failed'}]}
        unchanged = sync.record_result(plan, handoff, result, self.state, self.policy)
        self.assertEqual(unchanged, self.state)
        result['items'][0].update(status='verified', remote_id='new-id', verified_at=self.timestamp,
                                  evidence='test fixture saved-page evidence', after=self.form['fields'])
        recorded = sync.record_result(plan, handoff, result, self.state, self.policy)
        self.assertEqual(recorded['observations'][self.form['key']]['remote_id'], 'new-id')
        result['items'][0]['after'] = {'organization': {'ja': '不一致'}}
        with self.assertRaises(ValueError):
            sync.record_result(plan, handoff, result, self.state, self.policy)

    def test_observe_rejects_fabricated_absence_and_naive_timestamps(self):
        obs = self.observation('absent')
        incoming = {'observations': {self.form['key']: obs}}
        obs['before'] = {'role': 'existing'}
        with self.assertRaises(ValueError):
            sync.observe(self.data, self.state, self.policy, incoming)
        obs.pop('before')
        obs['observed_at'] = '2026-12-11T12:00:00'
        with self.assertRaises(ValueError):
            sync.observe(self.data, self.state, self.policy, incoming)

    def test_no_duplicate_orcid_employment_for_current_affiliation(self):
        forms = sync.forms(self.data)
        waseda = [f for f in forms if f['service'] == 'orcid' and f['section'] == 'employment'
                  and f['id'] == 'waseda-research-associate']
        self.assertEqual(len(waseda), 1)
        self.assertFalse(any(f['service'] == 'orcid' and 'lab' in f['id'] for f in forms))

    def test_profile_site_reproduces_cv_and_shared_career_edits_update_affiliation(self):
        self.assertFalse(profile.site(self.data['profile'], check=True))
        data = copy.deepcopy(self.data['profile'])
        data['careers'][0]['role']['ja'] = '新しい職名'
        affiliation = next(p for p in data['affiliations'] if p.get('career_ref'))
        self.assertIn('新しい職名', profile.render(affiliation, data, 'affiliations'))

    def test_unknown_funding_amount_does_not_clear_remote_amount(self):
        self.assertNotIn('amount', sync.compare({'amount': None}, {'amount': 100000}))

    def test_profile_edit_updates_cv_and_homepage_from_same_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / '_pages').mkdir()
            for name in ('cv.md', 'about.md'):
                (root / '_pages' / name).write_text((profile.ROOT / '_pages' / name).read_text(), encoding='utf-8')
            data = copy.deepcopy(self.data['profile'])
            data['careers'][0]['role'] = {'ja': '新しい職名', 'en': 'New role'}
            with patch.object(profile, 'ROOT', root):
                self.assertTrue(profile.site(data))
                self.assertIn('新しい職名', (root / '_pages/cv.md').read_text())
                self.assertIn('新しい職名', (root / '_pages/about.md').read_text())
                self.assertIn('New role', (root / '_pages/about.md').read_text())
                self.assertFalse(profile.site(data, check=True))

    def test_unspecified_activity_mapping_cannot_be_enabled_silently(self):
        data = copy.deepcopy(self.data['profile'])
        item = next(x for x in data['careers'] if x['kind'] == 'registration-event')
        item['export_enabled'] = True
        with self.assertRaises(ValueError):
            profile.forms(data)


if __name__ == '__main__':
    unittest.main()
