import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from .availability import extract_availability
from .resumes import MAX_RESUME_TEXT, prepare_attachment, screen_resume


ZONE = ZoneInfo('Asia/Shanghai')
FEEDBACK_OPINIONS = ('建议推进', '待讨论', '不建议推进')
DURATION = timedelta(minutes=45)
COORDINATION_STAGES = ('awaiting_reply', 'needs_clarification', 'needs_approval', 'scheduled')
STAGES = {
    'screening': '简历初筛',
    'awaiting_business': '待业务确认',
    'awaiting_reply': '等待候选人回复',
    'needs_clarification': '待确认可用时间',
    'needs_approval': '邀请待确认',
    'scheduled': '已安排面试',
    'awaiting_feedback': '等待面试反馈',
    'complete': '评审简报已就绪',
    'not_advanced': '业务确认暂不进面',
}


class WorkflowError(Exception):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def new_case(name, job):
    return {
        'id': uuid4().hex,
        'name': name,
        'job': job,
        'stage': 'screening',
        'revision': 0,
        'reply': '',
        'interpretation': '',
        'draft': '',
        'proposals': [],
        'interview': None,
        'feedback_due': None,
        'feedback': {},
        'feedback_opinions': {},
        'interview_records': [],
        'reminders': {},
        'events': [],
        'profile': blank_profile(),
        'screenings': [],
        'business_reviews': [],
    }


def blank_profile():
    return {'email': '', 'phone': '', 'source': '', 'notes': '', 'resumes': [], 'attachments': []}


def current_resume(case):
    resumes = case['profile']['resumes']
    return resumes[-1] if resumes else {'version': 0, 'text': '', 'attachment_id': None}


def review_record(resume, now, job, model=None):
    if not resume['text'].strip():
        raise WorkflowError('请先上传可提取的简历，或在候选人档案中粘贴正文。')
    try:
        method, findings = screen_resume(resume['text'], job['role'], job['criteria'], model)
    except RuntimeError as error:
        raise WorkflowError(str(error), 503) from error
    return {'at': now.isoformat(timespec='seconds'), 'resume_version': resume['version'],
            'method': method, 'findings': findings}


def add_event(case, when, label, detail=''):
    case['events'].append({'at': when.isoformat(timespec='seconds'), 'label': label, 'detail': detail})


def slot_description(value):
    start = datetime.fromisoformat(value)
    end = start + DURATION
    weekday = '一二三四五六日'[start.weekday()]
    return f'{start.month}月{start.day}日（周{weekday}）{start:%H:%M}–{end:%H:%M}'


def invite_text(case, slot):
    heading = '面试改期确认' if case['interview'] else '一面邀请'
    job = case['job']
    return (
        f'{case["name"]}，你好！\n\n'
        f'这是{job["role"]}岗位的{heading}。时间为 {slot_description(slot)}（北京时间），预计 45 分钟。'
        f'面试官为{"、".join(job["interviewers"])}。\n\n如需调整时间，欢迎回复。'
    )


def slot_conflict(case, start, cases):
    reviewers = set(case['job']['interviewers'])
    for item in cases:
        if item['id'] == case['id'] or not item['interview']:
            continue
        if reviewers.isdisjoint(item['job']['interviewers']):
            continue
        booked = datetime.fromisoformat(item['interview']['start'])
        if start < booked + DURATION and booked < start + DURATION:
            return True
    return False


def available_slots(case, window, now, cases):
    options = []
    current = case['interview']['start'] if case['interview'] else None
    start = datetime.combine(window.day, window.start, ZONE)
    end = datetime.combine(window.day, window.end, ZONE)
    while start + DURATION <= end and len(options) < 2:
        if start > now and start.isoformat() != current and not slot_conflict(case, start, cases):
            options.append(start.isoformat())
        start += timedelta(minutes=30)
    return options


def record_reply(case, text, window, now, cases):
    case['reply'] = text
    case['proposals'] = available_slots(case, window, now, cases) if window else []
    if window:
        case['interpretation'] = (
            f'{window.source} · {window.day:%m月%d日} {window.start:%H:%M}–{window.end:%H:%M}（北京时间）'
        )
    else:
        case['interpretation'] = '这封回复里没有可确认的单一时间窗口。'

    add_event(case, now, '收到候选人回复', text)
    if case['proposals']:
        case['stage'] = 'needs_approval'
        if case['interview']:
            case['interpretation'] += ' · 在确认前保留原预约'
        case['draft'] = ''
        add_event(case, now, '生成待确认时段', '、'.join(slot_description(slot) for slot in case['proposals']))
    else:
        case['stage'] = 'needs_clarification'
        if window:
            case['interpretation'] += ' · 当前工作台内无可登记的时段'
        case['draft'] = (
            f'{case["name"]}，你好！为了安排一面，请回复另一个可用的具体日期和时间段（北京时间）。谢谢！'
        )
        add_event(case, now, '等待补充时间', case['interpretation'])



class Workflow:
    def __init__(self, db_path, model=None, clock=None, mode='production'):
        self.db_path = db_path
        self.model = model
        self.clock = clock or (lambda: datetime.now(ZONE))
        self.mode = mode
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS cases (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS attachments (id TEXT PRIMARY KEY, case_id TEXT NOT NULL, filename TEXT NOT NULL, data BLOB NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS workspace (id INTEGER PRIMARY KEY CHECK (id = 1), mode TEXT NOT NULL, job TEXT)')
            workspace = db.execute('SELECT mode FROM workspace WHERE id = 1').fetchone()
            if workspace is None:
                if db.execute('SELECT 1 FROM cases LIMIT 1').fetchone():
                    raise RuntimeError('这是旧版数据库。请使用独立的新版数据库，保留旧文件供查阅。')
                db.execute('INSERT INTO workspace VALUES (1, ?, NULL)', (mode,))
            elif workspace[0] != mode:
                raise RuntimeError('数据库属于另一种运行模式。请为工作区和演示各选一个数据库。')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.db_path, isolation_level=None)
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def load(db):
        cases = [json.loads(row[0]) for row in db.execute('SELECT payload FROM cases ORDER BY rowid')]
        for case in cases:
            case.setdefault('profile', blank_profile())
            case.setdefault('feedback_opinions', {})
            case.setdefault('interview_records', [])
            case.setdefault('screenings', [])
            case.setdefault('business_reviews', [])
        return cases

    @staticmethod
    def save(db, case):
        db.execute(
            'INSERT INTO cases VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET payload = excluded.payload',
            (case['id'], json.dumps(case, ensure_ascii=False)),
        )

    @staticmethod
    def job(db):
        raw = db.execute('SELECT job FROM workspace WHERE id = 1').fetchone()[0]
        return json.loads(raw) if raw else None

    def configure(self, payload):
        role = clean_text(payload.get('role'), 100, '岗位名称')
        team = clean_text(payload.get('team'), 100, '业务部门')
        names = clean_text(payload.get('interviewers'), 400, '面试官')
        interviewers = [part.strip() for part in re.split(r'[、,，\n]+', names) if part.strip()]
        if not 1 <= len(interviewers) <= 10 or len(interviewers) != len(set(interviewers)) or any(len(name) > 60 for name in interviewers):
            raise WorkflowError('请填写 1 至 10 位不重复的面试官。')
        criteria_text = clean_text(payload.get('criteria'), 3000, '初筛观察项')
        criteria = []
        for line in criteria_text.splitlines():
            if not line.strip():
                continue
            label, _, keywords = line.partition('|')
            label = clean_text(label, 100, '初筛项目')
            terms = [term.strip() for term in re.split(r'[,，、]', keywords) if term.strip()]
            criteria.append({'label': label, 'terms': terms or [label]})
        if not 1 <= len(criteria) <= 15 or len({item['label'] for item in criteria}) != len(criteria):
            raise WorkflowError('请填写 1 至 15 个名称不重复的初筛项目。')
        job = {'role': role, 'team': team, 'interviewers': interviewers, 'criteria': criteria, 'criteria_text': criteria_text}
        with self.connection() as db:
            db.execute('UPDATE workspace SET job = ? WHERE id = 1', (json.dumps(job, ensure_ascii=False),))

    def snapshot(self):
        with self.connection() as db:
            cases = self.load(db)
            job = self.job(db)
        now = self.clock()
        for case in cases:
            self.decorate(case, now)
        return {'job': job, 'stage_labels': STAGES, 'cases': cases, 'model': self.model, 'mode': self.mode,
                'feedback_opinions': FEEDBACK_OPINIONS}

    @staticmethod
    def decorate(case, now):
        case['options'] = [
            {'value': slot, 'label': slot_description(slot), 'message': invite_text(case, slot)}
            for slot in case['proposals']
        ]
        if case['interview']:
            case['interview']['label'] = slot_description(case['interview']['start'])
        case['overdue'] = bool(
            case['stage'] == 'awaiting_feedback' and case['feedback_due'] and datetime.fromisoformat(case['feedback_due']) < now
        )
        if case['stage'] == 'complete':
            parts = []
            if case['interview_records']:
                records = '\n\n'.join(record['content'] for record in case['interview_records'])
                parts.append(f'面试实录\n{records}')
            for name in case['job']['interviewers']:
                opinion = case['feedback_opinions'].get(name)
                label = f'{name}｜一面反馈' + (f' · {opinion}' if opinion else '')
                parts.append(f'{label}\n{case["feedback"][name]}')
            case['brief'] = '\n\n'.join(parts)

    def create(self, payload):
        name = clean_text(payload.get('name'), maximum=40, label='候选人姓名')
        attachment = uploaded_file(payload)
        now = self.clock()
        with self.connection() as db:
            job = self.job(db)
            if job is None:
                raise WorkflowError('请先保存招聘岗位设置。', 409)
            case = new_case(name, job)
            self.save_profile(db, case, payload, attachment, now)
            add_event(case, now, '已登记候选人')
            self.save(db, case)
        return case['id']

    def attachment(self, case_id, file_id):
        with self.connection() as db:
            row = db.execute('SELECT filename, data FROM attachments WHERE case_id = ? AND id = ?', (case_id, file_id)).fetchone()
        if row is None:
            raise WorkflowError('找不到这份简历原件。', 404)
        return row

    @staticmethod
    def save_profile(db, case, payload, attachment, now):
        profile = case['profile']
        for key, limit in {'email': 150, 'phone': 60, 'source': 120, 'notes': 3000}.items():
            if key in payload:
                profile[key] = clean_text(payload[key], limit, '候选人档案字段', allow_empty=True)
        previous = current_resume(case)
        text = clean_text(payload.get('resume_text', previous['text']), MAX_RESUME_TEXT, '简历正文', allow_empty=True)
        if attachment and text == previous['text']:
            text = attachment['text']
        if not attachment and text == previous['text']:
            return
        at = now.isoformat(timespec='seconds')
        attachment_id = previous['attachment_id']
        if attachment:
            attachment_id = uuid4().hex
            db.execute('INSERT INTO attachments VALUES (?, ?, ?, ?)',
                       (attachment_id, case['id'], attachment['filename'], attachment['content']))
            profile['attachments'].append({'id': attachment_id, 'name': attachment['filename'], 'at': at,
                                           'status': attachment['status']})
        profile['resumes'].append({'at': at, 'version': previous['version'] + 1, 'text': text, 'attachment_id': attachment_id})
        if case['stage'] == 'awaiting_business':
            case['business_reviews'][-1]['decision'] = {'kind': 'superseded', 'at': at, 'note': '简历版本已更新，需重新提交。'}
            case['stage'] = 'screening'
            add_event(case, now, '简历更新，已返回初筛')

    @staticmethod
    def checked_case(cases, case_id, revision):
        case = next((item for item in cases if item['id'] == case_id), None)
        if not case:
            raise WorkflowError('找不到候选人记录。', 404)
        if type(revision) is not int or revision != case['revision']:
            raise WorkflowError('记录已更新，请查看最新状态后重试。', 409)
        return case

    def act(self, case_id, payload):
        action = payload.get('action')
        if not isinstance(action, str):
            raise WorkflowError('请选择一个操作。')
        now = self.clock()
        prepared = None
        if action == 'reply':
            text = clean_text(payload.get('text'), maximum=1500, label='候选人回复')
            try:
                prepared = (text, extract_availability(text, now.date(), self.model))
            except RuntimeError as error:
                raise WorkflowError(str(error), 503) from error
        elif action == 'profile':
            prepared = uploaded_file(payload)
        elif action == 'screen':
            with self.connection() as db:
                case = self.checked_case(self.load(db), case_id, payload.get('revision'))
            if case['stage'] != 'screening':
                raise WorkflowError('当前候选人处于其他流程阶段。', 409)
            prepared = review_record(current_resume(case), now, case['job'], self.model)

        with self.connection() as db:
            cases = self.load(db)
            case = self.checked_case(cases, case_id, payload.get('revision'))
            self.apply(db, case, action, payload, prepared, now, cases)
            case['revision'] += 1
            self.save(db, case)

    @staticmethod
    def apply(db, case, action, payload, prepared, now, cases):
        stage = case['stage']
        if action == 'profile':
            Workflow.save_profile(db, case, payload, prepared, now)
            add_event(case, now, '更新候选人档案')
            return
        if action == 'screen' and stage == 'screening':
            case['screenings'].append(prepared)
            add_event(case, now, '已保存简历初筛结果', prepared['method'])
            return
        if action == 'business_request' and stage == 'screening':
            if not case['screenings'] or case['screenings'][-1]['resume_version'] != current_resume(case)['version']:
                raise WorkflowError('请先对当前简历运行初筛。')
            note = clean_text(payload.get('text'), 2000, 'HR 初筛意见')
            team = clean_text(payload.get('team', case['job']['team']), 100, '业务部门')
            case['business_reviews'].append({'at': now.isoformat(timespec='seconds'), 'screening_note': note,
                                              'team': team, 'decision': None, 'resume_version': current_resume(case)['version']})
            case['stage'] = 'awaiting_business'
            add_event(case, now, '已登记业务确认任务', team)
            return
        if action == 'business_decide' and stage == 'awaiting_business':
            decisions = {'approve': ('awaiting_reply', '业务确认进入一面'),
                         'revise': ('screening', '业务退回初筛补充'),
                         'decline': ('not_advanced', '业务确认暂不进面')}
            kind = payload.get('decision')
            if not isinstance(kind, str) or kind not in decisions:
                raise WorkflowError('请选择业务处理结论。')
            reviewer = clean_text(payload.get('reviewer'), 80, '业务确认人')
            note = clean_text(payload.get('text'), 2000, '业务意见')
            case['business_reviews'][-1]['decision'] = {
                'kind': kind, 'reviewer': reviewer, 'note': note, 'at': now.isoformat(timespec='seconds'),
            }
            case['stage'], label = decisions[kind]
            add_event(case, now, label, f'{reviewer} · {note}')
            return
        if action == 'reply' and stage in COORDINATION_STAGES:
            record_reply(case, *prepared, now, cases)
            return
        if (action == 'approve' and stage == 'needs_approval') or (action == 'schedule' and stage in COORDINATION_STAGES):
            if action == 'approve':
                slot = payload.get('slot')
                if slot not in case['proposals']:
                    raise WorkflowError('请选择候选时段。')
                start = datetime.fromisoformat(slot)
            else:
                start = parse_manual_slot(payload.get('slot'))
                slot = start.isoformat()
            if case['interview'] and case['interview']['start'] == slot:
                raise WorkflowError('该时段已登记。', 409)
            if slot_conflict(case, start, cases):
                raise WorkflowError('该时段与工作台已登记的面试冲突。', 409)
            if start <= now:
                raise WorkflowError('该时段已过去，请选择将来的时间。', 409)
            message = invite_text(case, slot)
            existing = case['interview']
            case['interview'] = {
                'id': existing['id'] if existing else f'interview-{case["id"]}',
                'start': slot,
                'revision': existing['revision'] + 1 if existing else 1,
            }
            case.update(stage='scheduled', proposals=[], draft=message)
            add_event(case, now, '已登记面试改期' if existing else '已登记面试时间', slot_description(slot))
            return
        if action == 'clarify' and stage == 'needs_clarification':
            add_event(case, now, '已记录联系候选人确认时间', case['draft'])
            case.update(stage='awaiting_reply', draft='')
            return
        if action == 'held' and stage == 'scheduled':
            record_interview(case, payload, now)
            case['stage'] = 'awaiting_feedback'
            case['feedback_due'] = (now + timedelta(days=1)).isoformat()
            add_event(case, now, '面试已完成，等待反馈')
            return
        if action == 'interview_record' and stage in ('awaiting_feedback', 'complete'):
            record_interview(case, payload, now)
            return
        if action in ('feedback', 'remind') and stage == 'awaiting_feedback':
            reviewer = payload.get('reviewer')
            interviewers = case['job']['interviewers']
            if reviewer not in interviewers or reviewer in case['feedback']:
                raise WorkflowError('请选择一位尚未提交反馈的面试官。')
            if action == 'remind':
                if case['reminders'].get(reviewer) == now.date().isoformat():
                    raise WorkflowError('今天已经提醒过这位面试官。', 409)
                case['reminders'][reviewer] = now.date().isoformat()
                add_event(case, now, '已记录反馈提醒', reviewer)
            else:
                case['feedback'][reviewer] = clean_text(payload.get('text'), maximum=3000, label='面试反馈')
                opinion = payload.get('opinion')
                if opinion not in FEEDBACK_OPINIONS:
                    raise WorkflowError('请选择面试官意见。')
                case['feedback_opinions'][reviewer] = opinion
                add_event(case, now, f'{reviewer} 已提交反馈')
                if all(name in case['feedback'] for name in interviewers):
                    case['stage'] = 'complete'
                    add_event(case, now, '评审简报已就绪')
            return
        raise WorkflowError('当前阶段无法执行这项操作。', 409)


def parse_manual_slot(value):
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', value):
        try:
            return datetime.fromisoformat(value).replace(tzinfo=ZONE)
        except ValueError:
            pass
    raise WorkflowError('请输入有效的面试日期和时间（北京时间）。')


def uploaded_file(payload):
    if 'attachment' not in payload:
        return None
    try:
        return prepare_attachment(payload['attachment'])
    except ValueError as error:
        raise WorkflowError(str(error)) from error


def record_interview(case, payload, now):
    content = clean_text(payload.get('text'), maximum=10000, label='面试详细记录')
    case['interview_records'].append({'at': now.isoformat(timespec='seconds'), 'content': content})
    add_event(case, now, '已保存面试详细记录')


def clean_text(value, maximum, label, allow_empty=False):
    if not isinstance(value, str) or (not allow_empty and not value.strip()) or len(value.strip()) > maximum:
        raise WorkflowError(f'请填写{label}，限 {maximum} 字。')
    return value.strip()
