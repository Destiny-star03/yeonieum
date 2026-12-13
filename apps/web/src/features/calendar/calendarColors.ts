import { tone } from "./dates";

// Rainbow first (빨주노초파남보), then the extra hues, then the quiet neutrals.
export const calendarPalette = [
  { value: "red", name: "빨강", hex: "#e5484d" },
  { value: "orange", name: "주황", hex: "#f08c2e" },
  { value: "yellow", name: "노랑", hex: "#e8b500" },
  { value: "green", name: "초록", hex: "#3fa66b" },
  { value: "blue", name: "파랑", hex: "#2f7fd8" },
  { value: "indigo", name: "남색", hex: "#4b5bbd" },
  { value: "violet", name: "보라", hex: "#8e5bd0" },
  { value: "pink", name: "분홍", hex: "#d6609a" },
  { value: "mint", name: "민트", hex: "#2fb39a" },
  { value: "sky", name: "하늘", hex: "#36a3d9" },
  { value: "sand", name: "샌드", hex: "#b8a58c" },
  { value: "stone", name: "스톤", hex: "#8894a1" },
  { value: "clay", name: "클레이", hex: "#b07a5e" },
  { value: "ink", name: "잉크", hex: "#1b2733" },
] as const;

export type CalendarColor = (typeof calendarPalette)[number]["value"];

/** Organizations without a chosen color take the rainbow in list order (see tone). */
export const toneColors = calendarPalette.slice(0, 7).map((c) => c.hex);

export function isCalendarColor(value: unknown): value is CalendarColor {
  return calendarPalette.some((color) => color.value === value);
}

export function calendarColorHex(orgId: string, color?: CalendarColor) {
  return (
    calendarPalette.find((option) => option.value === color)?.hex ||
    toneColors[tone(orgId)]
  );
}
