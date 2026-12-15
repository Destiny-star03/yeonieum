/** Faint strands across the canvas: the many records 연이음 ties together. */
const strands = [
  { d: "M-80 250 C 320 120, 640 420, 980 260 S 1460 140, 1700 300", w: 1.6 },
  { d: "M-80 330 C 260 260, 560 520, 900 360 S 1400 230, 1700 380", w: 1 },
  { d: "M-80 470 C 340 380, 700 640, 1040 470 S 1420 360, 1700 520", w: 2 },
  { d: "M-80 560 C 300 640, 620 420, 960 580 S 1380 700, 1700 560", w: 1 },
  { d: "M-80 700 C 380 600, 720 820, 1060 690 S 1440 600, 1700 760", w: 1.4 },
  { d: "M-80 820 C 300 900, 660 700, 1000 830 S 1420 920, 1700 800", w: 1 },
];

export default function LoginBackdrop() {
  return (
    <svg
      className="login-backdrop"
      viewBox="0 0 1600 1000"
      preserveAspectRatio="xMidYMid slice"
      aria-hidden="true"
      focusable="false"
    >
      <g className="login-strands">
        {strands.map((strand, index) => (
          <path key={index} d={strand.d} strokeWidth={strand.w} />
        ))}
      </g>
    </svg>
  );
}
