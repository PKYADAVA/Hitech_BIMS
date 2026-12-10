import { composeAddress } from "./deliveryChallan";

export { composeAddress };

/**
 * A saved address back into the boxes it was written from, as the web's
 * parseComposedAddress does. The address is one line of text, so the pieces are
 * read off the end: an all-digit last part is the pincode, a part naming a known
 * state is the state, the next is the city, and whatever is left (commas and all)
 * is the street. A short address is therefore all street, never mangled.
 */
export function parseComposedAddress(current: string, states: string[]) {
  const parts = (current || "").split(",").map((p) => p.trim()).filter(Boolean);
  let city = "";
  let state = "";
  let pincode = "";
  if (!parts.length) return { street: "", city, state, pincode };
  if (parts.length > 1 && /^\d{4,10}$/.test(parts[parts.length - 1])) pincode = parts.pop()!;
  if (parts.length > 1 && states.includes(parts[parts.length - 1])) state = parts.pop()!;
  if (parts.length > 1) city = parts.pop()!;
  return { street: parts.join(", "), city, state, pincode };
}
