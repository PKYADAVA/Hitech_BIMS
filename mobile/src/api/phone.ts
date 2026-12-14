/**
 * Which phone this is, sent with every request so the server can list signed-in phones and keep a
 * locked account to one of them (web: User > Security & Access).
 *
 * The ID is Android's own for this app on this phone: it survives a reinstall and changes on a factory
 * reset. The IMEI is not available to apps. The modules are loaded on demand, so a build without one
 * sends nothing rather than failing to start.
 */
let known: Record<string, string> | null = null;

/** Header values have to be plain ASCII. */
const plain = (value: string) => value.replace(/[^\x20-\x7E]/g, "").trim();

export async function phoneHeaders(): Promise<Record<string, string>> {
  if (known) return known;
  try {
    const Application = await import("expo-application");
    const Device = await import("expo-device");
    const Constants = (await import("expo-constants")).default;
    const { Platform } = await import("react-native");
    const id = Platform.OS === "android"
      ? Application.getAndroidId()
      : await Application.getIosIdForVendorAsync();
    if (!id) return {};
    // Some makers put their own name in the model too ("motorola edge 60"): say it once.
    const maker = Device.manufacturer ?? "";
    const model = Device.modelName ?? "";
    const name = model.toLowerCase().startsWith(maker.toLowerCase())
      ? model : [maker, model].filter(Boolean).join(" ");
    const system = Platform.OS === "android" ? "Android" : "iOS";
    known = {
      "X-Phone-Id": plain(id),
      "X-Phone-Name": plain(name),
      "X-App-Version": plain(Constants.expoConfig?.version ?? ""),
      "X-Phone-Model": plain(model),
      "X-OS-Version": plain(Device.osVersion ? `${system} ${Device.osVersion}` : ""),
      "X-Phone-OS": Platform.OS,
    };
    return known;
  } catch {
    return {};
  }
}
