'use strict';

let dashboard;
let selectedId;
let activeFilter = 'all';
let detailTab = 'workflow';
let busy = false;

const filters = [
  ['all', '全部', () => true],
  ['screening', '待初筛', item => item.stage === 'screening'],
  ['business', '业务确认', item => item.stage === 'awaiting_business'],
  ['scheduling', '待协调', item => ['awaiting_reply', 'needs_clarification', 'needs_approval'].includes(item.stage)],
  ['feedback', '待反馈', item => item.stage === 'awaiting_feedback'],
  ['complete', '已结案', item => ['complete', 'not_advanced'].includes(item.stage)],
];
const stageOrder = ['screening', 'awaiting_business', 'needs_clarification', 'needs_approval', 'awaiting_reply',
  'scheduled', 'awaiting_feedback', 'complete', 'not_advanced'];
const businessDecisionLabels = { approve: '确认进面', revise: '退回补充', decline: '暂不进面', superseded: '简历版本已更新' };
const timeLabel = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

function element(tag, className, text) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined) item.textContent = text;
  return item;
}

function button(text, style, onClick) {
  const item = element('button', `button ${style}`, text);
  item.type = 'button';
  if (onClick) item.addEventListener('click', onClick);
  return item;
}

function notice(text = '', isError = false) {
  const item = document.querySelector('#notice');
  item.textContent = text;
  item.classList.toggle('error', isError);
  item.hidden = !text;
}

async function request(path, payload) {
  const response = await fetch(path, payload ? {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  } : {});
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.error || '暂时无法完成操作。');
    error.status = response.status;
    throw error;
  }
  return result;
}

async function refresh() {
  dashboard = await request('/api/cases');
  render();
}

async function act(item, action, payload, control, successMessage) {
  if (busy) return;
  busy = true;
  control.disabled = true;
  notice();
  try {
    await request(`/api/cases/${item.id}/actions`, { action, revision: item.revision, ...payload });
    await refresh();
    notice(successMessage);
  } catch (error) {
    if (error.status === 409) await refresh().catch(() => {});
    notice(error.message, true);
  } finally {
    control.disabled = false;
    busy = false;
  }
}

function displayStage(item) {
  if (item.overdue) return '反馈逾期';
  if (item.stage === 'needs_approval' && item.interview) return '改期待确认';
  return dashboard.stage_labels[item.stage];
}

function statusPill(item) {
  return element('span', `pill ${item.overdue ? 'overdue' : item.stage}`, displayStage(item));
}

function render() {
  const { cases, job, model, mode } = dashboard;
  document.querySelector('#role').textContent = job ? `当前登记岗位 · ${job.role}` : '本地工作区';
  document.querySelector('#add-case').hidden = !job;
  document.querySelector('#open-settings').className = `button ${job ? 'secondary' : 'primary'}`;
  const demo = document.querySelector('#environment');
  demo.hidden = mode !== 'demo';
  demo.textContent = '独立演示库';
  document.querySelector('#mode').textContent = model
    ? `分析使用本机模型 ${model}。时间按北京时间显示。`
    : '规则初筛 · 北京时间';

  const metrics = [
    ['', '待初筛', cases.filter(item => item.stage === 'screening').length],
    ['active', '待业务确认', cases.filter(item => item.stage === 'awaiting_business').length],
    ['approval', '邀约待确认', cases.filter(item => item.stage === 'needs_approval').length],
    ['approval', '反馈逾期', cases.filter(item => item.overdue).length],
  ];
  document.querySelector('#metrics').replaceChildren(...metrics.map(([style, label, count]) => {
    const item = element('div', 'metric');
    const signal = element('span', `metric-signal ${style}`);
    signal.setAttribute('aria-hidden', 'true');
    item.append(signal, element('strong', '', count), element('span', '', label));
    return item;
  }));

  const matching = cases.filter(filters.find(([name]) => name === activeFilter)[2])
    .sort((left, right) => stageOrder.indexOf(left.stage) - stageOrder.indexOf(right.stage));
  if (!matching.some(item => item.id === selectedId)) {
    selectedId = matching[0]?.id;
    detailTab = 'workflow';
  }
  document.querySelector('#count').textContent = `${matching.length} 位`;
  document.querySelector('#filters').replaceChildren(...filters.map(([name, label]) => {
    const control = element('button', 'filter', label);
    control.type = 'button';
    control.setAttribute('aria-pressed', String(activeFilter === name));
    control.addEventListener('click', () => { activeFilter = name; notice(); render(); });
    return control;
  }));

  const queue = document.querySelector('#queue');
  if (matching.length) {
    queue.replaceChildren(...matching.map(item => {
      const control = element('button', 'candidate');
      control.type = 'button';
      control.setAttribute('aria-current', String(item.id === selectedId));
      const avatar = element('span', 'avatar', Array.from(item.name)[0]);
      avatar.setAttribute('aria-hidden', 'true');
      const info = element('span', 'candidate-info');
      info.append(element('span', 'candidate-name', item.name));
      const comment = item.interview ? item.interview.label : item.profile.source || '招聘申请';
      info.append(element('span', 'candidate-note', comment));
      control.append(avatar, info, statusPill(item));
      control.addEventListener('click', () => { selectedId = item.id; detailTab = 'workflow'; notice(); render(); });
      return control;
    }));
  } else {
    const message = cases.length ? '这个筛选条件下暂无候选人。' : '还没有候选人。';
    queue.replaceChildren(element('p', 'empty', message));
  }
  renderDetail(matching.find(item => item.id === selectedId));
}

function section(title, className = 'task') {
  const item = element('section', className);
  item.append(element('h3', '', title));
  return item;
}

function renderDetail(item) {
  const detail = document.querySelector('#detail');
  detail.replaceChildren();
  if (!item) {
    const description = dashboard.job ? '新增候选人，或在左侧选择已有档案。' : '先设置岗位、面试官和初筛观察项。';
    detail.append(element('p', 'empty', description));
    return;
  }
  const heading = element('header', 'detail-heading');
  const names = element('div');
  names.append(element('h2', '', item.name), element('p', 'muted', item.job.role));
  heading.append(names, statusPill(item));
  detail.append(heading);
  const tabs = element('nav', 'detail-tabs');
  tabs.setAttribute('aria-label', '候选人页面');
  for (const [key, label] of [['workflow', '当前流程'], ['archive', '候选人档案']]) {
    const tab = button(label, 'filter', () => selectDetailTab(item, key));
    tab.setAttribute('aria-pressed', String(key === detailTab));
    tabs.append(tab);
  }
  detail.append(tabs);
  if (detailTab === 'archive') {
    detail.append(candidateArchive(item));
    return;
  }

  if (item.stage === 'screening') detail.append(screening(item));
  if (item.stage === 'awaiting_business') detail.append(businessReview(item));
  if (item.stage === 'not_advanced') {
    const block = section('业务确认暂不进面');
    const decision = item.business_reviews.at(-1)?.decision;
    if (decision) block.append(element('p', 'quote', decision.note));
    detail.append(block);
  }

  if (item.reply && ['needs_approval', 'needs_clarification'].includes(item.stage)) {
    const context = section('候选人回复', 'context');
    context.append(element('p', 'quote', item.reply), element('p', 'muted', item.interpretation));
    if (item.interview) context.append(element('p', 'muted', `原预约 · ${item.interview.label}`));
    detail.append(context);
  }

  if (item.stage === 'needs_approval') detail.append(approval(item));
  if (item.stage === 'needs_clarification') detail.append(clarification(item));
  if (item.stage === 'scheduled') detail.append(scheduled(item));
  if (item.stage === 'awaiting_feedback') detail.append(feedback(item));
  if (item.stage === 'complete') {
    const brief = section('评审简报', 'brief');
    brief.append(element('p', 'quote', item.brief));
    detail.append(brief);
  }
  if (['awaiting_feedback', 'complete'].includes(item.stage)) detail.append(interviewRecordEditor(item));
  if (['awaiting_reply', 'needs_approval', 'needs_clarification', 'scheduled'].includes(item.stage)) {
    detail.append(replyEditor(item), manualSchedule(item));
  }
  detail.append(timeline(item));
}

function selectDetailTab(item, tab) {
  detailTab = tab;
  renderDetail(item);
}

function latestResume(item) {
  return item.profile.resumes.at(-1) || { version: 0, text: '' };
}

function screeningResult(result) {
  const block = element('div', 'screening-result');
  block.append(element('p', 'muted', `${result.method} · 简历 v${result.resume_version} · ${timeLabel.format(new Date(result.at))}`));
  for (const finding of result.findings) {
    const row = element('div', 'finding');
    row.append(element('h4', '', finding.label), element('p', 'quote', finding.quote || '未定位到可引用的原文，待人工确认。'));
    block.append(row);
  }
  return block;
}

function screening(item) {
  const block = section('简历初筛');
  const resume = latestResume(item);
  const result = item.screenings.at(-1);
  const current = result && result.resume_version === resume.version;
  block.append(element('p', 'muted', `观察项：${item.job.criteria.map(criterion => criterion.label).join('、')}。`));
  if (!resume.text) {
    block.append(element('p', 'quote', '请先在候选人档案中上传可提取的简历或粘贴正文。'));
    block.append(button('打开候选人档案', 'secondary', () => selectDetailTab(item, 'archive')));
    return block;
  }
  const actions = element('div', 'actions');
  const actionLabel = dashboard.model ? 'AI 初筛简历' : '规则初筛简历';
  actions.append(button(current ? '重新运行初筛' : actionLabel, current ? 'secondary' : 'primary', event => {
    act(item, 'screen', {}, event.currentTarget, '初筛结果已保存到候选人档案。');
  }));
  actions.append(button('查看简历与档案', 'secondary', () => selectDetailTab(item, 'archive')));
  block.append(actions);
  if (!current) return block;
  block.append(screeningResult(result));
  const submit = section('提交业务部门确认', 'task handoff');
  const team = field('业务部门', 'team', item.job.team, { required: true, maxLength: 100 });
  const handoffForm = textForm('登记业务确认任务', '说明初筛结论及希望业务重点确认的地方。', 2000,
    (text, control, values) => act(item, 'business_request', { text, team: values.get('team') }, control, '已登记，可复制草稿联系业务部门。'), [team]);
  submit.append(handoffForm);
  const fragment = document.createDocumentFragment();
  fragment.append(block, submit);
  return fragment;
}

function businessReview(item) {
  const requestItem = item.business_reviews.at(-1);
  const block = section('记录业务部门决定');
  block.append(element('p', 'muted', `接收部门 · ${requestItem.team}`), element('p', 'quote', requestItem.screening_note));
  const message = `${requestItem.team}，请确认 ${item.name} 是否进入${item.job.role}岗位一面。\nHR 初筛意见：${requestItem.screening_note}\n请回复确认进面、退回补充或暂不进面，并附意见。`;
  block.append(messageDraft('业务确认消息草稿', message));
  const result = item.screenings.at(-1);
  if (result) block.append(screeningResult(result));
  const reviewer = field('业务确认人', 'reviewer', '', { required: true, maxLength: 80 });
  const decision = selectField('业务结论', 'decision', Object.entries(businessDecisionLabels).filter(([key]) => key !== 'superseded'));
  block.append(textForm('保存业务决定', '补充业务意见或决定依据。', 2000,
    (text, control, values) => act(item, 'business_decide', { text, reviewer: values.get('reviewer'), decision: values.get('decision') },
      control, '业务决定已记录。'), [reviewer, decision]));
  return block;
}

function approval(item) {
  const block = section(item.interview ? '选择改期时段' : '选择面试时段');
  const list = element('div', 'slot-options');
  list.setAttribute('role', 'group');
  list.setAttribute('aria-label', '待确认面试时段');
  const draft = element('p', 'draft', item.options[0].message);
  let chosen = item.options[0].value;
  item.options.forEach((option, index) => {
    const label = element('label', 'slot');
    const input = element('input');
    input.type = 'radio';
    input.name = 'slot';
    input.checked = index === 0;
    input.addEventListener('change', () => { chosen = option.value; draft.textContent = option.message; });
    label.append(input, element('span', '', option.label));
    list.append(label);
  });
  const actions = element('div', 'actions');
  const copy = button('复制邀请草稿', 'secondary', () => copyMessage(draft.textContent));
  actions.append(copy, button(item.interview ? '登记改期' : '登记面试时间', 'primary', event => {
    act(item, 'approve', { slot: chosen }, event.currentTarget, item.interview ? '已登记改期。' : '已登记面试时间。');
  }));
  block.append(element('p', 'muted', '时段来自候选人回复和本工作台的预约记录。登记前请确认面试官实际可用。'), list, draft, actions);
  return block;
}

function clarification(item) {
  const block = section('请候选人确认时间');
  block.append(element('p', 'draft', item.draft));
  const actions = element('div', 'actions');
  actions.append(button('复制澄清草稿', 'secondary', () => copyMessage(item.draft)), button('记录已联系', 'primary', event => {
    act(item, 'clarify', {}, event.currentTarget, '已记录澄清消息，等待候选人回复。');
  }));
  block.append(actions);
  return block;
}

function scheduled(item) {
  const block = section('已预约一面');
  block.append(element('p', 'muted', `${item.interview.label} · ${item.job.interviewers.join('、')}`));
  if (item.draft) block.append(messageDraft('面试邀请草稿', item.draft));
  const interview = textForm('保存实录并开始收集反馈', '记录实际提问、候选人回答、现场验证及尚待核实的问题。', 10000,
    (text, control) => act(item, 'held', { text }, control, '面试实录已存档，开始收集反馈。'));
  block.append(interview);
  return block;
}

function manualSchedule(item) {
  const details = element('details', 'reply-editor');
  details.append(element('summary', '', '录入已经协调好的面试时间'));
  const form = element('form');
  const actions = element('div', 'actions');
  const submit = button('保存时间', 'secondary');
  submit.type = 'submit';
  actions.append(submit);
  form.append(field('面试开始时间（北京时间）', 'slot', '', { type: 'datetime-local', required: true }), actions);
  form.addEventListener('submit', event => {
    event.preventDefault();
    act(item, 'schedule', { slot: new FormData(form).get('slot') }, submit, '已登记面试时间。');
  });
  details.append(form);
  return details;
}

async function copyMessage(message) {
  try {
    await navigator.clipboard.writeText(message);
    notice('草稿已复制。');
  } catch {
    notice('请选中草稿文字手动复制。', true);
  }
}

function messageDraft(title, message) {
  const details = element('details', 'archive-disclosure');
  details.append(element('summary', '', title), element('p', 'draft', message),
    button('复制消息', 'secondary', () => copyMessage(message)));
  return details;
}

function textForm(label, placeholder, maximum, submit, fields = []) {
  const form = element('form');
  const input = element('textarea');
  input.placeholder = placeholder;
  input.setAttribute('aria-label', label);
  input.required = true;
  input.name = 'text';
  input.maxLength = maximum;
  const actions = element('div', 'actions');
  const control = button(label, 'secondary');
  control.type = 'submit';
  actions.append(control);
  form.append(...fields, input, actions);
  form.addEventListener('submit', event => {
    event.preventDefault();
    submit(input.value, control, new FormData(form));
  });
  return form;
}

function field(label, name, value, options = {}, tag = 'input') {
  const wrapper = element('label', 'field');
  const input = element(tag);
  input.name = name;
  input.value = value;
  Object.assign(input, options);
  wrapper.append(element('span', '', label), input);
  return wrapper;
}

function selectField(label, name, options) {
  const wrapper = element('label', 'field');
  const select = element('select');
  select.name = name;
  select.required = true;
  const placeholder = element('option', '', '请选择');
  placeholder.value = '';
  placeholder.disabled = true;
  placeholder.selected = true;
  select.append(placeholder);
  for (const [value, name] of options) {
    const option = element('option', '', name);
    option.value = value;
    select.append(option);
  }
  wrapper.append(element('span', '', label), select);
  return wrapper;
}

function profileFields(item) {
  const { email = '', phone = '', source = '', notes = '' } = item?.profile || {};
  const fields = element('div', 'profile-fields');
  const contacts = element('div', 'field-grid');
  contacts.append(field('邮箱', 'email', email, { type: 'email', maxLength: 150 }),
    field('电话', 'phone', phone, { type: 'tel', maxLength: 60 }));
  fields.append(contacts, field('申请来源', 'source', source, { maxLength: 120 }),
    field('档案备注', 'notes', notes, { maxLength: 3000 }, 'textarea'),
    field('上传简历原件', 'attachment', '', { type: 'file', accept: '.pdf,.docx,.txt,.md' }),
    element('p', 'muted', 'PDF、DOCX、TXT、Markdown，最多 4 MB。可手动粘贴扫描件或 PDF 的正文供初筛。'),
    field('简历正文', 'resume_text', item ? latestResume(item).text : '', { maxLength: 30000 }, 'textarea'));
  return fields;
}

async function profilePayload(form) {
  const data = new FormData(form);
  const payload = {};
  for (const [key, value] of data) {
    if (typeof value === 'string') {
      payload[key] = value;
    } else if (value.size) {
      if (value.size > 4 * 1024 * 1024) throw new Error('请上传不超过 4 MB 的简历文件。');
      payload.attachment = { name: value.name, data: await fileBase64(value) };
    }
  }
  return payload;
}

function fileBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',', 2)[1]);
    reader.onerror = () => reject(new Error('无法读取简历文件，请重新选择。'));
    reader.readAsDataURL(file);
  });
}

function candidateArchive(item) {
  const fragment = document.createDocumentFragment();
  const profile = section('基本信息');
  const fields = element('dl', 'archive-fields');
  for (const [label, key] of [['邮箱', 'email'], ['电话', 'phone'], ['申请来源', 'source'], ['档案备注', 'notes']]) {
    fields.append(element('dt', '', label), element('dd', '', item.profile[key] || '未登记'));
  }
  profile.append(fields);
  const editor = element('details', 'archive-disclosure');
  const form = element('form');
  const save = button('保存候选人档案', 'primary');
  save.type = 'submit';
  form.append(profileFields(item), save);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    try {
      const payload = await profilePayload(form);
      await act(item, 'profile', payload, save, '候选人档案已保存。');
    } catch (error) {
      notice(error.message, true);
    }
  });
  editor.append(element('summary', '', '编辑档案与上传简历'), form);
  profile.append(editor);
  fragment.append(profile);

  const resumes = section('简历与原件');
  if (!item.profile.resumes.length) resumes.append(element('p', 'muted', '还没有保存简历。'));
  for (const resume of [...item.profile.resumes].reverse()) {
    const card = element('details', 'archive-disclosure');
    card.open = resume.version === latestResume(item).version;
    card.append(element('summary', '', `简历 v${resume.version} · ${timeLabel.format(new Date(resume.at))}`));
    const file = item.profile.attachments.find(candidate => candidate.id === resume.attachment_id);
    if (file) {
      const link = element('a', 'attachment-link', `下载原件 · ${file.name}`);
      link.href = `/api/cases/${item.id}/attachments/${file.id}`;
      card.append(link, element('p', 'muted', file.status));
    }
    card.append(element('p', 'quote', resume.text || '这一版暂无可用的正文。'));
    resumes.append(card);
  }
  fragment.append(resumes);

  const results = section('AI 与规则初筛记录');
  if (!item.screenings.length) results.append(element('p', 'muted', '还没有生成初筛结果。'));
  for (const result of [...item.screenings].reverse()) results.append(screeningResult(result));
  fragment.append(results);

  const business = section('业务部门确认记录');
  if (!item.business_reviews.length) business.append(element('p', 'muted', '还没有业务确认记录。'));
  for (const review of [...item.business_reviews].reverse()) {
    const row = element('div', 'archive-record');
    row.append(element('p', 'muted', `${review.team} · ${timeLabel.format(new Date(review.at))}`),
      element('p', 'quote', review.screening_note));
    const decision = review.decision;
    if (decision) row.append(element('p', 'quote', `${businessDecisionLabels[decision.kind]}${decision.reviewer ? ` · ${decision.reviewer}` : ''}\n${decision.note}`));
    else row.append(element('p', 'muted', '等待业务确认。'));
    business.append(row);
  }
  fragment.append(business);

  const interview = section('面试实录与面试官意见');
  if (item.interview) interview.append(element('p', 'muted', `${item.interview.label} · ${item.job.interviewers.join('、')}`));
  if (!item.interview_records.length) interview.append(element('p', 'muted', '还没有面试实录。'));
  for (const record of [...item.interview_records].reverse()) {
    interview.append(element('p', 'muted', timeLabel.format(new Date(record.at))), element('p', 'quote', record.content));
  }
  for (const reviewer of item.job.interviewers) {
    if (!item.feedback[reviewer]) continue;
    const row = element('div', 'reviewer');
    const opinion = item.feedback_opinions[reviewer];
    row.append(element('h4', '', opinion ? `${reviewer} · ${opinion}` : reviewer), element('p', 'quote', item.feedback[reviewer]));
    interview.append(row);
  }
  fragment.append(interview, timeline(item));
  return fragment;
}

function interviewRecordEditor(item) {
  const block = element('details', 'reply-editor');
  block.append(element('summary', '', '补充面试实录'), textForm('保存实录补充', '记录问题、回答或已验证的细节。', 10000,
    (text, control) => act(item, 'interview_record', { text }, control, '面试实录补充已存档。')));
  return block;
}

function replyEditor(item) {
  const form = textForm('记录回复', '例如：下周四下午可以，三点前最好。', 1500, (text, control) => {
    act(item, 'reply', { text }, control, '候选人回复已记录。');
  });
  if (item.stage === 'awaiting_reply') {
    const block = section('记录候选人回复');
    block.append(element('p', 'muted', '粘贴候选人回复，系统会提取可用日期与时间。'), form);
    return block;
  }
  const block = element('details', 'reply-editor');
  block.append(element('summary', '', item.interview ? '记录新的改期回复' : '记录新的时间回复'), form);
  return block;
}

function feedback(item) {
  const block = section('收集面试反馈');
  const received = Object.keys(item.feedback).length;
  block.append(element('p', 'muted', `已收到 ${received}/${item.job.interviewers.length} 份 · 截止 ${timeLabel.format(new Date(item.feedback_due))}`));
  item.job.interviewers.forEach(reviewer => {
    const row = element('div', 'reviewer');
    const opinion = item.feedback_opinions[reviewer];
    row.append(element('h4', '', opinion ? `${reviewer} · ${opinion}` : reviewer));
    if (item.feedback[reviewer]) {
      row.append(element('p', 'quote', item.feedback[reviewer]));
    } else {
      row.append(button(`记录已提醒 ${reviewer}`, 'secondary', event => {
        act(item, 'remind', { reviewer }, event.currentTarget, `已记录提醒 ${reviewer}。`);
      }));
      const choices = selectField(`${reviewer}的意见`, 'opinion', dashboard.feedback_opinions.map(value => [value, value]));
      row.append(textForm(`提交${reviewer}的反馈`, '记录观察到的具体例子。', 3000, (text, control, values) => {
        act(item, 'feedback', { reviewer, text, opinion: values.get('opinion') }, control, `已记录${reviewer}的反馈。`);
      }, [choices]));
    }
    block.append(row);
  });
  return block;
}

function timeline(item) {
  const block = section('流程记录', 'timeline');
  const list = element('ul');
  [...item.events].reverse().forEach(event => {
    const entry = element('li');
    entry.append(element('strong', '', event.label), element('span', 'timestamp', timeLabel.format(new Date(event.at))));
    if (event.detail) entry.append(element('p', 'event-detail', event.detail));
    list.append(entry);
  });
  block.append(list);
  return block;
}

const dialog = document.querySelector('#create-dialog');
const createForm = document.querySelector('#create-form');
const createError = document.querySelector('#create-error');
document.querySelector('#new-profile').append(profileFields());

const settingsDialog = document.querySelector('#settings-dialog');
const settingsForm = document.querySelector('#settings-form');
const settingsError = document.querySelector('#settings-error');
document.querySelector('#open-settings').addEventListener('click', () => {
  const job = dashboard?.job;
  settingsError.textContent = '';
  settingsForm.elements.role.value = job?.role || '';
  settingsForm.elements.team.value = job?.team || '';
  settingsForm.elements.interviewers.value = job?.interviewers.join('、') || '';
  settingsForm.elements.criteria.value = job?.criteria_text || '';
  settingsDialog.showModal();
});
document.querySelector('#cancel-settings').addEventListener('click', () => settingsDialog.close());
settingsForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (busy) return;
  const submitter = settingsForm.querySelector('[type="submit"]');
  busy = true;
  submitter.disabled = true;
  settingsError.textContent = '';
  try {
    await request('/api/settings', Object.fromEntries(new FormData(settingsForm)));
    await refresh();
    settingsDialog.close();
    notice('岗位设置已保存。');
  } catch (error) {
    settingsError.textContent = error.message;
  } finally {
    busy = false;
    submitter.disabled = false;
  }
});

document.querySelector('#add-case').addEventListener('click', () => {
  createError.textContent = '';
  createForm.reset();
  dialog.showModal();
});
document.querySelector('#cancel-create').addEventListener('click', () => dialog.close());
createForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (busy) return;
  const submitter = createForm.querySelector('[type="submit"]');
  busy = true;
  submitter.disabled = true;
  createError.textContent = '';
  try {
    const result = await request('/api/cases', await profilePayload(createForm));
    activeFilter = 'all';
    selectedId = result.id;
    detailTab = 'workflow';
    await refresh();
    dialog.close();
    notice('候选人已登记，可以开始简历初筛。');
  } catch (error) {
    createError.textContent = error.message;
  } finally {
    busy = false;
    submitter.disabled = false;
  }
});

refresh().catch(error => notice(`暂时无法加载工作台。${error.message}`, true));
