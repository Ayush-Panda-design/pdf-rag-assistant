/** Returns a user-facing problem with the file, or null if it is fine to upload. */
export function validatePdf(file: File, maxMb: number): string | null {
  const looksLikePdf = file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
  if (!looksLikePdf) return "Please choose a PDF file.";
  if (file.size === 0) return "That file is empty.";
  if (file.size > maxMb * 1024 * 1024) return `That file is larger than ${maxMb} MB.`;
  // The server checks the real contents; this only avoids obviously wasted uploads.
  return null;
}
