import type { Lang } from '../lib/api'
import { tradeoffWording, type TradeoffPrompt } from '../lib/rating-tradeoffs'
import type { T } from './ui'

type TrendQuestion = TradeoffPrompt & { n: number; toward_a: number; balanced: number; toward_b: number }
type TrendPriority = { key: string; direction: 'a' | 'b'; count: number; rank: number }
export type UserTrendsData = { questions: TrendQuestion[]; priorities: TrendPriority[] }

export function UserTrends({ data, lang, t }: { data: UserTrendsData; lang: Lang; t: T }) {
  const locale = lang === 'vi' ? 'vi-VN' : 'en-GB'
  const percent = new Intl.NumberFormat(locale, { style: 'percent', maximumFractionDigits: 1 })
  const people = (count: number) => {
    const number = count.toLocaleString(locale)
    return t(`${number} người`, `${number} ${count === 1 ? 'person' : 'people'}`)
  }
  const questionsByKey = new Map(data.questions.map(question => [question.key, question]))
  const answered = data.questions.some(question => question.n > 0)
  return <section className="overview-block" aria-labelledby="admin-trends-title">
    <h2 id="admin-trends-title">{t('Xu hướng người dùng', 'User trends')}</h2>
    {answered ? <div className="overview-columns user-trends-columns">
      <section className="panel" aria-labelledby="admin-trends-distribution">
        <h3 id="admin-trends-distribution">{t('Lựa chọn ở mục B', 'Section B preferences')}</h3>
        <p className="muted overview-note">{t(
          'Mỗi tài khoản tính theo câu trả lời mới nhất cho từng câu.',
          'Each account counts once per question, using its latest answer.',
        )}</p>
        <ul className="trend-questions">
          {data.questions.map(question => {
            const wording = tradeoffWording(question, t)
            const groups = [
              { key: 'a', count: question.toward_a, label: t('Hướng A', 'Option A'), description: wording.a },
              { key: 'neutral', count: question.balanced, label: t('Trung lập', 'Neutral') },
              { key: 'b', count: question.toward_b, label: t('Hướng B', 'Option B'), description: wording.b },
            ]
            return <li key={question.key} className="trend-question">
              <div className="trend-question-head">
                <h4>{wording.title}</h4>
                {question.n > 0 && <span className="muted">{people(question.n)}</span>}
              </div>
              {question.n ? <>
                <div className="trend-bar" aria-hidden="true">{groups.map(group =>
                  <span key={group.key} data-direction={group.key} style={{ width: `${group.count / question.n * 100}%` }} />,
                )}</div>
                <dl className="trend-legend">{groups.map(group =>
                  <div key={group.key} data-direction={group.key}>
                    <dt><strong>{group.label}</strong>{group.description && <span>{group.description}</span>}</dt>
                    <dd><strong>{percent.format(group.count / question.n)}</strong><span>{people(group.count)}</span></dd>
                  </div>,
                )}</dl>
              </> : <p className="muted overview-note">{t('Chưa có câu trả lời.', 'No answers yet.')}</p>}
            </li>
          })}
        </ul>
      </section>
      <section className="panel trend-priorities" aria-labelledby="admin-trends-priorities">
        <h3 id="admin-trends-priorities">{t('Ưu tiên cải tiến theo lựa chọn', 'Improvement priorities by preference')}</h3>
        <p className="muted overview-note">{t(
          'Xếp theo số người ủng hộ giảm dần. Một hướng được xếp hạng khi có nhiều lựa chọn hơn cả hướng còn lại lẫn nhóm trung lập.',
          'Ranked by the number of supporters. A preference qualifies when it has more votes than each of the other two choices.',
        )}</p>
        {data.priorities.length ? <ol className="trend-ranking" role="list">
          {data.priorities.map(priority => {
            const question = questionsByKey.get(priority.key)
            if (!question) return null
            const wording = tradeoffWording(question, t)
            return <li key={priority.key} value={priority.rank} data-direction={priority.direction}>
              <span className="trend-rank"><span className="sr-only">{t('Hạng', 'Rank')} </span>{priority.rank}</span>
              <div>
                <p className="muted overview-note">{wording.title}</p>
                <strong>{wording[priority.direction]}</strong>
                <p className="trend-support">{people(priority.count)} · {percent.format(priority.count / question.n)}</p>
              </div>
            </li>
          })}
        </ol> : <p className="empty">{t('Chưa có hướng nào dẫn đầu rõ ràng.', 'No clear preference yet.')}</p>}
      </section>
    </div> : <div className="panel"><p className="empty">{t(
      'Chưa có câu trả lời mục B để tính xu hướng.',
      'No Section B answers to report yet.',
    )}</p></div>}
  </section>
}
