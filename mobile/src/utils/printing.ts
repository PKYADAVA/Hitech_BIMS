/**
 * Handing a document to the phone's printer or share sheet.
 *
 * The native parts are loaded when used, so an app build without them says so
 * instead of failing to start.
 */

/** A document number as a file name: "Challan-HF/DC/26" has no slashes in it. */
export const fileName = (name: string, extension: "pdf" | "png" | "csv") =>
  `${name.replace(/[^A-Za-z0-9._-]+/g, "-")}.${extension}`;

export async function printSheet(html: string): Promise<void> {
  const Print = await import("expo-print");
  try {
    await Print.printAsync({ html });
  } catch (e) {
    // Closing the print dialog is not a failure.
    if (!/did not complete|cancel/i.test((e as { message?: string })?.message ?? "")) throw e;
  }
}

async function share(uri: string, mimeType: string, title: string) {
  const Sharing = await import("expo-sharing");
  await Sharing.shareAsync(uri, { mimeType, dialogTitle: title });
}

async function freshFile(name: string, extension: "pdf" | "png" | "csv") {
  const files = await import("expo-file-system/legacy");
  const uri = `${files.cacheDirectory}${fileName(name, extension)}`;
  await files.deleteAsync(uri, { idempotent: true });
  return { files, uri };
}

export async function sharePdf(html: string, name: string): Promise<void> {
  const Print = await import("expo-print");
  // A4, in points.
  const made = await Print.printToFileAsync({ html, width: 595, height: 842 });
  const { files, uri } = await freshFile(name, "pdf");
  await files.moveAsync({ from: made.uri, to: uri });
  await share(uri, "application/pdf", name);
}

export async function shareImage(base64: string, name: string): Promise<void> {
  const { files, uri } = await freshFile(name, "png");
  await files.writeAsStringAsync(uri, base64, { encoding: files.EncodingType.Base64 });
  await share(uri, "image/png", name);
}

/** A list the server made as CSV, to save or send on. */
export async function shareCsv(text: string, name: string): Promise<void> {
  const { files, uri } = await freshFile(name, "csv");
  await files.writeAsStringAsync(uri, text);
  await share(uri, "text/csv", name);
}
