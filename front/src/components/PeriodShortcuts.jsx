import { PERIOD_PRESETS } from "../pages/statisticsData.js";

// 기간 바로가기(3개월·6개월·12개월·전체 기간). 날짜 칸 옆에 한 덩어리로 두고, 지금 기간과 같은 것을 눌린 모양으로 보인다.
// 전체 현황과 통계가 함께 쓴다. active: 지금 기간과 같은 바로가기의 값(없으면 null), onPick(값): 누른 바로가기.
export default function PeriodShortcuts({ active = null, onPick }) {
  return <div className="period-shortcuts" role="group" aria-label="기간 바로가기">
    {PERIOD_PRESETS.map(([months, label]) => <button key={label} type="button" aria-pressed={active === months} onClick={() => onPick(months)}>{label}</button>)}
  </div>;
}
