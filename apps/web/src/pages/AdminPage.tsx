import { useEffect, useState, type FormEvent } from 'react'
import { ErrorBox, type T } from '../components/ui'
import { UserTrends, type UserTrendsData } from '../components/UserTrends'
import { API, type Client, type Lang } from '../lib/api'
import { currentMonday, dateInWeek, vietnamDay, weekLabel } from '../lib/dates'

type UserRow = { id: number; username: string; full_name: string; user_group: string | null; email: string | null
  created_at: string; last_login_at: string | null; login_count: number; ratings: number }
type RatingRow = { id: number; username: string; user_group: string | null; week_start: string; created_at: string; updated_at: string
  overall: number; nps: number | null; adoption: string; problems: string[]; comment_good: string; comment_improve: string }
type Criterion = { key: string; short: string; n: number; satisfaction: number | null; importance: number | null
  low_count: number; priority_gap: number | null }
type Overview = {
  kpi: Record<string, number | null>; users: UserRow[]; ratings: RatingRow[]
  criteria: Criterion[]; overall_distribution: Record<string, number>; user_trends: UserTrendsData
  logins: { at: string; user_id: number }[]
}
type Tab = 'overview' | 'ratings' | 'users' | 'settings'
const scoreValues = [1, 2, 3, 4, 5]

function Bars({ values, label, empty }: { values: Record<string, number>; label: string; empty: string }) {
  const maximum = Math.max(1, ...Object.values(values))
  return <section className="panel" aria-label={label}><h2>{label}</h2>
    {!Object.keys(values).length ? <p className="empty">{empty}</p> :
      <div className="bar-list">{Object.entries(values).map(([key, value]) => <div key={key}>
        <span>{key}</span><div className="bar-line"><progress value={value} max={maximum} aria-label={key} /><strong>{value}</strong></div>
      </div>)}</div>}
  </section>
}

function SatisfactionChart({ data, score, lang, t }: { data: Overview['overall_distribution']; score: number | null; lang: Lang; t: T }) {
  const groups = [
    { label: t('Hài lòng (4–5)', 'Satisfied (4–5)'), count: (data[4] ?? 0) + (data[5] ?? 0), color: 'var(--mint-ink)' },
    { label: t('Trung lập (3)', 'Neutral (3)'), count: data[3] ?? 0, color: 'var(--muted)' },
    { label: t('Chưa hài lòng (1–2)', 'Dissatisfied (1–2)'), count: (data[1] ?? 0) + (data[2] ?? 0), color: 'var(--amber-ink)' },
  ]
  const total = groups.reduce((sum, group) => sum + group.count, 0)
  const satisfiedEnd = total ? 100 * groups[0].count / total : 0
  const neutralEnd = total ? 100 * (groups[0].count + groups[1].count) / total : 0
  const ring = `conic-gradient(${groups[0].color} 0% ${satisfiedEnd}%, ${groups[1].color} ${satisfiedEnd}% ${neutralEnd}%, ${groups[2].color} ${neutralEnd}% 100%)`
  return <section className="panel" aria-labelledby="admin-satisfaction-title">
    <h3 id="admin-satisfaction-title">{t('Mức độ hài lòng', 'Satisfaction')}</h3>
    {total === 0 ? <p className="empty">{t('Chưa có đánh giá.', 'No ratings yet.')}</p> : <>
      <div className="satisfaction-chart">
        <div className="satisfaction-ring" style={{ background: ring }} aria-hidden="true">
          <div><strong>{total}</strong><small>{t('phản hồi', 'ratings')}</small></div>
        </div>
        <ul className="satisfaction-legend">
          {groups.map(group => <li key={group.label}>
            <i style={{ background: group.color }} aria-hidden="true" /><span>{group.label}</span><strong>{group.count}</strong>
          </li>)}
        </ul>
      </div>
      {score !== null && <p className="muted overview-note">
        {t('Điểm trung bình', 'Average score')} <strong>{formatScore(score, lang)}/5</strong>
      </p>}
    </>}
  </section>
}

function WeeklySignIns({ logins, lang, t }: { logins: Overview['logins']; lang: Lang; t: T }) {
  const monday = currentMonday()
  const today = vietnamDay(new Date())
  const days = Array.from({ length: 7 }, (_, index) => dateInWeek(monday, index))
  const usersByDay = new Map(days.map(day => [day, new Set<number>()]))
  for (const row of logins) {
    const time = new Date(row.at)
    if (!Number.isNaN(time.getTime())) usersByDay.get(vietnamDay(time))?.add(row.user_id)
  }
  const values = days.map(day => day <= today ? (usersByDay.get(day)?.size ?? 0) : null)
  const maximum = Math.max(1, ...values.map(value => value ?? 0))
  const labels = lang === 'vi' ? ['T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'CN'] : ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
  return <section className="panel" aria-labelledby="admin-weekly-signins-title">
    <div>
      <h3 id="admin-weekly-signins-title">{t('Người đăng nhập trong tuần', 'Weekly sign-ins')}</h3>
      <p className="muted overview-note">{weekLabel(monday, lang)} · {t('Mỗi tài khoản tính một lần mỗi ngày.', 'Each account counts once per day.')}</p>
    </div>
    <ol className="weekly-signins" aria-label={t('Số người đăng nhập từng ngày', 'Signed-in users by day')}>
      {days.map((day, index) => <li key={day}>
        <div className="weekly-bar" aria-hidden="true">
          <strong>{values[index] ?? '—'}</strong>
          <i style={{ height: `${100 * (values[index] ?? 0) / maximum}%` }} />
        </div>
        <time dateTime={day}>{labels[index]}</time>
        <span className="sr-only">{values[index] === null ? t('Chưa đến ngày này', 'Future day') :
          t(`${values[index]} người đăng nhập`, `${values[index]} signed-in users`)}</span>
      </li>)}
    </ol>
  </section>
}

const criterionWording: Record<string, { label: [string, string]; action: [string, string] }> = {
  coverage: { label: ['Xếp đủ việc', 'Fit all work'], action: ['Xem việc còn thiếu và số phút chưa xếp.', 'Check which tasks and minutes are still missing.'] },
  priority: { label: ['Ưu tiên việc quan trọng', 'Prioritize important work'], action: ['Xem việc quan trọng nào bị bỏ hoặc xếp muộn.', 'Check whether important work was omitted or scheduled late.'] },
  timeliness: { label: ['Chừa thời gian trước hạn', 'Leave time before deadlines'], action: ['Xem việc nào xếp sát hạn và thử chừa thêm thời gian.', 'Check which tasks finish close to their deadline and try allowing more time.'] },
  continuity: { label: ['Làm việc liền mạch', 'Keep work in longer blocks'], action: ['Xem số việc bị chia nhỏ và độ dài từng lần làm.', 'Review split tasks and the length of each work session.'] },
  balance: { label: ['Chia việc đều và có thời gian nghỉ', 'Balance work and rest'], action: ['Kiểm tra tải từng ngày và khoảng nghỉ.', 'Check daily workloads and breaks.'] },
  constraints: { label: ['Giữ giờ giấc và lịch cố định', 'Keep personal commitments'], action: ['Xem giờ nào bị đổi, lịch nào bị bỏ và việc nào bị rút ngắn.', 'Review changed hours, removed events and shortened tasks.'] },
  realism: { label: ['Có thể làm theo lịch', 'Can follow the schedule'], action: ['Đọc lý do người dùng cần chỉnh lịch hoặc không định dùng.', 'Read why users say they need to edit or skip the schedule.'] },
}

function formatScore(value: number, lang: Lang) {
  return value.toLocaleString(lang === 'vi' ? 'vi-VN' : 'en-GB', { maximumFractionDigits: 2 })
}

function FeedbackSignals({ criteria, lang, t }: { criteria: Criterion[]; lang: Lang; t: T }) {
  const rated = criteria.filter((item): item is Criterion & { satisfaction: number } => item.satisfaction !== null && item.n > 0)
  const strengths = rated.filter(item => item.satisfaction >= 4 && item.low_count === 0)
    .sort((a, b) => b.satisfaction - a.satisfaction || (b.importance ?? 0) - (a.importance ?? 0)).slice(0, 2)
  const priorities = rated.filter(item => item.satisfaction < 4 || item.low_count > 0)
    .sort((a, b) => (b.priority_gap ?? 0) - (a.priority_gap ?? 0) || a.satisfaction - b.satisfaction).slice(0, 2)
  const groups = [
    { title: t('Đang làm tốt', 'Working well'), items: strengths, showAction: false,
      empty: t('Chưa có tiêu chí nào được chấm tốt rõ ràng.', 'No clear strengths in the ratings yet.') },
    { title: t('Cần cải thiện', 'Needs improvement'), items: priorities, showAction: true,
      empty: t('Chưa thấy điểm cần ưu tiên từ các đánh giá đã gửi.', 'No improvement priorities in the submitted ratings yet.') },
  ]
  return <section className="overview-block" aria-labelledby="admin-improvements-title">
    <h2 id="admin-improvements-title">{t('Định hướng cải thiện', 'Improvement priorities')}</h2>
    <div className="overview-columns">
      {groups.map(group => <section key={group.title} className={`panel ${group.showAction ? 'feedback-improve' : 'feedback-positive'}`}>
        <h3>{group.title}</h3>
        {group.items.length === 0 ? <p className="muted">{rated.length ? group.empty : t('Chưa có đánh giá theo tiêu chí.', 'No criterion ratings yet.')}</p> :
          <ul className="feedback-signals">{group.items.map(item => {
            const wording = criterionWording[item.key]
            const evidence = [
              `${formatScore(item.satisfaction, lang)}/5 ${t('hài lòng', 'satisfaction')}`,
              group.showAction && item.importance !== null ? `${formatScore(item.importance, lang)}/5 ${t('quan trọng', 'importance')}` : null,
              t(`${item.n} phản hồi`, `${item.n} ratings`),
            ].filter(Boolean).join(' · ')
            return <li key={item.key}>
              <strong>{wording ? t(...wording.label) : item.short}</strong>
              <p className="muted overview-note">{evidence}</p>
              {group.showAction && item.low_count > 0 && <p className="muted overview-note">
                {t(`${item.low_count}/${item.n} phản hồi chấm 1–2 điểm`, `${item.low_count}/${item.n} ratings scored 1–2`)}
              </p>}
              {group.showAction && wording && <p className="overview-action">{t(...wording.action)}</p>}
            </li>
          })}</ul>}
      </section>)}
    </div>
  </section>
}

function OverviewPanels({ data, lang, t }: { data: Overview; lang: Lang; t: T }) {
  const kpi = data.kpi
  const stats = [
    { label: t('Lịch đã chốt xếp đủ việc', 'Complete finalized schedules'),
      value: kpi.finalized_total ? `${kpi.finalized_complete}/${kpi.finalized_total}` : '—',
      description: t('Xếp đủ các việc còn giữ sau khi xử lý xung đột.', 'All tasks kept after conflict resolution were scheduled.') },
    { label: t('Phản hồi chọn dùng ngay hoặc chỉnh nhẹ', 'Would use as is or with minor edits'),
      value: kpi.ratings_total ? `${kpi.accepted_ratings}/${kpi.ratings_total}` : '—',
      description: t('Tính trên các phản hồi đã gửi.', 'Based on submitted ratings.') },
  ]
  return <>
    <section className="overview-block" aria-labelledby="admin-current-title">
      <h2 id="admin-current-title">{t('Đánh giá lịch hiện tại', 'Current schedule quality')}</h2>
      <div className="overview-columns">
        {stats.map(stat => <section className="overview-stat" key={stat.label}>
          <strong>{stat.value}</strong><div><h3>{stat.label}</h3><p className="muted overview-note">{stat.description}</p></div>
        </section>)}
      </div>
      <div className="overview-columns">
        <SatisfactionChart data={data.overall_distribution} score={kpi.overall_mean} lang={lang} t={t} />
        <WeeklySignIns logins={data.logins} lang={lang} t={t} />
      </div>
    </section>
    <FeedbackSignals criteria={data.criteria} lang={lang} t={t} />
    <UserTrends data={data.user_trends} lang={lang} t={t} />
  </>
}

function PasswordForm({ client, t, onChanged }: { client: Client; t: T; onChanged: () => void }) {
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = Object.fromEntries(new FormData(event.currentTarget))
    setBusy(true); setError(null)
    try { await client.send('/admin/password', values); onChanged() }
    catch (error) { setError(error) }
    finally { setBusy(false) }
  }
  return <section className="panel narrow"><h2>{t('Đổi mật khẩu quản trị', 'Change admin password')}</h2>
    <form onSubmit={submit} className="form-stack">
      <label>{t('Mật khẩu hiện tại', 'Current password')}<input name="current" type="password" autoComplete="current-password" required /></label>
      <label>{t('Mật khẩu mới', 'New password')}<input name="new" type="password" autoComplete="new-password" required minLength={6} /></label>
      <label>{t('Nhập lại mật khẩu mới', 'Confirm new password')}<input name="confirm" type="password" autoComplete="new-password" required minLength={6} /></label>
      <ErrorBox error={error} t={t} /><button className="primary" disabled={busy}>{t('Đổi mật khẩu', 'Change password')}</button>
    </form>
  </section>
}

function FilterChoices({ label, options, selected, change, t }: {
  label: string; options: string[]; selected: string[]; change: (values: string[] | null) => void; t: T
}) {
  return <fieldset className="compact">
    <legend>{label}</legend>
    <div className="inline filter-choices">{options.map(value => <label className="check" key={value}>
      <input type="checkbox" checked={selected.includes(value)} onChange={event => {
        change(event.target.checked ? [...selected, value] : selected.filter(item => item !== value))
      }} />{value}
    </label>)}</div>
    <button className="quiet" disabled={selected.length === options.length} onClick={() => change(null)}>{t('Chọn tất cả', 'Select all')}</button>
    <button className="quiet" disabled={!selected.length} onClick={() => change([])}>{t('Bỏ chọn tất cả', 'Clear selection')}</button>
  </fieldset>
}

export function AdminPage({ client, onChanged, lang, t }: { client: Client; onChanged: () => void; lang: Lang; t: T }) {
  const [tab, setTab] = useState<Tab>('overview')
  const [scoreFilter, setScoreFilter] = useState<string[] | null>(null)
  const [groupFilter, setGroupFilter] = useState<string[] | null>(null)
  const [data, setData] = useState<Overview | null>(null)
  const [error, setError] = useState<unknown>(null)

  useEffect(() => {
    let active = true
    client.get<Overview>('/admin/overview').then(result => { if (active) setData(result) })
      .catch(error => { if (active) setError(error) })
    return () => { active = false }
  }, [client])

  const tabs: [Tab, string][] = [['overview', t('Tổng quan', 'Overview')], ['ratings', t('Đánh giá', 'Ratings')],
    ['users', t('Người dùng', 'Users')], ['settings', t('Cài đặt', 'Settings')]]
  const format = (value: string | null) => value ? new Date(value).toLocaleString(lang === 'vi' ? 'vi-VN' : 'en-GB',
    { timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short', timeStyle: 'short' }) : '—'
  const scores = scoreValues.map(String)
  const groups = [...new Set(data?.ratings.map(row => row.user_group || '—'))].sort()
  const selectedScores = scoreFilter ?? scores
  const selectedGroups = groupFilter ?? groups
  const filtered = data?.ratings.filter(row => selectedScores.includes(String(row.overall)) && selectedGroups.includes(row.user_group || '—')) ?? []
  const groupCounts = new Map<string, number>()
  for (const row of data?.users ?? []) {
    const group = row.user_group || '—'
    groupCounts.set(group, (groupCounts.get(group) ?? 0) + 1)
  }
  const query = new URLSearchParams()
  if (!selectedScores.length || !selectedGroups.length) query.set('empty', 'true')
  else {
    scoreFilter?.forEach(score => query.append('score', score))
    groupFilter?.forEach(group => query.append('group', group))
  }

  return <>
    <div className="page-heading"><div><h1>{t('Quản trị', 'Administration')}</h1>
      <p>{t('Theo dõi người dùng, lịch đã chốt và đánh giá.', 'Track users, finalized schedules, and feedback.')}</p></div></div>
    <div className="tabs">{tabs.map(([id, label]) => <button key={id} className={tab === id ? 'selected' : ''}
      aria-pressed={tab === id} onClick={() => setTab(id)}>{label}</button>)}</div>
    <ErrorBox error={error} t={t} />
    {tab === 'settings' ? <PasswordForm client={client} t={t} onChanged={onChanged} /> :
      !data && !error ? <p role="status">{t('Đang tải báo cáo…', 'Loading report…')}</p> : null}
    {data && tab === 'overview' && <OverviewPanels data={data} lang={lang} t={t} />}
    {data && tab === 'ratings' && <section className="panel">
      <div className="section-head"><h2>{t('Đánh giá chi tiết', 'Rating details')}</h2>
        <a className="button" href={`${API}/admin/ratings.csv?${query}`}>{t('Tải CSV', 'Download CSV')}</a></div>
      <div className="form-grid">
        <FilterChoices label={t('Hài lòng chung', 'Overall satisfaction')} options={scores} selected={selectedScores} change={setScoreFilter} t={t} />
        <FilterChoices label={t('Nhóm người dùng', 'User group')} options={groups} selected={selectedGroups} change={setGroupFilter} t={t} />
      </div>
      <p className="muted" role="status">{filtered.length}/{data.ratings.length} {t('đánh giá', 'ratings')}</p>
      <div className="table-wrap"><table><thead><tr>{[t('Người dùng', 'User'), t('Nhóm', 'Group'), t('Tuần', 'Week'),
        t('Cập nhật', 'Updated'), t('Hài lòng', 'Satisfaction'), 'NPS', t('Cách dùng', 'Adoption'),
        t('Vấn đề', 'Issues'), t('Điều tốt', 'What worked'), t('Cần cải thiện', 'What to improve')].map(label =>
        <th key={label}>{label}</th>)}</tr></thead><tbody>{filtered.map(row => <tr key={row.id}>
          <th scope="row">{row.username}</th><td>{row.user_group ?? '—'}</td><td>{row.week_start}</td><td>{format(row.updated_at)}</td>
          <td>{row.overall}</td><td>{row.nps ?? '—'}</td><td>{row.adoption}</td>
          <td>{row.problems.join(' · ') || '—'}</td><td>{row.comment_good || '—'}</td><td>{row.comment_improve || '—'}</td>
        </tr>)}</tbody></table></div>
    </section>}
    {data && tab === 'users' && <><Bars values={Object.fromEntries(groupCounts)} label={t('Cơ cấu nhóm người dùng', 'User group distribution')}
      empty={t('Chưa có người dùng nào đăng ký.', 'No users have registered.')} /><section className="panel">
      <div className="section-head"><h2>{t('Danh sách người dùng', 'User list')}</h2>
        <a className="button" href={API + '/admin/users.csv'}>{t('Tải CSV', 'Download CSV')}</a></div>
      <div className="table-wrap"><table><thead><tr>{[
        t('Tên đăng nhập', 'Username'), t('Họ tên', 'Name'), t('Nhóm', 'Group'), 'Email', t('Đăng ký', 'Registered'),
        t('Lần đăng nhập gần nhất', 'Last sign-in'), t('Số lượt đăng nhập', 'Sign-ins'), t('Đánh giá', 'Ratings'),
      ].map(label => <th key={label}>{label}</th>)}</tr></thead><tbody>{data.users.map(user => <tr key={user.id}>
        <th scope="row">{user.username}</th><td>{user.full_name}</td><td>{user.user_group ?? '—'}</td><td>{user.email ?? '—'}</td>
        <td>{format(user.created_at)}</td><td>{format(user.last_login_at)}</td><td>{user.login_count}</td><td>{user.ratings}</td>
      </tr>)}</tbody></table></div>
    </section></>}
  </>
}
