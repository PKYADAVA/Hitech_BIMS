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

/** One of a party's delivery addresses, as the web's shipping modal keeps it. */
export interface ShippingAddress {
  /** A number once saved; a local mark while its customer is still being added. */
  id: number | string;
  label: string;
  address: string;
  contact_person: string;
  mobile: string;
  is_default: boolean;
}

/** The delivery address the page shows: the default one, else the first. */
export const shownAddress = (list: ShippingAddress[]): ShippingAddress | undefined =>
  list.find((a) => a.is_default) ?? list[0];

/** The list with one address made the only default. */
export const withDefault = (list: ShippingAddress[], id: ShippingAddress["id"]) =>
  list.map((a) => ({ ...a, is_default: String(a.id) === String(id) }));
