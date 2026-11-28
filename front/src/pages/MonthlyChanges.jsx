import { ton, won, signedPct } from "./Detail/data.js";

// 통계의 "월별 합계와 증감률" 표. 사용량과 요금을 한 묶음씩 두고, 묶음 머리글에 무엇의 값인지와 단위를 한 번만 적는다.
// 전에는 "전월 대비"와 "전년 같은 달 대비"가 두 번씩 나와 어느 값의 증감률인지 알 수 없었다.
// usage·fee: monthlyChanges의 결과(months와 같은 순서). billingOnly: 청구 전용 계량기만 조회해 일일 사용량 묶음이 없다.
const COLUMNS = ["합계", "전월 대비", "전년 같은 달 대비", "전년 같은 달"];

export default function MonthlyChanges({ months, usage, fee, billingOnly = false }) {
  const groups = [!billingOnly && { title: "일일 사용량 (톤)", rows: usage, format: ton }, { title: "청구 요금 (원)", rows: fee, format: won }].filter(Boolean);
  return <div className="table-wrap"><table className="data-table stats-monthly"><caption className="sr-only">월별 합계와 전월·전년 같은 달 대비 증감률</caption>
    <thead>
      <tr><th rowSpan={2}>월</th>{groups.map((group) => <th key={group.title} colSpan={COLUMNS.length} scope="colgroup" className="stats-group-head">{group.title}</th>)}</tr>
      <tr>{groups.map((group) => COLUMNS.map((label, i) => <th key={group.title + label} scope="col" className={i ? "num" : "num stats-group-start"}>{label}</th>))}</tr>
    </thead>
    <tbody>{months.map((month, i) => <tr key={month}><td>{month}</td>{groups.map((group) => {
      const row = group.rows[i];
      return [<td key={group.title + "value"} className="num stats-group-start">{group.format(row.value)}{row.partial && <small>일부</small>}</td>,
        <td key={group.title + "mom"} className="num">{signedPct(row.mom)}</td>,
        <td key={group.title + "yoy"} className="num">{signedPct(row.yoy)}</td>,
        <td key={group.title + "base"} className="num">{group.format(row.yoyBase)}</td>];
    })}</tr>)}</tbody>
  </table></div>;
}
