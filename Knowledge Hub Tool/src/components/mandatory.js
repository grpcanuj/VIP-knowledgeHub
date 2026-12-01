export function mandatoryLabel(value = "") {
  if (value.startsWith("Mandatory")) return "Mandatory";
  if (value.startsWith("Conditional")) return "Conditional";
  return value || "—";
}

export function mandatoryPill(value = "") {
  if (value.startsWith("Mandatory")) return "pill-pub";
  if (value.startsWith("Conditional")) return "pill-conf";
  return "pill-neutral";
}
