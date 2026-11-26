import base64
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from hr_workflow.resumes import screen_resume
from hr_workflow.workflow import ZONE, Workflow, WorkflowError


FIXED_TIME = datetime(2026, 11, 26, 10, tzinfo=ZONE)
SETTINGS = {'role': '测试岗位', 'team': '测试部门', 'interviewers': '评审甲、评审乙',
            'criteria': '编程经验 | Python, Rust\n实验记录 | 对照, 测试'}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'workspace.sqlite3'
        self.store = Workflow(self.path, clock=lambda: FIXED_TIME)

    def candidate(self, case_id):
        return next(item for item in self.store.snapshot()['cases'] if item['id'] == case_id)

    def act(self, case_id, action, **payload):
        self.store.act(case_id, {'action': action, 'revision': self.candidate(case_id)['revision'], **payload})

    def request_business_review(self, case_id):
        self.act(case_id, 'screen')
        self.act(case_id, 'business_request', text='请核对工作样本。')

    def advance_to_scheduling(self, case_id):
        self.request_business_review(case_id)
        self.act(case_id, 'business_decide', decision='approve', reviewer='业务复核员', text='同意进入一面。')

    def test_default_database_has_no_job_or_sample_records(self):
        snapshot = self.store.snapshot()
        self.assertIsNone(snapshot['job'])
        self.assertEqual(snapshot['cases'], [])
        with self.assertRaisesRegex(WorkflowError, '岗位设置'):
            self.store.create({'name': '测试候选人'})
        self.store.configure(SETTINGS)
        self.assertEqual(self.store.snapshot()['cases'], [])

    def test_demo_and_production_modes_cannot_share_a_database(self):
        with self.assertRaisesRegex(RuntimeError, '另一种运行模式'):
            Workflow(self.path, mode='demo')
        demo = Path(self.path.parent) / 'demo.sqlite3'
        Workflow(demo, mode='demo')
        with self.assertRaisesRegex(RuntimeError, '另一种运行模式'):
            Workflow(demo)

    def test_full_flow_keeps_document_and_records(self):
        self.store.configure(SETTINGS)
        document = '使用 Python；记录了对照实验。'.encode()
        case_id = self.store.create({'name': '测试候选人', 'attachment': {
            'name': 'resume.txt', 'data': base64.b64encode(document).decode(),
        }})
        self.request_business_review(case_id)
        with self.assertRaisesRegex(WorkflowError, '当前阶段'):
            self.act(case_id, 'schedule', slot='2026-12-03T14:00')
        self.act(case_id, 'business_decide', decision='approve', reviewer='业务复核员', text='邀请候选人。')
        self.act(case_id, 'reply', text='下周四下午可以，三点前最好。')
        self.act(case_id, 'approve', slot=self.candidate(case_id)['options'][0]['value'])
        first = self.candidate(case_id)['interview']
        self.act(case_id, 'schedule', slot='2026-12-04T14:00')
        self.assertEqual(self.candidate(case_id)['interview']['id'], first['id'])
        self.act(case_id, 'held', text='现场说明了对照实验。')
        self.act(case_id, 'feedback', reviewer='评审甲', opinion='建议推进', text='说明具体。')
        self.act(case_id, 'feedback', reviewer='评审乙', opinion='待讨论', text='需补充一个例子。')
        self.store = Workflow(self.path, clock=lambda: FIXED_TIME)
        record = self.candidate(case_id)
        self.assertEqual(record['stage'], 'complete')
        self.assertIn('现场说明了对照实验', record['brief'])
        self.assertIn('评审乙｜一面反馈 · 待讨论', record['brief'])
        self.assertEqual(self.store.attachment(case_id, record['profile']['attachments'][0]['id'])[1], document)

    def test_manual_scheduling_blocks_overlaps_across_shared_interviewers(self):
        self.store.configure(SETTINGS)
        first = self.store.create({'name': '测试甲', 'resume_text': '使用 Python。'})
        second = self.store.create({'name': '测试乙', 'resume_text': '使用 Rust。'})
        for case_id in (first, second):
            self.advance_to_scheduling(case_id)
        self.act(first, 'schedule', slot='2026-12-03T14:00')
        with self.assertRaisesRegex(WorkflowError, '冲突'):
            self.act(second, 'schedule', slot='2026-12-03T14:30')
        self.act(second, 'schedule', slot='2026-12-03T14:45')

    def test_job_updates_leave_existing_cases_and_old_reviews_intact(self):
        self.store.configure(SETTINGS)
        case_id = self.store.create({'name': '测试候选人', 'resume_text': '使用 Python。'})
        self.request_business_review(case_id)
        self.store.configure({**SETTINGS, 'role': '后来设置的岗位', 'interviewers': '另一评审'})
        self.act(case_id, 'profile', resume_text='使用 Rust。')
        case = self.candidate(case_id)
        self.assertEqual(case['stage'], 'screening')
        self.assertEqual(case['job']['interviewers'], ['评审甲', '评审乙'])
        self.assertEqual(case['business_reviews'][0]['decision']['kind'], 'superseded')
        self.assertEqual(case['screenings'][0]['resume_version'], 1)
        self.assertEqual(len(case['profile']['resumes']), 2)

    def test_model_results_keep_only_verifiable_quotes(self):
        criteria = [{'label': '编程经验', 'terms': ['Python']}, {'label': '实验', 'terms': ['对照']}]
        result = {'findings': [{'key': '1', 'quote': '使用 Python'}, {'key': '2', 'quote': '编造指标'}]}
        with patch('hr_workflow.resumes.chat_json', return_value=result):
            method, findings = screen_resume('使用 Python。', '测试岗位', criteria, 'test-model')
        self.assertEqual(method, 'AI 初筛 · test-model')
        self.assertEqual([finding['quote'] for finding in findings], ['使用 Python', ''])
