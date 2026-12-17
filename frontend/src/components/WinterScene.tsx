import type { CSSProperties } from 'react';

// Decorative winter backdrop: hills, pine trees, a snowman and falling snow.
// Holiday-agnostic on purpose (no ornaments, lights or symbols). Purely
// visual: hidden from screen readers and never catches clicks.

const FLAKES = 42;

// Small deterministic pseudo-random so the scene is stable between renders
// and in tests (no Math.random in render).
function rand(seed: number): number {
  const x = Math.sin(seed * 9301 + 49297) * 233280;
  return x - Math.floor(x);
}

const flakes = Array.from({ length: FLAKES }, (_, i) => ({
  left: `${(rand(i + 1) * 100).toFixed(2)}%`,
  size: `${(3 + rand(i + 101) * 5).toFixed(1)}px`,
  duration: `${(12 + rand(i + 201) * 14).toFixed(1)}s`,
  delay: `-${(rand(i + 301) * 26).toFixed(1)}s`,
  drift: `${(-30 + rand(i + 401) * 60).toFixed(0)}px`,
  rest: (36 + rand(i + 601) * 60).toFixed(0),
  opacity: (0.45 + rand(i + 501) * 0.5).toFixed(2),
}));

function Pine({ x, y, scale, sway }: { x: number; y: number; scale: number; sway?: boolean }) {
  return (
    <g transform={`translate(${x} ${y}) scale(${scale})`}>
      <g className={sway ? 'winter-sway' : undefined}>
        <rect x="-5" y="-14" width="10" height="16" fill="#6b4a32" />
        <path d="M0 -150 L-34 -92 L-20 -92 L-48 -48 L-30 -48 L-62 -10 L62 -10 L30 -48 L48 -48 L20 -92 L34 -92 Z" fill="#2f6d5a" />
        <path d="M0 -150 L-14 -126 L0 -130 L14 -126 Z M-22 -92 L-8 -100 L10 -94 L20 -92 Z M-30 -48 L-6 -58 L18 -50 L30 -48 Z" fill="#f7fbff" />
      </g>
    </g>
  );
}

export function WinterScene() {
  return (
    <div className="winter-scene" aria-hidden="true" data-testid="winter-scene">
      <svg className="winter-land" viewBox="0 0 1440 320" preserveAspectRatio="xMidYMax slice" focusable="false">
        <path d="M0 210 C180 150 340 170 520 196 C700 222 860 150 1040 160 C1220 170 1340 200 1440 186 V320 H0 Z" fill="#dcebf5" />
        <Pine x={90} y={232} scale={0.7} />
        <Pine x={170} y={218} scale={0.9} sway />
        <Pine x={1210} y={206} scale={0.85} sway />
        <Pine x={1300} y={222} scale={0.65} />
        <Pine x={1380} y={214} scale={0.95} sway />
        <path d="M0 262 C220 228 420 236 640 256 C860 276 1100 232 1440 248 V320 H0 Z" fill="#f4f9fd" />
        <Pine x={40} y={300} scale={1.1} sway />
        <Pine x={1110} y={292} scale={0.8} />

        <g className="winter-snowman" transform="translate(300 292)">
          <ellipse cx="0" cy="4" rx="46" ry="8" fill="#d3e4ef" />
          <circle cx="0" cy="-26" r="34" fill="#ffffff" stroke="#c9dceb" strokeWidth="2" />
          <circle cx="0" cy="-80" r="25" fill="#ffffff" stroke="#c9dceb" strokeWidth="2" />
          <circle cx="0" cy="-122" r="18" fill="#ffffff" stroke="#c9dceb" strokeWidth="2" />
          <circle cx="-6" cy="-126" r="2.4" fill="#22313f" />
          <circle cx="6" cy="-126" r="2.4" fill="#22313f" />
          <path d="M0 -121 L16 -117 L0 -116 Z" fill="#e8893a" />
          <circle cx="0" cy="-86" r="2.6" fill="#22313f" />
          <circle cx="0" cy="-74" r="2.6" fill="#22313f" />
          <path d="M-20 -106 Q0 -98 20 -106 L20 -100 Q0 -92 -20 -100 Z" fill="#3a7fb0" />
          <path className="winter-scarf" d="M10 -102 L18 -78 L10 -77 L4 -100 Z" fill="#3a7fb0" />
          <path d="M-24 -84 L-58 -104 M-46 -97 L-52 -110" stroke="#6b4a32" strokeWidth="3" strokeLinecap="round" />
          <path d="M24 -84 L58 -100 M48 -95 L56 -108" stroke="#6b4a32" strokeWidth="3" strokeLinecap="round" />
          <path d="M-15 -138 L15 -138 L12 -146 L-12 -146 Z" fill="#2c4a63" />
        </g>
      </svg>

      <div className="winter-snow">
        {flakes.map((f, i) => (
          <span
            key={i}
            className="winter-flake"
            style={
              {
                left: f.left,
                width: f.size,
                height: f.size,
                opacity: f.opacity,
                animationDuration: f.duration,
                animationDelay: f.delay,
                '--drift': f.drift,
                '--rest': f.rest,
              } as CSSProperties
            }
          />
        ))}
      </div>
    </div>
  );
}
