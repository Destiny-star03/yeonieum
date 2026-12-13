import type { CSSProperties } from "react";

type Spending = { spent_on: string; amount: number };

const won = (amount: number) => `${amount.toLocaleString("ko-KR")}원`;
/** Axis labels in 만원, the unit people read budgets in. */
const axis = (amount: number) =>
  amount === 0
    ? "0"
    : amount >= 10000
      ? `${(amount / 10000).toLocaleString("ko-KR", { maximumFractionDigits: 1 })}만`
      : amount.toLocaleString("ko-KR");

/** A round step so three gridlines cover the busiest month. */
function gridStep(peak: number) {
  const raw = Math.max(peak, 1) / 3;
  const power = 10 ** Math.floor(Math.log10(raw));
  const nice = [1, 2, 2.5, 5, 10].find((m) => m * power >= raw) ?? 10;
  return nice * power;
}

function seoulMonth() {
  const parts = new Intl.DateTimeFormat("en", {
    timeZone: "Asia/Seoul",
    year: "numeric",
    month: "numeric",
  }).formatToParts(new Date());
  const pick = (type: string) =>
    Number(parts.find((part) => part.type === type)?.value);
  return { year: pick("year"), month: pick("month") };
}

/**
 * Actual spending per month of the budget year. Every recorded expense counts,
 * whatever its review state, exactly like the annual balance above it.
 */
export default function MonthlySpending({
  year,
  expenses,
}: {
  year: number;
  expenses: Spending[];
}) {
  const months = Array.from({ length: 12 }, (_, index) => ({
    month: index + 1,
    amount: 0,
    count: 0,
  }));
  for (const expense of expenses) {
    const [y, m] = expense.spent_on.split("-").map(Number);
    if (y !== year || !months[m - 1]) continue;
    months[m - 1].amount += expense.amount;
    months[m - 1].count += 1;
  }
  const total = months.reduce((sum, month) => sum + month.amount, 0);
  const peak = months.reduce((top, month) =>
    month.amount > top.amount ? month : top,
  );
  const step = gridStep(peak.amount);
  const ceiling = step * 3;
  const now = seoulMonth();
  const future = (month: number) =>
    year > now.year || (year === now.year && month > now.month);

  return (
    <section
      className="finance-monthly"
      aria-labelledby="finance-monthly-title"
    >
      <div className="finance-monthly-heading">
        <h3 id="finance-monthly-title">월별 사용액</h3>
        <p>
          {total > 0 ? (
            <>
              {year}년 사용 <strong>{won(total)}</strong> · 가장 많이 쓴 달{" "}
              {peak.month}월
            </>
          ) : (
            "지출결의서를 작성하면 달마다 쓴 금액이 쌓입니다."
          )}
        </p>
      </div>
      <div className="finance-monthly-chart" aria-hidden="true">
        {[3, 2, 1, 0].map((line) => (
          <div
            key={line}
            className="finance-monthly-grid"
            style={{ bottom: `${(line / 3) * 100}%` }}
          >
            <span>{axis(step * line)}</span>
          </div>
        ))}
        <ol>
          {months.map(({ month, amount, count }) => (
            <li
              key={month}
              className={future(month) ? "is-future" : undefined}
              data-current={
                year === now.year && month === now.month ? "true" : undefined
              }
            >
              <div
                className="finance-monthly-column"
                style={
                  { "--bar": `${(amount / ceiling) * 100}%` } as CSSProperties
                }
              >
                {amount > 0 && (
                  <span className="finance-monthly-bar">
                    {month === peak.month && (
                      <em className="finance-monthly-peak">{axis(amount)}</em>
                    )}
                  </span>
                )}
                <span className="finance-monthly-tip" role="tooltip">
                  <b>
                    {year}년 {month}월
                  </b>
                  {count > 0 ? `${won(amount)} · ${count}건` : "지출 없음"}
                </span>
              </div>
              <span className="finance-monthly-label">
                {month}
                <span className="finance-monthly-unit">월</span>
              </span>
            </li>
          ))}
        </ol>
      </div>
      <table className="sr-only">
        <caption>
          {year}년 월별 사용액
        </caption>
        <thead>
          <tr>
            <th scope="col">월</th>
            <th scope="col">사용액</th>
            <th scope="col">건수</th>
          </tr>
        </thead>
        <tbody>
          {months.map(({ month, amount, count }) => (
            <tr key={month}>
              <th scope="row">{month}월</th>
              <td>{won(amount)}</td>
              <td>{count}건</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
