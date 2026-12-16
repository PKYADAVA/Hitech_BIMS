import { useNavigation } from "@react-navigation/native";
import React, { useLayoutEffect } from "react";
import { Pressable, Text, View } from "react-native";

import { useLogoutGate } from "@/attendance/logoutGate";
import { MyAttendanceScreen } from "@/screens/MyAttendanceScreen";
import { useAuthStore } from "@/store/authStore";
import { makeStyles, spacing, type, useTheme } from "@/theme";
import { confirm } from "@/ui/confirm";

/** All of BIMS there is before Punch In: the attendance screen, and a way out. */
export function PunchGateScreen() {
  const styles = useStyles();
  const { colors } = useTheme();
  const navigation = useNavigation();
  const logout = useAuthStore((s) => s.logout);
  // Still holds back a sign out that would strand a saved Punch Out.
  const blocked = useLogoutGate(() => {});

  useLayoutEffect(() => {
    const signOut = async () => {
      if (await blocked()) return;
      if (await confirm({
        title: "Log out", message: "Are you sure you want to sign out?",
        confirmLabel: "Log out", destructive: true,
      })) await logout();
    };
    navigation.setOptions({
      headerRight: () => (
        <Pressable onPress={signOut} accessibilityRole="button" hitSlop={10}>
          <Text style={{ color: colors.onDark, fontWeight: "700" }}>Log out</Text>
        </Pressable>
      ),
    });
  }, [navigation, blocked, logout, colors.onDark]);

  return (
    <View style={styles.fill}>
      <Text style={styles.note}>Punch in to use BIMS.</Text>
      <MyAttendanceScreen />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  fill: { flex: 1, backgroundColor: colors.bg },
  note: { ...type.body, color: colors.text, textAlign: "center", paddingTop: spacing.md },
}));
