import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';

// Keep each line attached to its own card as text wraps or the viewport changes.
export function EvidenceMap({ children }: { children: ReactNode }) {
  const root = useRef<HTMLDivElement>(null);
  const [lines, set] = useState<{ path: string; suggest: boolean }[]>([]);
  useLayoutEffect(() => {
    const el = root.current!,
      center = el.querySelector('article');
    if (!center) return;
    const cards = Array.from(el.querySelectorAll<HTMLElement>('.rd-edge'));
    const measure = () => {
      const box = el.getBoundingClientRect(),
        c = center.getBoundingClientRect();
      set(
        cards.flatMap((card) => {
          const b = card.getBoundingClientRect(),
            left = b.right < c.left;
          if (!left && b.left < c.right) return [];
          const x = (left ? b.right : b.left) - box.left,
            y = b.top + b.height / 2 - box.top;
          const end = (left ? c.left : c.right) - box.left,
            target = c.top + c.height / 2 - box.top,
            mid = (x + end) / 2;
          return [
            {
              path:
                'M ' +
                x +
                ' ' +
                y +
                ' C ' +
                mid +
                ' ' +
                y +
                ' ' +
                mid +
                ' ' +
                target +
                ' ' +
                end +
                ' ' +
                target,
              suggest: card.dataset.suggest === 'true',
            },
          ];
        }),
      );
    };
    const observer = new ResizeObserver(measure);
    [el, center, ...cards].forEach((n) => observer.observe(n));
    measure();
    return () => observer.disconnect();
  }, [children]);
  return (
    <div className="rd-map" ref={root}>
      <svg aria-hidden="true" className="rd-lines">
        {lines.map((l, i) => (
          <path
            key={i}
            d={l.path}
            stroke="currentColor"
            fill="none"
            strokeWidth="1.5"
            strokeDasharray={l.suggest ? '5 5' : undefined}
          />
        ))}
      </svg>
      {children}
    </div>
  );
}
