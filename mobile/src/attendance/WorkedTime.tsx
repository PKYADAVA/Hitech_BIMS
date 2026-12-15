import React, { useEffect, useState } from "react";
import { StyleProp, Text, TextStyle } from "react-native";

import { MyAttendance } from "@/api/myAttendance";

import { formatDuration, workedSeconds } from "./duration";

/** Today's duration, counting up while the shift is open. Only this text redraws. */
export function WorkedTime({ data, fetchedAt, style }: {
  data: MyAttendance; fetchedAt: number; style?: StyleProp<TextStyle>;
}) {
  const [now, setNow] = useState(Date.now);
  const running = !!data.today.check_in_at && !data.today.check_out_at;
  useEffect(() => {
    if (!running) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);

  const seconds = workedSeconds(data, fetchedAt, now);
  return (
    <Text style={[style, { fontVariant: ["tabular-nums"] }]}>
      {seconds === null ? data.today.hours || "-" : formatDuration(seconds)}
    </Text>
  );
}
