import type { ReactNode } from "react";
import { Link } from "react-router";
import { ChevronRight, Mic, Crosshair, Flame, SquarePen } from "lucide-react";

export function MetricCards({
  values,
  renderChart,
}: {
  renderChart: (index: number, color: string) => ReactNode;
  values: { total: number; mocks: number; mastery: number | null; streak: number };
}) {
  const cards = [
    [SquarePen, "累计刷题", values.total, "题", "blue"],
    [Mic, "模拟面试", values.mocks, "次", "purple"],
    [Crosshair, "综合掌握度", values.mastery, "%", "green"],
    [Flame, "连续学习", values.streak, "天", "orange"],
  ] as const;
  return (
    <section className="metrics" aria-label="学习统计">
      {cards.map(([Icon, label, value, unit, color], index) => (
        <div key={label} className={"card metric " + color}>
          <div className="metric-label">
            <span className="tile">
              <Icon size={18} />
            </span>
            {label}
          </div>
          <div className="metric-value">
            {value ?? "待复测"}
            {value != null && <small>{unit}</small>}
          </div>
          {renderChart(index, color)}
        </div>
      ))}
    </section>
  );
}

function point(index: number, radius: number) {
  const angle = (Math.PI * index) / 3;
  return [180 + Math.sin(angle) * radius, 124 - Math.cos(angle) * radius];
}

export function SkillRadar({ skills, report }: { skills: { label: string; value: number }[]; report?: string }) {
  const polygon = (r?: number) => skills.map((s, i) => point(i, r ?? s.value * 0.96).join(",")).join(" ");
  return (
    <section className="card radar">
      <div className="section-title">
        <h2>能力雷达</h2>
        {report && (
          <Link to={report} className="more">
            查看报告
            <ChevronRight size={15} />
          </Link>
        )}
      </div>
      <svg viewBox="0 0 360 247" role="img" aria-label={skills.map((s) => s.label + s.value + "分").join("，")}>
        <defs>
          <linearGradient id="radar-fill" x1=".3" y1="0" x2=".6" y2="1">
            <stop stopColor="#4875ff" stopOpacity=".32" />
            <stop offset="1" stopColor="#659dff" stopOpacity=".13" />
          </linearGradient>
        </defs>
        {[96, 76.8, 57.6, 38.4, 19.2].map((r) => (
          <polygon key={r} points={polygon(r)} stroke="#dfe6f1" fill="none" />
        ))}
        {skills.map(({ label }, i) => {
          const [x, y] = point(i, 96);
          const side = i % 3 === 0 ? 0 : i < 3 ? 1 : -1;
          return (
            <g key={label}>
              <line x1="180" y1="124" x2={x} y2={y} stroke="#e2e7f1" />
              <text
                x={x + 10 * side}
                y={y + (side ? 4 : i === 0 ? -13 : 22)}
                textAnchor={side ? (side > 0 ? "start" : "end") : "middle"}
              >
                {label}
              </text>
            </g>
          );
        })}
        <polygon points={polygon(86.4)} stroke="#a6b6d0" strokeDasharray="4 4" strokeWidth="1.5" fill="none" />
        <polygon
          points={polygon()}
          stroke="var(--blue)"
          strokeLinejoin="round"
          strokeWidth="2.2"
          fill="url(#radar-fill)"
        />
        {skills.map(({ label, value }, i) => {
          const [x, y] = point(i, value * 0.96);
          return (
            <circle key={label} r="4" cx={x} cy={y} stroke="white" strokeWidth="1.5" fill="var(--blue)">
              <title>
                {label} {value} 分
              </title>
            </circle>
          );
        })}
      </svg>
      <div className="legend">
        <span>当前水平</span>
        <span>目标水平</span>
      </div>
    </section>
  );
}
