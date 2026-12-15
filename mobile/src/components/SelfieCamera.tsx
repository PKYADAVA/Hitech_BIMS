import { CameraView, useCameraPermissions } from "expo-camera";
import React, { useEffect, useRef, useState } from "react";
import { Image, Linking, Modal, Pressable, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { SelfieRequest, useSelfieStore } from "@/attendance/selfie";
import { withPrivilegedUI } from "@/lockSuppress";
import { makeStyles, radius, spacing, type } from "@/theme";
import { AppIcon } from "./AppIcon";

/**
 * The selfie taken at a punch, on the app's own screen so that it can carry a
 * Cancel button: the phone's camera app offers no way to say "no photo".
 */
export function SelfieCamera() {
  const request = useSelfieStore((s) => s.request);
  if (!request) return null;
  return <Camera request={request} />;
}

function Camera({ request }: { request: SelfieRequest }) {
  const [permission, ask] = useCameraPermissions();
  const [photo, setPhoto] = useState("");
  const [ready, setReady] = useState(false);
  const [broken, setBroken] = useState(false);
  const camera = useRef<CameraView>(null);
  const busy = useRef(false);
  const asked = useRef(false);
  const styles = useStyles();
  const insets = useSafeAreaInsets();

  useEffect(() => {
    if (!permission || permission.granted || !permission.canAskAgain || asked.current) return;
    asked.current = true;
    // The system's dialog must not read as the app being put away (App Lock).
    void withPrivilegedUI(ask);
  }, [permission, ask]);

  const shoot = async () => {
    if (busy.current || !ready) return;
    busy.current = true;
    try {
      const shot = await camera.current?.takePictureAsync({ quality: 0.5, exif: false });
      if (shot?.uri) setPhoto(shot.uri);
    } catch {
      setBroken(true);
    } finally {
      busy.current = false;
    }
  };

  const allowed = !!permission?.granted;
  const problem = broken ? "The camera could not be opened."
    : permission && !allowed ? "The camera is not allowed for this app." : "";

  return (
    <Modal visible animationType="slide" statusBarTranslucent
           onRequestClose={() => request.resolve({ kind: "back" })}>
      <View style={[styles.screen, { paddingTop: insets.top, paddingBottom: insets.bottom + spacing.md }]}>
        <Text style={styles.title}>Take your selfie</Text>

        <View style={styles.frame}>
          {photo ? (
            <Image source={{ uri: photo }} style={styles.fill} />
          ) : allowed && !broken ? (
            <CameraView ref={camera} style={styles.fill} facing="front"
                        onCameraReady={() => setReady(true)} onMountError={() => setBroken(true)} />
          ) : (
            <View style={styles.problem}>
              <Text style={styles.hint}>{problem}</Text>
              {problem && !broken ? (
                <Pressable style={styles.plain} accessibilityRole="button"
                           onPress={() => void withPrivilegedUI(() => Linking.openSettings())}>
                  <Text style={styles.plainText}>Open settings</Text>
                </Pressable>
              ) : null}
            </View>
          )}
        </View>

        <Text style={styles.hint}>
          {request.required ? "A selfie is required." : "Skip selfie records the punch without one."}
        </Text>

        <View style={styles.actions}>
          <Pressable style={styles.plain} accessibilityRole="button"
                     onPress={() => request.resolve({ kind: "none" })}>
            <Text style={styles.plainText}>{request.required ? "Cancel" : "Skip selfie"}</Text>
          </Pressable>
          {photo ? (
            <>
              <Pressable style={styles.plain} accessibilityRole="button"
                         onPress={() => { setReady(false); setPhoto(""); }}>
                <Text style={styles.plainText}>Retake</Text>
              </Pressable>
              <Pressable style={styles.primary} accessibilityRole="button" onPress={() => request.resolve({
                kind: "photo",
                image: { uri: photo, name: `selfie-${Date.now()}.jpg`, mimeType: "image/jpeg" },
              })}>
                <Text style={styles.primaryText}>Use photo</Text>
              </Pressable>
            </>
          ) : (
            <Pressable style={[styles.primary, !ready && styles.off]} disabled={!ready}
                       accessibilityRole="button" onPress={shoot}>
              <AppIcon name="camera" size={18} color="#fff" />
              <Text style={styles.primaryText}>Capture</Text>
            </Pressable>
          )}
        </View>
      </View>
    </Modal>
  );
}

// Dark in both themes, as a camera screen is.
const useStyles = makeStyles(() => ({
  screen: { flex: 1, backgroundColor: "#0b0f14", paddingHorizontal: spacing.lg, gap: spacing.md },
  title: { ...type.h3, color: "#fff", textAlign: "center", marginTop: spacing.md },
  frame: { flex: 1, borderRadius: radius.lg, overflow: "hidden", backgroundColor: "#000" },
  fill: { flex: 1 },
  problem: { flex: 1, alignItems: "center", justifyContent: "center", padding: spacing.lg, gap: spacing.md },
  hint: { ...type.body, color: "#cbd5e1", textAlign: "center" },
  actions: { flexDirection: "row", justifyContent: "center", gap: spacing.md },
  plain: {
    borderWidth: 1, borderColor: "#64748b", borderRadius: radius.md,
    paddingVertical: spacing.md, paddingHorizontal: spacing.lg, alignItems: "center",
  },
  plainText: { ...type.title, color: "#fff" },
  primary: {
    flex: 1, flexDirection: "row", gap: spacing.xs, alignItems: "center", justifyContent: "center",
    backgroundColor: "#1abc9c", borderRadius: radius.md, paddingVertical: spacing.md,
  },
  primaryText: { ...type.title, color: "#fff" },
  off: { opacity: 0.45 },
}));
