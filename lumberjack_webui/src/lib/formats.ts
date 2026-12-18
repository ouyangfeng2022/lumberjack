import { BINARY_FORMAT_NAMES, FORMAT_EXTENSIONS } from "./formats.generated";

export { FORMAT_EXTENSIONS };
export type InputFormat = keyof typeof FORMAT_EXTENSIONS;
export type FileFormat = InputFormat | "auto";
const BINARY_FORMATS = new Set<InputFormat>(BINARY_FORMAT_NAMES);
export const FORMATS = Object.keys(FORMAT_EXTENSIONS) as InputFormat[];
export const TEXT_FORMATS = FORMATS.filter(
  (format) => !BINARY_FORMATS.has(format),
);
export const ACCEPTED_FILES = Object.values(FORMAT_EXTENSIONS)
  .flatMap((value) => value.split(" ").map((suffix) => "." + suffix))
  .join(",");

export function detectFormat(name: string): InputFormat {
  const suffix = name.split(".").at(-1)?.toLowerCase();
  return (
    FORMATS.find((format) =>
      (FORMAT_EXTENSIONS[format] as string).split(" ").includes(suffix ?? ""),
    ) ?? "markdown"
  );
}
export function isBinaryFormat(format: InputFormat): boolean {
  return BINARY_FORMATS.has(format);
}
export interface DocumentInput {
  text: string;
  file: File | null;
  format: FileFormat;
}
export function resolvedFormat(input: DocumentInput): InputFormat {
  return input.format === "auto"
    ? detectFormat(input.file?.name ?? "document.md")
    : input.format;
}
export function inputFilename(input: DocumentInput): string {
  return (
    input.file?.name ??
    "document." + FORMAT_EXTENSIONS[resolvedFormat(input)].split(" ")[0]
  );
}
