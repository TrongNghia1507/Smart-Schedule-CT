import { useState } from 'react'
import type { PlannedMove } from '../lib/api'
import { dateInWeek } from '../lib/dates'
import type { T } from './ui'

export function minuteInWeek(value: string, week: string) {
  const start = Date.parse(`${value.slice(0, 16)}Z`)
  return (start - Date.parse(`${week}T00:00Z`)) / 60000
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
