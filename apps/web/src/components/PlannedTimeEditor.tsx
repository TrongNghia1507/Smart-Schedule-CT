import { useState } from 'react'
import type { PlannedMove, ReserveKind } from '../lib/api'
import { dateInWeek } from '../lib/dates'
import type { T } from './ui'

export function minuteInWeek(value: string, week: string) {
  const start = Date.parse(`${value.slice(0, 16)}Z`)
  return (start - Date.parse(`${week}T00:00Z`)) / 60000
}

export function ReserveEditor({ kind, duration, planned, busy, save, t }: {
  kind: ReserveKind; duration: number; planned: boolean; busy: boolean; save: (minutes: number) => void; t: T
}) {
  const [minutes, setMinutes] = useState(String(duration))
  const defaultHint = kind === 'prep' ? t('Khối kết thúc ngay khi công việc bắt đầu.', 'This block ends when the task starts.') :
    t('Khối bắt đầu ngay khi công việc kết thúc.', 'This block starts when the task ends.')
  return <form className="form-stack planned-time" data-track onSubmit={event => {
    event.preventDefault()
    save(Number(minutes))
  }}>
    <p className="editor-hint">{defaultHint}{!planned && ` ${t('Nếu công việc lặp lại, thay đổi áp dụng cho cả chuỗi.', 'For recurring tasks, this applies to the whole series.')}`}</p>
    <label>{t('Thời lượng (phút)', 'Duration (minutes)')}
      <input type="number" required min={0} max={kind === 'prep' ? 90 : 60} step={kind === 'break' ? 5 : 1}
        value={minutes} disabled={busy} onChange={event => setMinutes(event.target.value)} />
    </label>
    <button className="primary" disabled={busy || minutes === '' || Number(minutes) === duration}>
      {busy ? t('Đang cập nhật…', 'Updating…') : t('Lưu thời lượng', 'Save duration')}
    </button>
  </form>
}

export function PlannedTimeEditor({ block, initialStart, duration, week, buffer = 0, busy, save, t }: {
  block: PlannedMove; initialStart: string; duration: number; week: string; buffer?: number
  busy: boolean; save: (start: number) => void; t: T
}) {
  const [start, setStart] = useState(initialStart.slice(0, 16))
  const nextStart = minuteInWeek(start, week)
  const valid = Number.isInteger(nextStart)
  const midnight = Date.parse(`${week}T00:00Z`)
  const clock = (offset: number) => new Date(midnight + (nextStart + offset) * 60000).toISOString().slice(0, 16).replace('T', ' ')
  const end = valid ? clock(duration) : '—'
  return <form className="form-stack planned-time" data-track onSubmit={event => {
    event.preventDefault()
    if (valid && nextStart !== block.old_start) save(nextStart)
  }}>
    <label>{t('Giờ bắt đầu mới', 'New start time')}
      <input type="datetime-local" required step={60} min={`${week}T00:00`} max={`${dateInWeek(week, 6)}T23:59`}
        value={start} disabled={busy} onChange={event => setStart(event.target.value)} />
    </label>
    <dl className="details-list" aria-live="polite">
      <dt>{t('Giờ kết thúc mới', 'New end time')}</dt><dd>{end}</dd>
      {Boolean(buffer) && <><dt>{t('Nghỉ đến', 'Break ends')}</dt><dd>{valid ? clock(duration + buffer) : '—'}</dd></>}
    </dl>
    {block.kind === 'fixed' && <p className="muted">{t('Thay đổi lần diễn ra này cùng thời gian chuẩn bị và di chuyển.',
      'Move this occurrence and its preparation and travel time.')}</p>}
    <button className="primary" disabled={busy || !valid || nextStart === block.old_start}>
      {busy ? t('Đang cập nhật…', 'Updating…') : t('Lưu giờ mới', 'Save new time')}
    </button>
  </form>
}
