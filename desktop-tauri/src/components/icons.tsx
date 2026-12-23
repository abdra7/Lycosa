// The icon set ships with the app: no icon font, no network.

import { ICONS, type IconName, type Shape } from "./solarIcons";

export type { IconName };

/** A name that isn't in the set shows the plain circle. */
export function Icon({ name, size = 18, className }: { name: IconName | string; size?: number; className?: string }) {
  const shapes: Shape[] = name in ICONS ? ICONS[name as IconName] : ICONS.circle;
  return (
    <svg className={className} width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      {shapes.map((s, i) => {
        const look = {
          ...(s.fill ? { fill: "currentColor" } : { stroke: "currentColor", strokeWidth: s.width ?? 1.5 }),
          strokeLinecap: s.cap && ("round" as const),
          strokeLinejoin: s.join && ("round" as const),
          transform: s.transform,
        };
        if (s.circle) return <circle key={i} cx={s.circle[0]} cy={s.circle[1]} r={s.circle[2]} {...look} />;
        if (s.ellipse) return <ellipse key={i} cx={s.ellipse[0]} cy={s.ellipse[1]} rx={s.ellipse[2]} ry={s.ellipse[3]} {...look} />;
        return <path key={i} d={s.d} {...look} />;
      })}
    </svg>
  );
}
