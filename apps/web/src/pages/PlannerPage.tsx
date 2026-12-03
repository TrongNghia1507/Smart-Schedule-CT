import { useEffect, useRef, useState } from 'react'
import type { EventApi, EventDropArg } from '@fullcalendar/core'
import { blockType, Calendar } from '../components/Calendar'
import { minuteInWeek, PlannedTimeEditor, ReserveEditor } from '../components/PlannedTimeEditor'
import { ErrorBox, Icon, Issues, Modal, type T } from '../components/ui'
import { API, type Client, type Draft, type Lang, type Option, type Plan, type PlannedMove, type PlannedReserve,
  type Preview, type ReserveKind } from '../lib/api'
import { currentMonday, weekLabel } from '../lib/dates'
import { TaskEditor, type ChangeDraft, type Edit } from './DraftPage'

const optionTitle = (id: number, t: T) => [
  t('Bỏ việc khỏi tuần', 'Remove task from the week'),
  t('Giảm thời lượng', 'Reduce duration'),
  t('Nới ràng buộc', 'Relax constraints'),
][id - 1]

function ConflictOption({ option, week, lang, t, busy, apply }: {
  option: Option; week: string; lang: Lang; t: T; busy: boolean
  apply: (id: number, duration?: number) => void
}) {
  const [duration, setDuration] = useState(option.maximum ?? 0)
  const [previewOpen, setPreviewOpen] = useState(false)
  return <article className="option">
    <h3>{optionTitle(option.id, t)}</h3>
    <ul className="simple-list">{option.descriptions.map(text => <li key={text}>{text}</li>)}</ul>
    {option.explanation && <p className="muted">{option.explanation}</p>}
    {option.warnings.map(warning => <p className="muted" key={warning}>{warning}</p>)}
    {option.unplaced.length > 0 && <p className="muted">{t('Vẫn chưa xếp', 'Still unplaced')} · {option.unplaced.map(
      task => `${task.name} (${task.minutes}′)`).join(', ')}</p>}
    {option.available && <details onToggle={event => setPreviewOpen(event.currentTarget.open)}>
      <summary>{t('Xem lịch theo phương án', 'Preview this option')}</summary>
      {previewOpen && <Calendar compact events={option.events} week={week} lang={lang} t={t} />}
    </details>}
    {option.available && <form className="inline" onSubmit={event => {
      event.preventDefault()
      if (option.id !== 1 || window.confirm(t('Bỏ việc này khỏi kế hoạch tuần?', 'Remove this task from the weekly plan?'))) {
        apply(option.id, option.id === 2 ? duration : undefined)
      }
    }}>
      {option.id === 2 && <label>{t('Thời lượng mới (phút)', 'New duration (minutes)')}
        <input type="number" min={option.minimum ?? 1} max={option.maximum ?? undefined}
          required value={duration || ''} onChange={event => setDuration(+event.target.value)} /></label>}
      <button className="primary" disabled={busy}>{t('Áp dụng', 'Apply')}</button>
    </form>}
    {option.available && option.id === 2 && duration !== option.maximum && <p className="muted">
      {t(`Lịch xem thử dùng mức đã kiểm chứng ${option.maximum} phút. Hệ thống sẽ kiểm tra mức bạn nhập khi áp dụng.`,
        `The preview uses the verified duration of ${option.maximum} minutes. The duration you enter is checked when you apply.`)}
    </p>}
  </article>
}

function operationId() {
  const data = crypto.getRandomValues(new Uint8Array(16))
  data[6] = (data[6] & 15) | 64
  data[8] = (data[8] & 63) | 128
  const hex = Array.from(data, value => value.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

export function PlannerPage({ client, draft, change, reload, toInput, toRating, lang, t }: {
  client: Client; draft: Draft; change: ChangeDraft; reload: () => void; toInput: () => void
  toRating: (recordId: string) => void; lang: Lang; t: T
}) {
  const [preview, setPreview] = useState<Preview | null>(null)
  const [plan, setPlan] = useState<Plan | null>(null)
  const [currentWeek, setCurrentWeek] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const [showPlan, setShowPlan] = useState(true)
  const [edit, setEdit] = useState<Edit | null>(null)
  const [selected, setSelected] = useState<EventApi | null>(null)
  const [target, setTarget] = useState('')
  const [earlier, setEarlier] = useState(0)
  const [later, setLater] = useState(0)
  const [savedRecordId, setSavedRecordId] = useState<string | null>(null)
  const [status, setStatus] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [pending, setPending] = useState<'schedule' | 'analyze' | 'other' | null>(null)
  const [refreshCount, refreshResources] = useState(0)
  const [scheduleRun, setScheduleRun] = useState(0)
  const [analysisRun, setAnalysisRun] = useState(0)
  const calendarHeading = useRef<HTMLHeadingElement>(null)
  const calendarStage = useRef<HTMLDivElement>(null)
  const reportHeading = useRef<HTMLHeadingElement>(null)
  const pendingOperations = useRef(new Map<string, string>())
  const working = useRef(false)
  const busy = pending !== null

  useEffect(() => {
    let active = true
    client.get<Preview>(`/draft/preview?current_week=${currentWeek}`)
      .then(result => { if (active) setPreview(result) }).catch(error => { if (active) setError(error) })
    return () => { active = false }
  }, [client, draft.revision, currentWeek, refreshCount])

  useEffect(() => {
    let active = true
    client.get<Plan | null>(`/plans/latest?lang=${lang}`).then(result => {
      if (active) {
        setPlan(result)
        if (result) { setEarlier(result.earlier); setLater(result.later) }
      }
    }).catch(error => { if (active) setError(error) })
    return () => { active = false }
  }, [client, draft.revision, lang, refreshCount])

  useEffect(() => {
    if (!scheduleRun) return
    const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches
    calendarHeading.current?.focus({ preventScroll: true })
    calendarHeading.current?.scrollIntoView({ block: 'start', behavior: reduce ? 'auto' : 'smooth' })
    const animation = reduce ? undefined : calendarStage.current?.animate?.(
      [{ opacity: .25, translate: '0 8px' }, { opacity: 1, translate: '0 0' }],
      { duration: 350, easing: 'cubic-bezier(.22, 1, .36, 1)' },
    )
    return () => animation?.cancel()
  }, [scheduleRun])

  useEffect(() => {
    if (!analysisRun) return
    reportHeading.current?.focus({ preventScroll: true })
    reportHeading.current?.scrollIntoView({ block: 'start',
      behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
  }, [analysisRun])

  const activePlan = plan?.draft_revision === draft.revision ? plan : null
  const visiblePlan = showPlan && !currentWeek ? activePlan : null
  const shownPreview = preview?.revision === draft.revision ? preview : null
  const week = visiblePlan?.week_start ?? shownPreview?.week_start ?? draft.settings.week_start
  const calendarMode = currentWeek ? 'now' : visiblePlan ? 'plan' : 'draft'
  const targetId = activePlan?.unscheduled.some(task => task.id === target) ? target : activePlan?.unscheduled[0]?.id ?? ''
  const report = activePlan?.reports[targetId]
  const errors = draft.issues.some(issue => issue.severity === 'Error')

  async function perform(action: () => Promise<void>, operation: NonNullable<typeof pending> = 'other') {
    if (working.current) return
    working.current = true
    setPending(operation); setError(null); setStatus('')
    try { await action() }
    catch (failure) { setError(failure) }
    finally { working.current = false; setPending(null) }
  }

  async function sendOperation<T>(path: string, body: object) {
    const key = path + JSON.stringify(body)
    const id = pendingOperations.current.get(key) ?? operationId()
    pendingOperations.current.set(key, id)
    const result = await client.send<T>(path, { ...body, operation_id: id })
    pendingOperations.current.delete(key)
    return result
  }

  function runPlan() {
    void perform(async () => {
      const next = await sendOperation<Plan>(`/plans?lang=${lang}`, { expected_revision: draft.revision, earlier, later })
      setPlan(next); setShowPlan(true); setCurrentWeek(false)
      setScheduleRun(value => value + 1)
      if (next.id === activePlan?.id || next.applied.length || next.manual_adjusted) {
        setStatus(t('Đã dùng lại lịch đã có với cùng điều kiện.', 'Kept the existing schedule for these settings.'))
      }
    }, 'schedule')
  }

  function analyze() {
    if (!activePlan || !targetId) return
    void perform(async () => {
      const result = await client.send<Plan>(`/plans/${activePlan.id}/conflicts?lang=${lang}`, {
        expected_version: activePlan.version, task_id: targetId,
      })
      setPlan(result)
      setAnalysisRun(value => value + 1)
    }, 'analyze')
  }

  function apply(id: number, duration?: number) {
    if (!activePlan) return
    void perform(async () => {
      setPlan(await sendOperation<Plan>(`/plans/${activePlan.id}/apply?lang=${lang}`, {
        expected_version: activePlan.version, task_id: targetId, option_id: id, duration,
      }))
      setStatus(t('Đã áp dụng phương án. Bấm Lưu vào lịch sử để giữ phiên bản.', 'Option applied. Use Save to history to keep this version.'))
    })
  }

  function movePlannedBlock(block: PlannedMove, start: number, revert?: () => void) {
    if (working.current || !visiblePlan || !Number.isInteger(start)) { revert?.(); return }
    void perform(async () => {
      try {
        const next = await sendOperation<Plan>(`/plans/${visiblePlan.id}/move?lang=${lang}`, {
          ...block, new_start: start, expected_version: visiblePlan.version,
        })
        setPlan(next)
        setSelected(null)
        setStatus(t('Đã cập nhật giờ và số liệu lịch.', 'Time and schedule metrics updated.'))
      } catch (failure) { revert?.(); throw failure }
    })
  }

  function move(event: EventDropArg) {
    if (working.current) { event.revert(); return }
    if (visiblePlan) {
      const block = event.oldEvent.extendedProps.planned_move as PlannedMove | undefined
      if (block) movePlannedBlock(block, minuteInWeek(event.event.startStr, week), event.revert)
      else event.revert()
      return
    }
    if (!shownPreview) { event.revert(); return }
    void perform(async () => {
      try {
        await change({ action: 'move', task_id: event.event.extendedProps.task_id,
          old_start: event.oldEvent.startStr.slice(0, 19), new_start: event.event.startStr.slice(0, 19), current_week: currentWeek })
      } catch (failure) { event.revert(); throw failure }
    })
  }

  function showEvent(event: EventApi) {
    if (working.current) return
    const task = draft.fixed_tasks.find(task => task.id === event.extendedProps.task_id)
    if (task && !visiblePlan && event.extendedProps.kind === 'fixed') {
      setEdit({ fixed: true, task })
    } else if (event.title && event.extendedProps.kind !== 'sleep') {
      setError(null)
      setSelected(event)
    }
  }

  function saveReserve(minutes: number) {
    if (!selectedReserveKind) return
    void perform(async () => {
      if (visiblePlan && selectedReserve) {
        const next = await sendOperation<Plan>(`/plans/${visiblePlan.id}/reserve?lang=${lang}`,
          { ...selectedReserve, expected_version: visiblePlan.version, minutes })
        setPlan(next)
      } else if (!visiblePlan && eventTask && selectedReserveKind !== 'break') {
        const field = selectedReserveKind === 'prep' ? 'prep_min' : 'after_min'
        await change({ action: 'task', fixed: true, task_id: eventTask.id, fields: { ...eventTask, [field]: minutes } })
      }
      setSelected(null)
      setStatus(t('Đã cập nhật thời lượng khối đi kèm.', 'Reserved duration updated.'))
    })
  }

  function savePlan() {
    if (!activePlan) return
    void perform(async () => {
      const saved = await sendOperation<{ id: string }>(
        `/plans/${activePlan.id}/history`, { expected_version: activePlan.version },
      )
      setSavedRecordId(saved.id)
    })
  }

  function refresh() {
    setError(null)
    setEdit(null)
    setSelected(null)
    refreshResources(count => count + 1)
    reload()
  }

  const eventTask = selected && [...draft.fixed_tasks, ...draft.deadline_tasks].find(task => task.id === selected.extendedProps.task_id)
  const deadline = selected && visiblePlan?.deadline_details[selected.extendedProps.task_id]
  const duration = selected?.start && selected.end ? (selected.end.getTime() - selected.start.getTime()) / 60000 : null
  const shownEvents = visiblePlan?.events ?? shownPreview?.events ?? []
  const moveEvent = visiblePlan || shownPreview ? move : undefined
  const selectedMove = selected?.extendedProps.planned_move as PlannedMove | undefined
  const selectedReserve = selected?.extendedProps.planned_reserve as PlannedReserve | undefined
  const kind = selected?.extendedProps.kind
  const selectedReserveKind = (selected?.extendedProps.reserve_kind ??
    (kind === 'prep' || kind === 'after' ? kind : undefined)) as ReserveKind | undefined
  const editReserve = selectedReserveKind && (visiblePlan ? selectedReserve : eventTask)
  const linkedMinutes = (type: ReserveKind, before = false) => {
    if (!selected) return 0
    const linked = shownEvents.find(event =>
      event.extendedProps?.task_id === selected.extendedProps.task_id &&
      (event.extendedProps?.reserve_kind ?? event.extendedProps?.kind) === type &&
      (before ? event.end === selected.startStr : event.start === selected.endStr))
    return linked ? minuteInWeek(String(linked.end), week) - minuteInWeek(String(linked.start), week) : 0
  }
  return <>
    <div className="page-heading calendar-heading"><div><h1>{t('Lịch tuần', 'Weekly calendar')}</h1>
      <p className="date-label"><Icon name="calendar" />{weekLabel(week, lang)}</p></div>
      <button onClick={toInput}><Icon name="list" />{t('Về nhập dữ liệu', 'Back to input')}</button>
    </div>
    {!selected && <ErrorBox error={error} t={t} reload={refresh} />}
    {status && <p className="notice" role="status">{status}</p>}
    <div className="planner-layout">
      <section className="panel calendar-panel">
        <div className="section-head">
          <div className="panel-heading"><span className="panel-icon mint"><Icon name="calendar" /></span>
            <h2 className="planner-destination" tabIndex={-1} ref={calendarHeading}>
              {visiblePlan ? t('Lịch đã xếp', 'Scheduled week') : t('Xem trước', 'Week preview')}</h2></div>
          <div className="inline">
            {activePlan && !currentWeek && <button onClick={() => setShowPlan(value => !value)} disabled={busy}>
              {visiblePlan ? t('Xem bản nháp', 'Show draft') : t('Xem lịch đã xếp', 'Show schedule')}</button>}
            <button onClick={() => { setPreview(null); setCurrentWeek(value => !value) }} disabled={busy}>{currentWeek ?
              t('Tuần lập lịch', 'Planning week') : t('Tuần hiện tại', 'Current week')}</button>
            <button onClick={() => setExpanded(true)}>{t('Phóng to', 'Expand')}</button>
          </div>
        </div>
        {currentWeek && <p className="muted">{t('Đang xem tuần hiện tại. Việc chuyển chế độ xem giữ nguyên tuần lập lịch.',
          'Viewing the current week. Changing the view leaves the planning week in place.')}</p>}
        {!currentWeek && week !== currentMonday() && <p className="muted">{t('Vạch giờ hiện tại chỉ hiện trong tuần có ngày hôm nay.',
          'The current-time marker appears in the week that contains today.')}</p>}
        <div className="calendar-stage" ref={calendarStage} aria-busy={pending === 'schedule'}>
          {visiblePlan || shownPreview ? <Calendar events={shownEvents} week={week} lang={lang} t={t} mode={calendarMode}
            onEvent={showEvent} onDrop={moveEvent} /> :
            <p role="status" className="loading-status">{t('Đang tải lịch…', 'Loading calendar…')}</p>}
        </div>
        <div className="calendar-legend">
          <span><i className={visiblePlan ? 'swatch planned-fixed' : 'swatch fixed'} />{t('Việc cố định', 'Fixed tasks')}</span>
          {visiblePlan && <span><i className="swatch deadline" />{t('Việc có hạn chót', 'Deadline tasks')}</span>}
          <span><i className="swatch reserve-prep" />{blockType('prep', t)}</span>
          <span><i className="swatch reserve-after" />{blockType('after', t)}</span>
          {visiblePlan && <span><i className="swatch reserve-break" />{blockType('break', t)}</span>}
          <span><i className="swatch sleep" />{t('Giờ ngủ', 'Sleep')} {!visiblePlan && <>{draft.settings.sleep.start}–{draft.settings.sleep.end}</>}</span>
          <span><i className="swatch current-time" />{t('Giờ hiện tại', 'Current time')}</span>
        </div>
        <p className="muted">{visiblePlan ? t('Kéo công việc để dời theo bước 5 phút. Bấm vào khối để chỉnh giờ, sửa công việc hoặc đổi thời lượng đi kèm.',
          'Drag a task in 5-minute steps. Select a block to edit its time, task, or reserved duration.') :
          t('Bấm để sửa việc cố định hoặc kéo theo bước 10 phút. Nếu việc lặp lại, thay đổi áp dụng cho cả chuỗi.',
            'Select a fixed task to edit or drag it in 10-minute steps. A move changes the entire recurring series.')}</p>
      </section>
      <aside className="planner-aside">
        <section className="panel"><h2>{t('Tóm tắt lịch', 'Calendar summary')}</h2>
          {visiblePlan ? <dl className="calendar-metrics">
            <dt>{t('Việc có hạn đã xếp đủ', 'Deadline tasks scheduled')}</dt>
            <dd>{visiblePlan.metrics.tasks_fully_placed}/{visiblePlan.metrics.tasks_total}</dd>
            <dt>{t('Số lần làm việc', 'Work sessions')}</dt><dd>{visiblePlan.metrics.chunks_total}</dd>
            <dt>{t('Việc có hạn · ngày bận nhất', 'Deadline work on busiest day')}</dt>
            <dd>{t(`${visiblePlan.metrics.max_day_minutes} phút`, `${visiblePlan.metrics.max_day_minutes} min`)}</dd>
            <dt>{t('Dự phòng trước hạn ít nhất', 'Minimum time before deadline')}</dt>
            <dd>{visiblePlan.metrics.min_slack_min == null ? '—' :
              t(`${visiblePlan.metrics.min_slack_min} phút`, `${visiblePlan.metrics.min_slack_min} min`)}</dd>
          </dl> :
            <><p>{draft.fixed_tasks.length} {t('việc cố định', 'fixed tasks')}</p>
              {shownPreview && <p className="muted">{shownEvents.filter(event => event.extendedProps?.kind === 'fixed').length} {t('khối', 'blocks')}
                {' · '}{shownEvents.filter(event => event.display === 'background').length} {t('dải ngủ mặc định', 'default sleep bands')}</p>}</>}
        </section>
        <section className="panel">
          <div className="panel-heading"><span className="panel-icon lavender"><Icon name="clock" /></span>
            <h2>{t('Xếp lịch', 'Schedule tasks')}</h2></div>
          <form className="form-stack" onSubmit={event => { event.preventDefault(); runPlan() }}>
            <label>{t('Có thể dậy sớm hơn (phút)', 'Can wake earlier (minutes)')}
              <input type="number" min="0" max="60" required value={earlier} onChange={event => setEarlier(+event.target.value)} /></label>
            <label>{t('Có thể ngủ muộn hơn (phút)', 'Can stay up later (minutes)')}
              <input type="number" min="0" max="60" required value={later} onChange={event => setLater(+event.target.value)} /></label>
            <button className="primary" disabled={busy || errors || !draft.deadline_tasks.length}>
              {pending === 'schedule' ? <span role="status" className="loading-status">{t('Đang xếp lịch…', 'Scheduling…')}</span>
                : t('Chạy xếp lịch', 'Run scheduler')}</button>
          </form>
          {Boolean(shownPreview) && !visiblePlan && <p className="muted">{t('Thời gian rảnh', 'Free time')} · {shownPreview?.free_minutes}′</p>}
          {!draft.deadline_tasks.length && <p className="muted">{t('Thêm ít nhất một việc có hạn chót để chạy xếp lịch.',
            'Add at least one deadline task to run the scheduler.')}</p>}
          {draft.issues.length > 0 && <details><summary>{t('Kiểm tra dữ liệu', 'Input validation')}</summary><Issues issues={draft.issues} t={t} /></details>}
          {!errors && <a className="text-link" href={API + (activePlan ? `/plans/${activePlan.id}/snapshot` : '/draft/snapshot')}>
            {t('Tải snapshot JSON', 'Download JSON snapshot')}</a>}
        </section>
        {activePlan && <section className="panel form-stack">
          <div className="panel-heading"><span className={activePlan.unscheduled.length ? 'panel-icon amber' : 'panel-icon mint'}><Icon name="check" /></span>
            <h2>{t('Kết quả', 'Result')}</h2></div>
          <p className="muted">{activePlan.manual_adjusted ? t('Lịch đã được chỉnh tay.', 'Manually adjusted schedule.') :
            activePlan.optimal ? t('Solver đã chứng minh lịch tối ưu.', 'Solver proved optimality.') :
              t('Lịch tốt nhất tìm được trong thời gian chạy.', 'Best schedule found within the time limit.')}</p>
          {activePlan.unscheduled.length ? <>
            <label>{t('Việc chưa xếp', 'Unscheduled task')}<select value={targetId} disabled={busy} onChange={event => setTarget(event.target.value)}>
              {activePlan.unscheduled.map(task => <option key={task.id} value={task.id}>{task.name} ({task.minutes}′)</option>)}
            </select></label>
            <button onClick={analyze} disabled={busy}>
              {pending === 'analyze' ? <span role="status" className="loading-status">{t('Đang phân tích…', 'Analyzing…')}</span>
                : t('Phân tích 3 phương án', 'Analyze 3 options')}</button>
          </> : <p>{t('Đã xếp đủ các việc còn giữ.', 'All retained tasks were scheduled.')}</p>}
          {activePlan.applied.length > 0 && <details><summary>{t('Phương án đã áp dụng', 'Applied options')} ({activePlan.applied.length})</summary>
            <ul className="simple-list">{activePlan.applied.map((value, index) => <li key={index}>
              {value.target_task_name} · {optionTitle(value.option_id, t)}{value.duration_min ? ` · ${value.duration_min}′` : ''}</li>)}</ul>
          </details>}
          <button className="primary" disabled={busy} onClick={savePlan}>{t('Lưu vào lịch sử', 'Save to history')}</button>
          <button disabled={busy} onClick={() => void perform(() => client.download(
            `/plans/${activePlan.id}/download`, { expected_version: activePlan.version },
          ))}>{t('Tải lịch JSON', 'Download schedule JSON')}</button>
        </section>}
      </aside>
    </div>
    {report && activePlan && <section key={`${activePlan.id}:${activePlan.version}:${targetId}:${analysisRun}`} className="panel form-stack conflict-report">
      <div className="section-head"><h2 className="planner-destination" tabIndex={-1} ref={reportHeading}>
        {t('Phương án xử lý xung đột', 'Conflict options')}</h2>
        <span className="muted">AI · {report.ai_status}</span></div>
      {report.options.map(option => <ConflictOption key={option.id}
        option={option} week={activePlan.week_start} lang={lang} t={t} busy={busy} apply={apply} />)}
    </section>}
    {expanded && !edit && !selected && <Modal title={weekLabel(week, lang)} onClose={() => setExpanded(false)} busy={busy} t={t} wide>
      <ErrorBox error={error} t={t} reload={refresh} />
      <Calendar events={shownEvents} week={week} lang={lang} t={t} mode={calendarMode} expanded onEvent={showEvent} onDrop={moveEvent} />
    </Modal>}
    {edit && <TaskEditor edit={edit} draft={draft} change={change} close={() => setEdit(null)} reload={refresh} t={t} />}
    {selected && <Modal title={selectedReserveKind ? `${blockType(selectedReserveKind, t)} · ${eventTask?.name ?? selected.title}` : selected.title}
      onClose={() => { setSelected(null); setError(null) }} busy={busy} editor t={t}>
      <ErrorBox error={error} t={t} reload={refresh} />
      <dl className="details-list">
        <dt>{t('Loại', 'Type')}</dt><dd>{blockType(selectedReserveKind ?? kind, t)}</dd>
        <dt>{t('Giờ', 'Time')}</dt><dd>{selected.startStr.slice(0, 16).replace('T', ' ')} → {selected.endStr.slice(0, 16).replace('T', ' ')}</dd>
        {duration != null && <><dt>{t('Thời lượng khối', 'Block duration')}</dt><dd>{duration}′</dd></>}
        {!selectedReserveKind && deadline && <><dt>{t('Hạn chót', 'Deadline')}</dt><dd>{deadline.deadline.replace('T', ' ')}</dd>
          <dt>{t('Mức quan trọng', 'Importance')}</dt><dd>{deadline.importance}/3</dd>
          <dt>{t('Bắt buộc', 'Required')}</dt><dd>{deadline.mandatory ? t('Có', 'Yes') : t('Không', 'No')}</dd>
          <dt>{t('Tổng thời lượng', 'Total duration')}</dt><dd>{deadline.remaining_min}′</dd>
          {deadline.slack_min !== null && <><dt>{t('Còn trước hạn', 'Time before deadline')}</dt><dd>{deadline.slack_min}′</dd></>}</>}
        {selectedMove?.kind === 'fixed' && <><dt>{t('Thời gian chuẩn bị', 'Preparation time')}</dt><dd>{linkedMinutes('prep', true)}′</dd>
          <dt>{t('Thời gian dự trù', 'Travel time')}</dt><dd>{linkedMinutes('after')}′</dd></>}
      </dl>
      {editReserve && selectedReserveKind && duration != null && <ReserveEditor kind={selectedReserveKind} duration={duration}
        planned={Boolean(visiblePlan)} busy={busy} save={saveReserve} t={t} />}
      {visiblePlan && selectedMove && duration != null && <PlannedTimeEditor block={selectedMove} initialStart={selected.startStr} duration={duration}
        week={week} buffer={linkedMinutes('break')} busy={busy} save={start => movePlannedBlock(selectedMove, start)} t={t} />}
      {eventTask && (kind === 'fixed' || kind === 'deadline') && <div className="inline end">
        <button type="button" disabled={busy} onClick={() => {
          setSelected(null)
          setEdit({ fixed: kind === 'fixed', task: eventTask, fromPlan: Boolean(visiblePlan) })
        }}>{t('Sửa công việc', 'Edit task')}</button>
      </div>}
    </Modal>}
    {savedRecordId && <Modal title={t('Đã lưu lịch', 'Schedule saved')} onClose={() => setSavedRecordId(null)} t={t}>
      <p>{t('Bạn có thể xem lại lịch vừa lưu trong mục Lịch sử.', 'You can find your saved schedule in History.')}</p>
      <div className="inline end">
        <button onClick={() => setSavedRecordId(null)}>{t('Bỏ qua', 'Skip')}</button>
        <button className="primary" onClick={() => toRating(savedRecordId)}>{t('Đánh giá đồ án', 'Rate project')}</button>
      </div>
    </Modal>}
  </>
}
