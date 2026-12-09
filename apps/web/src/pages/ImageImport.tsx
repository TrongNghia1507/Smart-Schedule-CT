import { useEffect, useRef, useState } from 'react'
import { ErrorBox, type T } from '../components/ui'
import type { Client, Draft } from '../lib/api'

type ImageRow = {
  row: number; include: boolean; name: string; repeat: string; one_off_date: string
  start: string; end: string; prep_min: number; after_min: number
  removable_when_busy: boolean; source: string
}
type ImagePreview = { revision: number; rows: ImageRow[]; warnings: string[] }

const weekdays = [
  ['mon', 'Thứ 2', 'Monday'],
  ['tue', 'Thứ 3', 'Tuesday'],
  ['wed', 'Thứ 4', 'Wednesday'],
  ['thu', 'Thứ 5', 'Thursday'],
  ['fri', 'Thứ 6', 'Friday'],
  ['sat', 'Thứ 7', 'Saturday'],
  ['sun', 'Chủ nhật', 'Sunday'],
] as const
const weekdayCodes = new Map<string, string>(weekdays.flatMap(([code, vi, en]) => [
  [vi.toLowerCase(), code], [en.toLowerCase(), code],
]))

function replaceWeekdayLabels(value: string, labels: ReadonlyMap<string, string>) {
  return value.split(/(,|->|–)/).map(part => {
    const day = part.trim()
    const label = labels.get(day.normalize('NFC').toLowerCase())
    return label ? part.replace(day, label) : part
  }).join('')
}

function incomplete(row: ImageRow) {
  return !row.name.trim() || !row.start.trim() || !row.end.trim()
    || Boolean(row.repeat.trim()) === Boolean(row.one_off_date)
}

export function ImageImport({ client, revision, disabled, adopt, reload, t }: {
  client: Client; revision: number; disabled: boolean; adopt: (draft: Draft) => void; reload: () => void; t: T
}) {
  const fileInput = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [imageUrl, setImageUrl] = useState('')
  const [preview, setPreview] = useState<ImagePreview | null>(null)
  const [busy, setBusy] = useState<'read' | 'save' | null>(null)
  const [error, setError] = useState<unknown>(null)

  useEffect(() => {
    if (!file) {
      setImageUrl('')
      return
    }
    const url = URL.createObjectURL(file)
    setImageUrl(url)
    return () => URL.revokeObjectURL(url)
  }, [file])

  function editRow(id: number, patch: Partial<ImageRow>) {
    setPreview(current => current && {
      ...current, rows: current.rows.map(row => row.row === id ? { ...row, ...patch } : row),
    })
  }

  const selected = preview?.rows.filter(row => row.include) ?? []
  const stale = Boolean(preview && preview.revision !== revision)
  const locked = Boolean(disabled || busy)
  const canSave = !locked && !stale && selected.length > 0 && !selected.some(incomplete)
  const weekdayLabels = new Map<string, string>(weekdays.map(([code, vi, en]) => [code, t(vi, en)]))

  async function read() {
    if (!file || locked) return
    setBusy('read')
    setError(null)
    setPreview(null)
    try { setPreview(await client.upload<ImagePreview>('/draft/image-imports/preview', file)) }
    catch (failure) { setError(failure) }
    finally { setBusy(null) }
  }

  async function save() {
    if (!preview || !canSave) return
    const rows = selected.map(({ row: _row, include: _include, source: _source, ...fields }) => fields)
    setBusy('save')
    setError(null)
    try {
      adopt(await client.send<Draft>('/draft/image-imports', { expected_revision: preview.revision, rows }))
      setFile(null)
      if (fileInput.current) fileInput.current.value = ''
      setPreview(null)
    } catch (failure) { setError(failure) }
    finally { setBusy(null) }
  }

  return <details className="image-import">
    <summary>{t('Nhập lịch học từ ảnh', 'Import timetable from image')}</summary>
    <div className="form-stack">
      <p className="muted">{t('Chọn ảnh PNG hoặc JPG của bảng lịch HCMUS có cột Tên MH và Lịch LT hoặc Lịch TH.',
        'Choose a PNG or JPG of the HCMUS timetable table showing the course name and lecture or lab schedule.')}</p>
      <div className="inline">
        <input className="file-input" type="file" accept="image/png,image/jpeg" disabled={locked}
          aria-label={t('Chọn ảnh lịch', 'Choose timetable image')} ref={fileInput}
          onChange={event => {
            setFile(event.target.files?.[0] ?? null)
            setPreview(null)
            setError(null)
          }} />
        <button type="button" disabled={!file || locked} onClick={() => void read()}>
          {busy === 'read' ? t('Đang đọc ảnh…', 'Reading image…') : t('Đọc lịch học', 'Read timetable')}
        </button>
      </div>
      {imageUrl && <details><summary>{t('Ảnh nguồn', 'Source image')}</summary>
        <img className="image-import-source" src={imageUrl} alt={t('Ảnh lịch đã tải lên', 'Uploaded timetable')} />
      </details>}
      <ErrorBox error={error} t={t} reload={() => { setError(null); reload() }} />
      {preview && <>
        {preview.warnings.length > 0 && <div className="notice" role="status">
          {[...new Set(preview.warnings)].map(warning => <p key={warning}>{warning}</p>)}
        </div>}
        <p className="muted">{t('Đối chiếu với ảnh nguồn rồi chỉnh hoặc bỏ chọn các dòng. Có thể nhập nhiều thứ, cách nhau bằng dấu phẩy. Với lịch một lần, xóa thứ lặp và chọn ngày.',
          'Check each row against the image. Separate multiple weekdays with commas. For a one-time event, clear weekdays and pick a date.')}</p>
        <div className="table-wrap image-import-table" tabIndex={0} role="region"
          aria-label={t('Bảng duyệt lịch từ ảnh', 'Image import review')}>
          <table><thead><tr>
            {[t('Nhập', 'Include'), t('Tên việc', 'Task name'), t('Thứ lặp', 'Weekdays'), t('Ngày cụ thể', 'One-time date'),
              t('Bắt đầu', 'Start'), t('Kết thúc', 'End'), t('Chuẩn bị (phút)', 'Prep (min)'),
              t('Sau buổi (phút)', 'After (min)'), t('Có thể bỏ khi bận', 'Removable when busy'),
              t('Ô lịch nguồn', 'Source cell'), t('Thao tác', 'Actions')].map(label => <th key={label} scope="col">{label}</th>)}
          </tr></thead><tbody>{preview.rows.map(row => {
            const rowLabel = `${t('Dòng', 'Row')} ${row.row}`
            const field = (key: 'name' | 'one_off_date' | 'start' | 'end', label: string,
                           maxLength: number, type = 'text') =>
              <input aria-label={`${rowLabel} · ${label}`} type={type} value={row[key]}
                disabled={locked} maxLength={maxLength}
                onChange={event => editRow(row.row, { [key]: event.target.value })} />
            return <tr key={row.row}>
              <td><input type="checkbox" checked={row.include} disabled={locked}
                aria-label={`${rowLabel} · ${t('Nhập', 'Include')}`}
                onChange={event => editRow(row.row, { include: event.target.checked })} /></td>
              <td>{field('name', t('Tên việc', 'Task name'), 100)}</td>
              <td><input aria-label={`${rowLabel} · ${t('Thứ lặp', 'Weekdays')}`} disabled={locked} maxLength={50}
                value={replaceWeekdayLabels(row.repeat, weekdayLabels)}
                onChange={event => editRow(row.row, { repeat: replaceWeekdayLabels(event.target.value, weekdayCodes) })} /></td>
              <td>{field('one_off_date', t('Ngày cụ thể', 'One-time date'), 10, 'date')}</td>
              <td>{field('start', t('Giờ bắt đầu', 'Start time'), 10)}</td>
              <td>{field('end', t('Giờ kết thúc', 'End time'), 10)}</td>
              {(['prep_min', 'after_min'] as const).map(key => <td key={key}>
                <input aria-label={`${rowLabel} · ${key === 'prep_min' ? t('Phút chuẩn bị', 'Prep minutes') : t('Phút sau buổi', 'After minutes')}`}
                  type="number" min={0} max={key === 'prep_min' ? 90 : 60} value={row[key]} disabled={locked}
                  onChange={event => editRow(row.row, { [key]: Number(event.target.value) })} />
              </td>)}
              <td><input type="checkbox" checked={row.removable_when_busy} disabled={locked}
                aria-label={`${rowLabel} · ${t('Có thể bỏ khi bận', 'Removable when busy')}`}
                onChange={event => editRow(row.row, { removable_when_busy: event.target.checked })} /></td>
              <td title={row.source}>
                <small>{row.source || t('Ô giờ trống', 'Empty time cell')}</small>
                {incomplete(row) && <div className="muted">{t('Cần bổ sung', 'Needs review')}</div>}
              </td>
              <td><button className="quiet danger" type="button" disabled={locked}
                aria-label={`${t('Xóa dòng', 'Remove row')} ${row.row}`}
                onClick={() => setPreview({ ...preview, rows: preview.rows.filter(item => item.row !== row.row) })}>
                {t('Xóa', 'Remove')}</button></td>
            </tr>
          })}</tbody></table>
        </div>
        <div className="inline">
          <button className="primary" type="button" disabled={!canSave} onClick={() => void save()}>
            {busy === 'save' ? t('Đang nhập…', 'Importing…') : t('Xác nhận nhập', 'Confirm import')} ({selected.length})
          </button>
          {stale && <span role="status">{t('Bản nháp đã đổi. Hãy đọc lại ảnh.', 'The draft changed. Read the image again.')}</span>}
        </div>
      </>}
    </div>
  </details>
}
