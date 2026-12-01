const RAW_SPECS = import.meta.glob("./YAML SPEC/**/*.yaml", {
  query: "?raw",
  import: "default",
  eager: true,
});

export const SPECS = Object.fromEntries(
  Object.entries(RAW_SPECS).map(([path, raw]) => [path.split("/").pop(), raw])
);

export function hasYamlSpec(fileName) {
  return Boolean(fileName && SPECS[fileName]);
}

export function specUrl(fileName) {
  return `#/spec/${encodeURIComponent(fileName)}`;
}
