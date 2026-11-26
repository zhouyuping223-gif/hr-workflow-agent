from datetime import datetime, time, timedelta

from hr_workflow.app import options, serve
from hr_workflow.availability import parse_reply
from hr_workflow.workflow import (
    ZONE,
    Workflow,
    add_event,
    current_resume,
    new_case,
    record_reply,
    review_record,
    slot_description,
)


DEMO_JOB = {
    'role': '后端开发工程师',
    'team': '后端用人组',
    'interviewers': '周宁、顾遥',
    'criteria': '后端开发与接口 | 后端,接口,FastAPI\n数据库与数据处理 | SQL,数据库\n工程交付与验证 | 测试,部署,监控',
}


def fixtures(job, now):
    names = ['许晨曦', '梁乔', '林一帆', '陈若溪', '沈知远']
    screening, business, invitation, reschedule, feedback = [new_case(name, job) for name in names]
    for candidate, text in (
        (screening, '使用 FastAPI 开发订单接口。\n负责 PostgreSQL 查询优化和回归测试。'),
        (business, '负责后端服务和支付接口。\n使用 MySQL 维护交易记录。\n编写接口测试并参与灰度部署。'),
    ):
        candidate['profile']['source'] = '演示投递'
        candidate['profile']['resumes'].append({'version': 1, 'at': now.isoformat(), 'text': text, 'attachment_id': None})
        add_event(candidate, now - timedelta(hours=2), '已登记候选人')
    business['screenings'].append(review_record(current_resume(business), now, job))
    business['business_reviews'].append({'at': now.isoformat(), 'team': job['team'], 'resume_version': 1,
                                        'screening_note': '请确认面试，并重点了解支付服务的个人职责。', 'decision': None})
    business['stage'] = 'awaiting_business'
    add_event(business, now, '已登记业务确认任务', job['team'])

    next_monday = now.date() + timedelta(days=7 - now.weekday())
    original = datetime.combine(next_monday, time(11), ZONE).isoformat()
    reschedule['interview'] = {'id': f'interview-{reschedule["id"]}', 'start': original, 'revision': 1}
    add_event(reschedule, now - timedelta(hours=1), '已登记面试时间', slot_description(original))
    for candidate, message in (
        (invitation, '下周四下午可以，三点前最好。'),
        (reschedule, '原时间有冲突，改到下周二上午可以吗？'),
    ):
        add_event(candidate, now - timedelta(hours=2), '业务确认进入一面')
        record_reply(candidate, message, parse_reply(message, now.date()), now, [invitation, reschedule])

    past = datetime.combine(now.date() - timedelta(days=2), time(14), ZONE)
    feedback['stage'] = 'awaiting_feedback'
    feedback['interview'] = {'id': f'interview-{feedback["id"]}', 'start': past.isoformat(), 'revision': 1}
    feedback['feedback_due'] = (past + timedelta(days=1)).isoformat()
    interviewer = job['interviewers'][0]
    feedback['feedback'][interviewer] = '展示了同一负载下的两组结果。'
    feedback['feedback_opinions'][interviewer] = '待讨论'
    feedback['interview_records'].append({'at': past.isoformat(), 'content': '讨论了批处理的职责、取舍和超时处理。'})
    add_event(feedback, past, '面试已完成，等待反馈')
    return [screening, business, invitation, reschedule, feedback]


def main():
    parser = options('运行隔离的招聘演示', 8766, 'demo.sqlite3')
    args = parser.parse_args()
    try:
        workflow = Workflow(args.db, model=args.ollama_model, mode='demo')
    except RuntimeError as error:
        parser.error(str(error))
    if workflow.snapshot()['job'] is None:
        workflow.configure(DEMO_JOB)
    with workflow.connection() as db:
        if not workflow.load(db):
            for case in fixtures(workflow.job(db), workflow.clock()):
                workflow.save(db, case)
    serve(workflow, args.port)


if __name__ == '__main__':
    main()
