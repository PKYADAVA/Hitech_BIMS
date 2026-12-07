import { useQuery } from "@tanstack/react-query";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import type { PicklistConfig } from "@/config/picklists";

export async function fetchPicklistConfig(): Promise<PicklistConfig> {
  const resp = await http.get<Envelope<PicklistConfig>>("/picklists/field-config");
  return resp.data.data;
}

/**
 * The admin's drop-down choices for the fields the web binds to a pick list.
 *
 * Cached for a while and persisted with the rest of the query cache, so a form opened offline still
 * gets the last answer. An older server has no such endpoint; that is treated as "no answer", and
 * the form keeps its plain text boxes.
 */
export function usePicklistConfig(): PicklistConfig | undefined {
  const { data } = useQuery({
    queryKey: ["picklists", "field-config"],
    queryFn: fetchPicklistConfig,
    staleTime: 10 * 60 * 1000,
    retry: false,
  });
  return data;
}
