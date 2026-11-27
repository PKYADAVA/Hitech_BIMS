/** The rules about attached files that need no screen, so they can be tested on their own. */

const IMAGE = /\.(jpe?g|png|gif|webp)(\?|$)/i;
const PDF = /\.pdf(\?|$)/i;
const OFFICE = /\.(docx?|xlsx?)$/i;

export const isImageFile = (name: string): boolean => IMAGE.test(name);

/** What the server will take, so a wrong file is caught before it is sent. Farm papers may also be
 *  Word or Excel; everything else is a picture or a PDF. The server checks again. */
export function acceptable(name: string, officeToo = false): boolean {
  return IMAGE.test(name) || PDF.test(name) || (officeToo && OFFICE.test(name));
}

/** A stored file's address: "/media/..." from the server, or already complete (cloud storage). */
export function fileUrl(mediaBase: string, url: string): string {
  if (/^https?:\/\//i.test(url)) return url;
  return `${mediaBase}${url.startsWith("/") ? "" : "/"}${url}`;
}
