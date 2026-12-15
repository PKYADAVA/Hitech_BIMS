import React, { useEffect, useState } from "react";
import { Text } from "react-native";

import { checkContact } from "@/api/whatsapp";
import { makeStyles, spacing, type } from "@/theme";

/**
 * The web's note under a typed number: whether WhatsApp's provider has seen it.
 * Advice only — it is not a "has WhatsApp" check and never stops a send.
 */
export function ContactHint({ phone }: { phone: string }) {
  const styles = useStyles();
  const [known, setKnown] = useState<boolean | null>(null);

  useEffect(() => {
    setKnown(null);
    const number = phone.trim();
    if (number.length < 10) return;
    let current = true;
    const timer = setTimeout(() => {
      // Not every screen's user may ask; then there is simply no note.
      checkContact(number).then((answer) => { if (current) setKnown(answer); }).catch(() => {});
    }, 500);
    return () => { current = false; clearTimeout(timer); };
  }, [phone]);

  if (known === null) return null;
  return (
    <Text style={[styles.hint, !known && styles.unknown]}>
      {known ? "Known contact"
        : "No prior record for this number — not a guarantee it has WhatsApp, just unverified."}
    </Text>
  );
}

const useStyles = makeStyles((colors) => ({
  hint: { ...type.caption, color: colors.success, marginTop: -spacing.md, marginBottom: spacing.md },
  unknown: { color: "#b45309" },
}));
