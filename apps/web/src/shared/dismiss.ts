import { useEffect, type RefObject } from "react";

/**
 * Floating panels close when you click elsewhere or press Escape.
 * `ref` wraps both the toggle button and the panel, so clicking the toggle still toggles.
 */
export function useDismiss(
  ref: RefObject<HTMLElement | null>,
  open: boolean,
  onClose: () => void,
) {
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (!ref.current?.contains(event.target as Node)) onClose();
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open, ref, onClose]);
}

/**
 * `<details data-dismiss>` used as a dropdown menu closes on a click outside, on Escape,
 * and after one of its buttons is chosen (checkboxes and selects inside keep it open).
 * Installed once for the whole app.
 */
export function installDetailsDismiss() {
  const openMenus = () =>
    document.querySelectorAll<HTMLDetailsElement>(
      "details[data-dismiss][open]",
    );
  document.addEventListener("pointerdown", (event) => {
    for (const menu of openMenus())
      if (!menu.contains(event.target as Node)) menu.open = false;
  });
  document.addEventListener("click", (event) => {
    const choice = (event.target as Element).closest?.("button");
    const menu = choice?.closest<HTMLDetailsElement>("details[data-dismiss]");
    if (menu && !choice?.closest("summary")) menu.open = false;
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    for (const menu of openMenus()) {
      menu.open = false;
      menu.querySelector("summary")?.focus();
    }
  });
}
