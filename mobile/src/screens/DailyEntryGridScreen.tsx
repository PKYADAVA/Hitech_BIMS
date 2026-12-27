import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Alert, Image, Linking, Pressable, ScrollView, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { listResource } from "@/api/resources";
import { writeThrough, WriteBody } from "@/net/writeThrough";
import { Row } from "@/api/types";
import { ApiError } from "@/api/types";
import {
  CapturedPoint, capturePhoto, CapturePermissionError, captureLocation, isLocalCapture,
} from "@/capture";
import { HeaderEnd } from "@/components/headerBack";
import { AppIcon, IconName } from "@/components/AppIcon";
import { DiseaseField } from "@/components/DiseaseField";
import { FormControl } from "@/components/form";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { Button } from "@/components/ui";
import { dailyEntryLookup, dailyEntryStock, FormField } from "@/config/forms";
import {
  addDays, Advice, adviseDailyEntry, ageOnDate, CapProgress, DailyEntryLookup, farmFeedBalance,
  feedPerBirdG, feedPlanLines, FeedPlanRow, feedStandard, feedTone, FeedRow, lastWeightNote,
  typedFeed, feedAnalysis,
  createLeaveGuard, entryFormIsDirty, EntryRowShape,
  keepFailedRows, partialSaveMessage, saveRefusalText,
  flockSummary, Hint, lookupForPickedBatch,
  priorListFeed, PriorFeed,
  todayISO, Tone,
} from "@/domain/dailyEntry";
import { positionFields, splitNotice } from "@/domain/entryPosition";
import { FarmNoticeModal } from "@/components/FarmNoticeModal";
import { ModuleStackParams } from "@/navigation/types";
import { useQuery } from "@tanstack/react-query";

import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, radius, shadow, spacing, type, useTheme } from "@/theme";
import { formatDate } from "@/utils/format";
import { confirm, notify } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "DailyEntryGrid">;

const PATH = "/broiler/daily-entries/";

/**
 * Daily Entry — a supervisor's round of farms, recorded one farm at a time.
 *
 * The web equivalent (`daily_entry_form.html`) is a wide spreadsheet grid,
 * which is unusable on a phone. This keeps the capability that matters — a
 * supervisor recording a whole round in one pass — as a stack of per-farm
 * cards, each laid out as a full day record: who the flock is, where its
 * mortality stands, the day's numbers with photo evidence, a GPS stamp, and
 * the advisories the web form runs as you type.
 *
 * Pickers cascade Branch → Supervisor → Farm → Batch, so a farm can only be
 * reached through the branch and supervisor that actually run it.
 *
 * Dates are not typed. Each row is dated the day after that farm's last
 * recorded entry, exactly as the web grid derives it, and a second row on the
 * same farm takes the next day again. A day past today is refused rather than
 * clamped — clamping would repeat the day above and read as a duplicate.
 *
 * Rows post one at a time: the API is per-record (`register_model`), and there
 * is no bulk endpoint to mirror the web view's array POST. A partial failure
 * therefore leaves the successful rows saved, so the summary reports exactly
 * which farms did not go through rather than implying all-or-nothing.
 *
 * Given a `row`, the same screen edits that one saved entry instead. It is
 * deliberately the same layout: a correction is judged against the same breed
 * standards, the same flock context and the same mandatory GPS stamp as the
 * original, so a row cannot be quietly fixed up on a form that asks less of it.
 * Farm, batch and date are shown but locked — they identify the record, and
 * changing them would move the entry rather than correct it.
 */

/** The three photo columns, in the order the model names them. */
const PHOTO_FIELDS = ["mort_image", "cull_image", "feed_image"] as const;

const PHOTOS_PATH = "/broiler/daily-entry-photos/";

/**
 * The three categories a day's photos evidence.
 *
 * `kind` is what the child table stores; `legacy` is the single field on the
 * entry itself, which the server fills from the first photo of that kind. The
 * phone therefore uploads everything to the child table and never writes the
 * single fields — one place decides which picture is "the" one.
 */
const PHOTO_KINDS = [
  { kind: "mortality", legacy: "mort_image", label: "Photos (Mortality)" },
  { kind: "culls", legacy: "cull_image", label: "Photos (Culls)" },
  { kind: "feed", legacy: "feed_image", label: "Photos (Feed)" },
  // The second slot photographs separately: a day fed two different feeds
  // cannot be evidenced by one picture. It mirrors into no legacy field —
  // the parent carries a single feed_image, and that one belongs to Feed 1.
  { kind: "feed_2", legacy: "", label: "Photos (Feed 2)" },
] as const;

type PhotoKind = (typeof PHOTO_KINDS)[number]["kind"];

/** Server-side cap, mirrored here so the Add tile disappears at the limit
 *  rather than letting a save fail on the sixth picture. */
const MAX_PHOTOS_PER_KIND = 5;

const noPhotos = (): Record<PhotoKind, string[]> =>
  ({ mortality: [], culls: [], feed: [], feed_2: [] });

const F_BRANCH: FormField = {
  name: "branch", label: "Branch", type: "select", required: true,
};
const F_SUPERVISOR: FormField = {
  name: "supervisor", label: "Supervisor", type: "select", required: true,
};
const F_FARM: FormField = { name: "farm", label: "Farm", type: "select", required: true };
// Each box wears the colour its figure wears in the Mortality Summary above,
// so a number and the total it feeds are never two different colours.
const F_MORTALITY: FormField = {
  name: "mortality", label: "Mortality (Nos)", type: "number", tone: "danger",
};
const F_CULLS: FormField = {
  name: "culls", label: "Culls (Nos)", type: "number", tone: "info",
};
// Feed only. Both columns listed the whole Item master, which offered Day Old
// Chicks as something to feed a flock; the endpoint applies the web form's own
// rule so the two lists cannot drift.
const F_FEED_1: FormField = {
  name: "feed_1", label: "Item", type: "select",
  optionsPath: "/broiler/feed-items", optionLabelKeys: ["description", "item_code"],
};
const F_FEED_1_QTY: FormField = { name: "feed_1_qty", label: "Qty (kg)", type: "decimal" };
const F_FEED_2: FormField = {
  name: "feed_2", label: "Item", type: "select",
  optionsPath: "/broiler/feed-items", optionLabelKeys: ["description", "item_code"],
};
const F_FEED_2_QTY: FormField = { name: "feed_2_qty", label: "Qty (kg)", type: "decimal" };
// A third of a phone's width is too narrow for the label to double as the
// placeholder, which is what it does by default — it rendered clipped mid-word.
const F_AVG_WT: FormField = {
  name: "avg_weight_gms", label: "Avg. Weight (g)", type: "decimal",
  placeholder: "grams",
};
const F_REMARKS: FormField = { name: "remarks", label: "Remarks", type: "textarea" };
const F_DISEASE_REMARKS: FormField = {
  name: "disease_remarks", label: "Disease Remarks", type: "text",
  placeholder: "Symptoms / treatment",
};
/** Sent even when empty, so an edit can clear them. */
const CLEARABLE = ["diseases", "disease_remarks"];

/** One farm's row: its own values, its own server context, its own advice. */
interface GridRow {
  key: string;
  values: Record<string, string>;
  lookup: DailyEntryLookup | null;
  /** Derived, never typed: the day this row records. */
  date: string;
  /** When the GPS fix on this row was taken — shown beside the coordinates. */
  locatedAt: Date | null;
  /** A capture is in flight; the button says so rather than looking dead. */
  locating: boolean;
  /** The last capture came back empty — permission off, or no fix. */
  locateFailed: boolean;
  /**
   * Photo evidence per category — stored URLs for pictures already saved,
   * local file URIs for ones taken now. `isLocalCapture` tells them apart at
   * upload time, so an existing photo is shown but never re-sent.
   */
  photos: Record<PhotoKind, string[]>;
}

let nextKey = 1;
const blankRow = (): GridRow => ({
  key: `r${nextKey++}`,
  // Mortality and culls start at zero, not blank: a day with no losses is the
  // normal case, and leaving them empty makes "nothing happened" and "not yet
  // filled in" look identical on a card the supervisor is scanning.
  values: { mortality: "0", culls: "0" },
  lookup: null,
  date: "",
  locatedAt: null,
  locating: false,
  locateFailed: false,
  photos: noPhotos(),
});

const num = (s?: string): number => Number(s) || 0;

/**
 * What a fix writes into a row: where, and the evidence the ERP keeps with it —
 * how accurate the device said it was, when it took it, and whether a mock
 * location supplied it. Carried with the entry, so one queued offline arrives
 * with the position and time it was really made at.
 */
const fixValues = (p: CapturedPoint): Record<string, string> => positionFields(p);

const hasFix = (r: GridRow): boolean => !!r.values.entry_latitude && !!r.values.entry_longitude;

/** The server's rule only wants the farm's own position on file, so this entry
 *  needs no position from the phone. Absent (an older server) means it does. */
const needsFix = (r: GridRow): boolean => r.lookup?.gps_distance !== false;

/** The form values a saved record starts from. Everything is held as strings,
 *  so a stored number and a typed one behave identically from here on. */
const str = (v: unknown): string => (v == null ? "" : String(v));

const rowFromRecord = (rec: Row): GridRow => ({
  ...blankRow(),
  values: {
    farm: str(rec.farm),
    batch: str(rec.batch),
    mortality: str(rec.mortality ?? 0),
    culls: str(rec.culls ?? 0),
    feed_1: str(rec.feed_1),
    feed_1_qty: str(rec.feed_1_qty),
    feed_2: str(rec.feed_2),
    feed_2_qty: str(rec.feed_2_qty),
    avg_weight_gms: str(rec.avg_weight_gms),
    remarks: str(rec.remarks),
    diseases: str(rec.diseases),
    disease_remarks: str(rec.disease_remarks),
    entry_latitude: str(rec.entry_latitude),
    entry_longitude: str(rec.entry_longitude),
  },
  date: str(rec.date),
  // The single legacy field is the first photo of its category. Seeded here so
  // an entry saved before the photo table existed still shows its picture; any
  // extras are fetched from the child table and appended.
  photos: {
    mortality: str(rec.mort_image) ? [str(rec.mort_image)] : [],
    culls: str(rec.cull_image) ? [str(rec.cull_image)] : [],
    feed: str(rec.feed_image) ? [str(rec.feed_image)] : [],
    // No legacy field to seed from: the second slot has only ever lived in
    // the photo table, so everything it has comes from there.
    feed_2: [],
  },
});

export function DailyEntryGridScreen({ navigation, route }: Props) {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  /** Without the Upload tick the server refuses every photo, so the camera is
   *  not offered rather than failing after the entry has been saved. */
  const canUpload = usePermissionsStore((s) => s.canUpload)("broiler-daily-entries");
  /** The saved entry being corrected, or null when walking a new round. */
  const editing = route.params?.row ?? null;
  const [branch, setBranch] = useState<string>("");
  const [supervisor, setSupervisor] = useState<string>(editing ? str(editing.supervisor) : "");
  const [rows, setRows] = useState<GridRow[]>([
    editing ? rowFromRecord(editing) : blankRow(),
  ]);
  // Read inside async callbacks, which would otherwise close over a stale list.
  const rowsRef = useRef<GridRow[]>(rows);
  rowsRef.current = rows;
  // What the form opened with, so "has anything been typed?" means anything
  // beyond it (a blank row for a new round, the saved record for a correction).
  const openedWith = useRef<EntryRowShape[]>(rows);
  // Leaving with something typed asks first — see createLeaveGuard. Held in a
  // ref and hooked to the navigator's own "about to leave" event, so Android
  // Back, the header arrow and Cancel all pass through the one question, and a
  // save that navigates straight after setting it cannot race a re-render.
  const leaveGuard = useRef(createLeaveGuard({
    isDirty: () => entryFormIsDirty(rowsRef.current, openedWith.current),
    ask: () => confirm({
      title: "Discard this entry?",
      message: "What you have typed on this form has not been saved.",
      confirmLabel: "Discard entry",
      cancelLabel: "Continue editing",
      destructive: true,
    }),
    replay: (action) => navigation.dispatch(action as never),
  })).current;
  useEffect(
    () => navigation.addListener("beforeRemove", (e) => leaveGuard.handle(e)),
    [navigation, leaveGuard]);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  useLayoutEffect(() => {
    navigation.setOptions({
      title: editing ? "Edit Day Record" : "Add Day Record",
      // Back to the register of saved entries — the screen this was opened from.
      headerRight: () => (
        <HeaderEnd navigation={navigation}>
          <Pressable hitSlop={12} onPress={() => navigation.goBack()}>
            <View style={styles.headerBtn}>
              <AppIcon name="format-list-bulleted" size={16} color={colors.onDark} />
              <Text style={styles.headerBtnText}>Register</Text>
            </View>
          </Pressable>
        </HeaderEnd>
      ),
    });
  }, [navigation, styles, colors, editing]);

  const patchRow = useCallback((key: string, patch: Partial<GridRow>) => {
    setRows((cur) => cur.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  }, []);

  /**
   * Take a GPS fix for one row.
   *
   * Location is per row, not per screen: the rows are different farms in
   * different places, and the model stamps each entry with where it was
   * recorded. Called when a farm is picked so the fix is already in hand by
   * the time the card is filled in, and again from Retake / on submit.
   */
  const takeLocation = useCallback(
    async (key: string): Promise<CapturedPoint | null> => {
      patchRow(key, { locating: true, locateFailed: false });
      const point = await captureLocation({ high: true });
      setRows((cur) =>
        cur.map((r) =>
          r.key === key
            ? {
                ...r,
                locating: false,
                locateFailed: !point,
                locatedAt: point ? new Date() : r.locatedAt,
                values: point
                  ? { ...r.values, ...fixValues(point) }
                  : r.values,
              }
            : r
        )
      );
      // Returned as well as stored: `onSave` needs the coordinates *now*, and
      // the state it just wrote will not have re-rendered by the next line.
      return point;
    },
    [patchRow]
  );

  /**
   * Date and advise one row from its own farm.
   *
   * Two passes, as the web does: the first asks what day this farm is due,
   * the second re-reads age, phase and live birds *as of* that day, because
   * every one of those is date-specific.
   */
  const loadLookup = useCallback(
    async (key: string, farm: string, batch?: string) => {
      if (!farm) {
        setRows((cur) => cur.map((r) => (r.key === key ? { ...r, lookup: null, date: "" } : r)));
        return;
      }
      try {
        const base = await dailyEntryLookup(farm, undefined, batch, true);
        // Earlier rows on the same farm each push this one a day further on.
        const earlier = rowsRef.current.filter(
          (r) => r.key !== key && r.values.farm === farm
        ).length;
        const target = earlier ? addDays(base.next_date, earlier) : base.next_date;
        // Two or more open flocks and none chosen: nothing of a flock is shown
        // until the user picks one, so the second, date-specific read would only
        // be thrown away. Show the batch list as soon as the first answer is in;
        // picking a batch runs the full read for that flock.
        if (!batch && (base.batches?.length ?? 0) > 1) {
          setRows((cur) =>
            cur.map((r) =>
              r.key === key && r.values.farm === farm
                ? { ...r, lookup: base, date: target <= todayISO() ? target : "" }
                : r
            )
          );
          return;
        }
        if (target > todayISO()) {
          Alert.alert(
            "Nothing left to record",
            "This flock is already recorded up to today. Choose another farm for this row."
          );
          setRows((cur) =>
            cur.map((r) =>
              r.key === key
                ? { ...r, lookup: null, date: "", values: { ...r.values, farm: "" } }
                : r
            )
          );
          return;
        }
        const lookup = await dailyEntryLookup(farm, target, batch);
        const open = lookup.batches ?? [];
        setRows((cur) =>
          cur.map((r) =>
            r.key === key && r.values.farm === farm
              ? {
                  ...r,
                  lookup,
                  date: target,
                  values: {
                    ...r.values,
                    // Settle it only when there is nothing to decide; two open
                    // flocks are the user's call, exactly as on the web.
                    batch: batch ?? (open.length === 1 ? String(open[0].id) : r.values.batch ?? ""),
                  },
                }
              : r
          )
        );
      } catch {
        // Advisory only — a failed lookup must not stop the round being recorded.
        setRows((cur) => cur.map((r) => (r.key === key ? { ...r, lookup: null, date: "" } : r)));
      }
    },
    []
  );

  /**
   * Advise an edit on the day it was actually recorded.
   *
   * `loadLookup` derives the date, which is right for a new round and wrong
   * here: a saved row keeps its own date, and asking the server for "the next
   * day due" would advise the correction against a different day's age, phase,
   * standards and bird count than the entry it is fixing.
   */
  const loadLookupAsOf = useCallback(async (key: string, farm: string, on: string, batch: string) => {
    try {
      const lookup = await dailyEntryLookup(farm, on, batch || undefined);
      setRows((cur) => cur.map((r) => (r.key === key ? { ...r, lookup } : r)));
    } catch {
      // Advisory only — a failed lookup must not stop the correction being saved.
    }
  }, []);

  // Bootstrap an edit: pull the flock context for the row's own date, take a
  // fix if the saved entry has none (an entry from before GPS was required),
  // and fetch any photos beyond the one mirrored into the legacy field.
  const bootstrapped = useRef(false);
  useEffect(() => {
    if (!editing || bootstrapped.current) return;
    bootstrapped.current = true;
    const r = rowsRef.current[0];
    if (!r) return;
    if (r.values.farm) loadLookupAsOf(r.key, r.values.farm, r.date, r.values.batch ?? "");
    if (!hasFix(r)) takeLocation(r.key);

    (async () => {
      try {
        const page = await listResource<Row>(PHOTOS_PATH, {
          entry: editing.id as number,
          page_size: 100,
        });
        const extra = noPhotos();
        for (const p of page.items) {
          const kind = str(p.kind) as PhotoKind;
          const url = str(p.image);
          if (!url || !(kind in extra)) continue;
          extra[kind].push(url);
        }
        setRows((cur) =>
          cur.map((x) =>
            x.key === r.key
              ? {
                  ...x,
                  photos: Object.fromEntries(
                    PHOTO_KINDS.map(({ kind }) => [
                      kind,
                      // The legacy field duplicates the first child row, so the
                      // same file must not appear twice in the strip.
                      [...new Set([...x.photos[kind], ...extra[kind]])],
                    ])
                  ) as Record<PhotoKind, string[]>,
                }
              : x
          )
        );
      } catch {
        // Advisory: the legacy photo is already on screen, and a failed fetch
        // of the extras must not stop the correction being saved.
      }
    })();
  }, [editing, loadLookupAsOf, takeLocation]);

  /** Clearing everything under a picker that changed: the rows below belong to
   *  the branch/supervisor that was chosen before, not the new one. */
  const resetRows = () =>
    setRows((cur) =>
      cur.map((r) => ({
        ...r,
        values: { ...r.values, farm: "", batch: "" },
        lookup: null,
        date: "",
      }))
    );

  const onBranchChange = (val: string) => {
    setBranch(val);
    setSupervisor("");
    resetRows();
  };

  const onSupervisorChange = (val: string) => {
    setSupervisor(val);
    resetRows();
  };

  const setRowValue = (key: string, name: string) => (val: string) => {
    setRows((cur) =>
      cur.map((r) =>
        r.key !== key
          ? r
          : name === "farm"
            // A new farm owns none of the old farm's flock: drop its lookup,
            // date and batch now, or the previous farm's birds, shed and feed
            // stay on screen under the new name until the answer arrives.
            ? { ...r, lookup: null, date: "", values: { ...r.values, farm: val, batch: "" } }
            : { ...r, values: { ...r.values, [name]: val } }
      )
    );
    if (name === "farm") {
      loadLookup(key, val);
      // Start the fix now rather than at save time: a rural fix can take a
      // while, and the card takes a while to fill in — run them together.
      if (val) takeLocation(key);
    }
    // A different flock has a different age, phase and standard, so the whole
    // advisory context is re-read for the batch the user actually chose.
    if (name === "batch") {
      const row = rowsRef.current.find((r) => r.key === key);
      if (row?.values.farm && val) loadLookup(key, row.values.farm, val);
    }
  };

  /** Take one more photo for a category. Straight to the camera; the strip
   *  refuses past the cap, which the server enforces independently. */
  const addPhoto = async (key: string, kind: PhotoKind) => {
    try {
      const shot = await capturePhoto();
      if (!shot) return;
      setRows((cur) =>
        cur.map((r) =>
          r.key === key && r.photos[kind].length < MAX_PHOTOS_PER_KIND
            ? { ...r, photos: { ...r.photos, [kind]: [...r.photos[kind], shot.uri] } }
            : r
        )
      );
    } catch (e) {
      if (e instanceof CapturePermissionError) {
        Alert.alert(
          "Camera access needed",
          "Enable camera access for Hitech BIMS in Settings to attach a photo.",
          [
            { text: "Not now", style: "cancel" },
            { text: "Open Settings", onPress: () => Linking.openSettings() },
          ]
        );
      } else {
        Alert.alert("Couldn't open the camera", (e as Error)?.message ?? "Please try again.");
      }
    }
  };

  /** Drop a photo taken in this session. Saved ones are not removable here. */
  const removePhoto = (key: string, kind: PhotoKind, uri: string) =>
    setRows((cur) =>
      cur.map((r) =>
        r.key === key
          ? { ...r, photos: { ...r.photos, [kind]: r.photos[kind].filter((u) => u !== uri) } }
          : r
      )
    );

  /**
   * Send this row's new photos, once the entry they hang off exists.
   *
   * Reported rather than thrown: the day's numbers are already saved by this
   * point, and failing the whole save over a photo that did not upload would
   * push the supervisor into re-entering a record that is already filed.
   */
  const uploadPhotos = async (entryId: number | string, r: GridRow): Promise<string[]> => {
    const failed: string[] = [];
    for (const { kind, label } of PHOTO_KINDS) {
      for (const uri of r.photos[kind]) {
        if (!isLocalCapture(uri)) continue;          // already on the server
        try {
          // entryId may be a placeholder when the entry itself is queued; the
          // outbox substitutes the real id once the entry has landed.
          await writeThrough({
            type: "photo",
            label: "Day Record photo",
            method: "POST",
            path: PHOTOS_PATH,
            scope: { farm_id: r.values.farm, batch_id: r.values.batch },
            date: r.date,
            body: {
              fields: { entry: entryId, kind },
              files: [{ field: "image", uri }],
            },
          });
        } catch {
          failed.push(label);
        }
      }
    }
    return [...new Set(failed)];
  };

  /** A new row starts on the row above's farm — a round is normally several
   *  days of the same flock, and re-picking it every time is the exception. */
  const addRow = () =>
    setRows((cur) => {
      const prev = [...cur].reverse().find((r) => r.values.farm);
      const fresh = blankRow();
      if (prev) {
        fresh.values.farm = prev.values.farm;
        setTimeout(() => {
          loadLookup(fresh.key, prev.values.farm);
          takeLocation(fresh.key);
        }, 0);
      }
      return [...cur, fresh];
    });

  const removeRow = (key: string) =>
    setRows((cur) => (cur.length === 1 ? [blankRow()] : cur.filter((r) => r.key !== key)));

  const branchesQuery = useQuery({
    queryKey: ["picker", "/broiler/branches/"],
    staleTime: 5 * 60 * 1000,
    queryFn: () => listResource<Row>("/broiler/branches/", { page_size: 200 }),
  });
  const supervisorsQuery = useQuery({
    queryKey: ["picker", "/broiler/supervisors/", "with-branch"],
    staleTime: 5 * 60 * 1000,
    queryFn: () => listResource<Row>("/broiler/supervisors/", { page_size: 500 }),
  });
  const farmsQuery = useQuery({
    queryKey: ["picker", "/broiler/farms/", "with-supervisor"],
    staleTime: 5 * 60 * 1000,
    queryFn: () => listResource<Row>("/broiler/farms/", { page_size: 200 }),
  });

  /**
   * An edit's Branch is not chosen, it is implied: the record names a farm and
   * a farm belongs to exactly one branch. Filled in once the farm list arrives,
   * so the locked Branch box reads correctly instead of sitting empty.
   */
  useEffect(() => {
    if (!editing || branch) return;
    const farmId = rowsRef.current[0]?.values.farm;
    const farm = farmsQuery.data?.items.find((f) => String(f.id) === farmId);
    if (farm?.branch != null) setBranch(String(farm.branch));
  }, [editing, branch, farmsQuery.data]);

  /**
   * A farm the company's rule would refuse because it has no position on file is
   * announced the moment it is picked, as a pop-up that has to be dismissed, once
   * per farm pick. The note under Geo Positioning stays, with a "What to do" link
   * that opens the same pop-up again.
   */
  const alertedNotice = useRef<Record<string, string>>({});
  const [noticeShown, setNoticeShown] = useState<{ key: string; text: string } | null>(null);
  useEffect(() => {
    for (const r of rows) {
      const notice = r.lookup?.gps_notice ?? "";
      if (!notice) {
        delete alertedNotice.current[r.key];
      } else if (alertedNotice.current[r.key] !== notice) {
        alertedNotice.current[r.key] = notice;
        setNoticeShown({ key: r.key, text: notice });
      }
    }
  }, [rows]);

  const branchField = useMemo(
    (): FormField => ({
      ...F_BRANCH,
      options: (branchesQuery.data?.items ?? []).map((b) => ({
        value: String(b.id),
        label: String(b.branch_name ?? b.code ?? `#${b.id}`),
      })),
    }),
    [branchesQuery.data]
  );

  /** Only this branch's supervisors. Before a branch is chosen the list stays
   *  empty, so the cascade cannot be entered halfway. */
  const supervisorField = useMemo((): FormField => {
    const all = supervisorsQuery.data?.items ?? [];
    const mine = branch ? all.filter((s) => String(s.branch ?? "") === String(branch)) : [];
    return {
      ...F_SUPERVISOR,
      options: mine.map((s) => ({ value: String(s.id), label: String(s.name ?? `#${s.id}`) })),
    };
  }, [supervisorsQuery.data, branch]);

  /** Only this supervisor's farms, matching the web's cascade. */
  const farmField = useMemo((): FormField => {
    const all = farmsQuery.data?.items ?? [];
    const mine = supervisor
      ? all.filter((f) => String(f.supervisor ?? "") === String(supervisor))
      : [];
    return {
      ...F_FARM,
      options: mine.map((f) => ({
        value: String(f.id),
        label: String(f.farm_name ?? f.farm_code ?? `#${f.id}`),
      })),
    };
  }, [farmsQuery.data, supervisor]);

  /** The farm's open flocks, headed by the day each one would be recording. */
  const batchField = (r: GridRow): FormField => {
    const open = r.lookup?.batches ?? [];
    return {
      name: "batch",
      label: "Batch / Day",
      type: "select",
      required: true,
      options: open.map((b) => {
        const age = r.date ? ageOnDate(b.placed_on, r.date) : null;
        return { value: String(b.id), label: age == null ? b.name : `${b.name} (Day ${age})` };
      }),
    };
  };

  /**
   * Opening feed stock per farm+item+date, as the web's running-stock preview
   * seeds itself. Cached by the three things that identify it, so switching
   * between rows on the same farm does not re-ask.
   */
  const [opening, setOpening] = useState<Record<string, number>>({});
  const stockKey = (farm: string, item: string, on: string) => `${farm}:${item}:${on}`;
  // Reads that failed, and a counter that asks again. A failed read used to
  // leave the box on "Auto" for good, which looks like "no stock set up".
  const [stockFailed, setStockFailed] = useState<Record<string, boolean>>({});
  const [stockRetry, setStockRetry] = useState(0);
  // Rows whose Optional Feed slot the user opened. A slot that already holds
  // something is always shown, whatever this says.
  const [optOpen, setOptOpen] = useState<Record<string, boolean>>({});

  const needStock = useMemo(() => {
    const wanted: string[] = [];
    for (const r of rows) {
      if (!r.values.farm || !r.date) continue;
      for (const slot of ["feed_1", "feed_2"] as const) {
        const item = r.values[slot];
        if (item) wanted.push(stockKey(r.values.farm, item, r.date));
      }
    }
    return wanted;
  }, [rows]);

  useEffect(() => {
    const missing = needStock.filter((k) => !(k in opening));
    if (!missing.length) return;
    let live = true;
    (async () => {
      const found: Record<string, number> = {};
      const failed: Record<string, boolean> = {};
      for (const key of new Set(missing)) {
        const [farm, item, on] = key.split(":");
        try {
          found[key] = Number(await dailyEntryStock(farm, item, on)) || 0;
        } catch {
          // Advisory, like the rest of this screen: a stock read that fails
          // must not stop the round being recorded. The box says so instead.
          failed[key] = true;
        }
      }
      if (!live) return;
      if (Object.keys(found).length) setOpening((cur) => ({ ...cur, ...found }));
      setStockFailed((cur) => {
        const next = { ...cur };
        for (const k of Object.keys(found)) delete next[k];
        Object.assign(next, failed);
        return next;
      });
    })();
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [needStock.join("|"), stockRetry]);

  /**
   * Balance left on the farm for a row's feed slot: what was there before the
   * row's date, less every earlier row on the same farm and item, less this
   * row's own kgs. The web subtracts down the grid the same way, so two rows
   * feeding the same store do not each claim the whole opening balance.
   */
  /** Rows entered above this one for the same farm — they drew on the same
   *  store first, so the balance this row starts from is what they left. */
  const rowsAbove = (row: GridRow): FeedRow[] => {
    const above: FeedRow[] = [];
    for (const r of rows) {
      if (r.key === row.key) break;                    // rows above only
      if (r.values.farm === row.values.farm) above.push(r.values as unknown as FeedRow);
    }
    return above;
  };

  /** "failed" once a read gave up, "loading" while one is pending. */
  const stockStateFor = (row: GridRow, slot: "feed_1" | "feed_2"): "failed" | "loading" | "idle" => {
    const item = row.values[slot];
    if (!item || !row.values.farm || !row.date) return "idle";
    const key = stockKey(row.values.farm, item, row.date);
    if (key in opening) return "idle";
    return stockFailed[key] ? "failed" : "loading";
  };

  const balanceFor = (row: GridRow, slot: "feed_1" | "feed_2"): number | null => {
    const item = row.values[slot];
    if (!item || !row.values.farm || !row.date) return null;
    const key = stockKey(row.values.farm, item, row.date);
    if (!(key in opening)) return null;
    return farmFeedBalance(opening[key], item, rowsAbove(row),
                           row.values as unknown as FeedRow);
  };

  /**
   * The same balances as the advice wants them: what this row starts from,
   * before its own kgs, per slot.
   *
   * Without this the grid asked for advice with no opening stock at all, so
   * the shortfall blocker — the one thing on this screen that refuses a save
   * rather than asking about it — never fired here. The Stock boxes went red
   * and Save went through, and the server threw the row back (or, offline, the
   * queue did, hours later and out of sight).
   */
  const openingFor = (row: GridRow): Record<string, string> | undefined => {
    const out: Record<string, string> = {};
    for (const slot of ["feed_1", "feed_2"] as const) {
      const item = row.values[slot];
      if (!item || !row.values.farm || !row.date) continue;
      const key = stockKey(row.values.farm, item, row.date);
      if (!(key in opening)) continue;
      // An empty own row: this row's own draw is what the advice subtracts,
      // and taking it off here as well would call every full store short.
      out[slot] = String(farmFeedBalance(opening[key], item, rowsAbove(row),
                                         { farm: row.values.farm }));
    }
    return Object.keys(out).length ? out : undefined;
  };

  /** Rows the user has actually filled in — a farm is the minimum to save one. */
  const filled = useMemo(() => rows.filter((r) => r.values.farm), [rows]);

  /**
   * Feed typed on earlier rows of the same farm and batch. The web grid counts
   * it so a row for age 7 is advised on top of the kilos just typed for age 6;
   * without it every row of a round is advised as if it were the flock's first.
   */
  const priorFor = useCallback(
    (row: GridRow): PriorFeed => {
      const above: FeedRow[] = [];
      for (const r of rowsRef.current) {
        if (r.key === row.key) break;
        if (r.values.farm === row.values.farm && r.values.batch === row.values.batch) {
          above.push(r.values as unknown as FeedRow);
        }
      }
      return priorListFeed(row.lookup, above);
    },
    []
  );

  const advice = useMemo(
    () =>
      new Map(
        rows.map((row) => {
          const r = shownRow(row);
          return [r.key, adviseDailyEntry(r.lookup, r.values, openingFor(r), priorFor(r), r.date || undefined)] as const;
        })
      ),
    [rows, priorFor]
  );

  // The web grid's footer strip.
  const summary = useMemo(() => {
    let feed = 0, mortality = 0, culls = 0, latestWeight = 0;
    for (const r of filled) {
      feed += num(r.values.feed_1_qty) + num(r.values.feed_2_qty);
      mortality += num(r.values.mortality);
      culls += num(r.values.culls);
      if (num(r.values.avg_weight_gms)) latestWeight = num(r.values.avg_weight_gms);
    }
    return { rows: filled.length, feed, mortality, culls, latestWeight };
  }, [filled]);

  /**
   * The record's body, described rather than built.
   *
   * Fields and files stay apart because a FormData cannot be written to disk
   * and read back — an entry saved on a farm with no signal has to survive in
   * the outbox until there is one, and a ready-made multipart body could not.
   * The photo fields are kept out of the text part: their value is a local
   * file uri, and sending it as a string would store the path, not the picture.
   */
  const buildBody = (
    r: GridRow,
    /** A fix taken during this save, which the row's own state does not carry yet. */
    fix?: CapturedPoint
  ): WriteBody => {
    const values = fix ? { ...r.values, ...fixValues(fix) } : r.values;
    const isPhoto = (k: string) => PHOTO_FIELDS.includes(k as (typeof PHOTO_FIELDS)[number]);
    const plain: Record<string, unknown> = { date: r.date, supervisor };
    for (const [k, v] of Object.entries(values)) {
      // Disease boxes are sent even when empty: on an edit, an empty box is how
      // a disease written by mistake is taken off again.
      if ((v === "" || v == null) && !CLEARABLE.includes(k)) continue;
      // Photos never travel as text. On an edit the value is the stored URL of
      // a picture that has not been retaken — sending it would overwrite the
      // image field with a URL string; leaving it out keeps the stored file.
      if (isPhoto(k)) continue;
      plain[k] = v;
    }
    const files = PHOTO_FIELDS
      .filter((f) => isLocalCapture(values[f] ?? ""))
      .map((field) => ({ field, uri: values[field] }));
    return { fields: plain, files };
  };

  /**
   * How a queued Day Record describes itself.
   *
   * The Sync Center lists entries a supervisor has to recognise hours later,
   * and the admin monitor groups them — neither can do that from a URL and a
   * payload. The farm, batch and date come off the row; the fix is passed in
   * because `takeLocation` writes to state that has not re-rendered yet, so
   * reading it back here would report no GPS on the very entries that just
   * captured it.
   */
  const describeRow = (r: GridRow, fix?: CapturedPoint) => {
    const lat = fix?.latitude ?? r.values.entry_latitude;
    const lng = fix?.longitude ?? r.values.entry_longitude;
    return {
      type: "daily_weight",
      label: "Day Record",
      date: r.date,
      scope: { farm_id: r.values.farm, batch_id: r.values.batch },
      gps: lat && lng
        ? { latitude: Number(lat), longitude: Number(lng), accuracy: null }
        : null,
    };
  };

  const onSave = async () => {
    setFormError(null);
    if (!filled.length) {
      setFormError("Add at least one farm before saving.");
      return;
    }
    if (!branch || !supervisor) {
      setFormError("Branch and Supervisor are required.");
      return;
    }
    // Only where there is actually a choice on offer. A farm the server
    // reports no open batch for has nothing to pick, and refusing the save
    // over an empty picker would leave no way forward.
    const undecided = filled.filter(
      (r) => (r.lookup?.batches?.length ?? 0) > 0 && !r.values.batch
    );
    if (undecided.length) {
      setFormError("Choose a Batch for every farm.");
      return;
    }
    const undated = filled.filter((r) => !r.date);
    if (undated.length) {
      setFormError("Still working out the date for every farm — try again in a moment.");
      return;
    }

    // GPS is mandatory. Rows that never got a fix are given one more attempt
    // here rather than simply refused — the usual reason is that the capture
    // on farm-pick ran before the user granted permission or before the device
    // had a fix, and by now both are usually settled.
    setSaving(true);
    // Kept here rather than read back off the rows: `takeLocation` writes to
    // state, and state written inside this function has not re-rendered by the
    // time the POST is built — reading it back would post without coordinates.
    const fixes = new Map<string, CapturedPoint>();
    const stillMissing: GridRow[] = [];
    for (const r of filled) {
      if (hasFix(r) || !needsFix(r)) continue;
      const point = await takeLocation(r.key);
      if (point) fixes.set(r.key, point);
      else stillMissing.push(r);
    }
    if (stillMissing.length) {
      setSaving(false);
      setFormError(
        `Geo positioning is mandatory. No position for ${stillMissing
          .map(farmLabel)
          .join(", ")} — turn location on, stand outside if you can, then use Retake.`
      );
      return;
    }

    const advised = filled.map((r) =>
      [r, adviseDailyEntry(r.lookup, r.values, openingFor(r), priorFor(r), r.date || undefined)] as const);

    // Refused, not confirmed — see Advice.blockers: feeding more than the
    // farm holds is not a judgement call to let the supervisor save through.
    const blockers = advised.flatMap(([r, a]) =>
      a.blockers.map((b) => `${farmLabel(r)}: ${b}`));
    if (blockers.length) {
      setSaving(false);
      Alert.alert(
        "Can't save yet",
        blockers.map((b) => `• ${b}`).join("\n")
      );
      return;
    }

    const issues = advised.flatMap(([r, a]) =>
      a.issues.map((i) => `${farmLabel(r)}: ${i}`));
    if (issues.length) {
      const proceed = await confirm({
        title: "Check before saving",
        message: `${issues.map((i) => `• ${i}`).join("\n")}\n\nSave anyway?`,
        confirmLabel: "Save anyway",
        cancelLabel: "Go back",
      });
      if (!proceed) {
        setSaving(false);
        return;
      }
    }

    // An edit is one PATCH of one existing record — there is no partial-failure
    // story to tell, so a failure is simply reported and the row stays on screen.
    if (editing) {
      try {
        const r = filled[0];
        await writeThrough({
          ...describeRow(r, fixes.get(r.key)),
          method: "PATCH",
          path: `${PATH}${editing.id}/`, body: buildBody(r, fixes.get(r.key)),
        });
        // Saved (or durably queued): leaving is fine from here, whatever the
        // photos do, so nothing may ask "discard?" about an entry that is kept.
        leaveGuard.allowLeave();
        const failedPhotos = await uploadPhotos(editing.id as number, r);
        queryClient.invalidateQueries({ queryKey: ["list", PATH] });
        setSaving(false);
        if (failedPhotos.length) {
          // The correction itself is saved; only say what did not go with it.
          setFormError(
            `Changes saved, but these photos did not upload: ${failedPhotos.join(", ")}. ` +
              "Open the entry again to retry them."
          );
          return;
        }
        navigation.goBack();
      } catch (e) {
        setSaving(false);
        const reason = e instanceof ApiError
          ? saveRefusalText(e)
          : (e as Error)?.message ?? "Could not save the changes.";
        setFormError(reason);
        void notify("Could not save the changes", reason);
      }
      return;
    }

    // Keyed by row, not by label: two farms can share a batch name, and a row
    // whose lookup failed has no name at all — matching on text would drop the
    // wrong rows from the retry list.
    const failures = new Map<string, string>();
    const photoTrouble: string[] = [];
    let saved = 0;
    let queued = 0;
    for (const r of filled) {
      try {
        const written = await writeThrough({
          ...describeRow(r, fixes.get(r.key)),
          method: "POST", path: PATH,
          body: buildBody(r, fixes.get(r.key)),
          // Offline there is no id yet, so the entry asks for a placeholder
          // and its photos reference that until it lands.
          producesId: true,
        });
        saved += 1;
        if (written.queued) queued += 1;
        // Photos hang off the entry, so they can only go up once it has an id.
        const entryId = written.queued
          ? written.id
          : ((written.data as Row).id as number);
        const missed = await uploadPhotos(entryId, r);
        if (missed.length) photoTrouble.push(`${farmLabel(r)}: ${missed.join(", ")}`);
      } catch (e) {
        const msg = e instanceof ApiError
          ? saveRefusalText(e)
          : (e as Error)?.message ?? "Failed";
        failures.set(r.key, `${farmLabel(r)}: ${msg}`);
      }
    }
    setSaving(false);
    queryClient.invalidateQueries({ queryKey: ["list", PATH] });

    if (!failures.size) {
      // Every row is saved or durably queued; the form has nothing left to lose.
      leaveGuard.allowLeave();
      if (queued) {
        // A queued save is on the phone and nowhere else. Going straight back
        // with the usual silence would read as "filed on the ERP", and the
        // supervisor would have no reason to keep the handset with them.
        await notify(
          "Saved on this phone",
          `${queued === saved ? "No signal" : "Signal dropped"} — ` +
            `${queued} ${queued === 1 ? "entry is" : "entries are"} waiting to send. ` +
            "They will go to the ERP by themselves once you are back in range.");
        navigation.goBack();
        return;
      }
      if (photoTrouble.length) {
        // Every entry is saved — only the pictures fell short, and saying so is
        // better than a silent success that loses the evidence.
        setFormError(
          `Saved ${saved} ${saved === 1 ? "entry" : "entries"}, but these photos did not ` +
            `upload:\n${photoTrouble.join("\n")}`
        );
        return;
      }
      navigation.goBack();
      return;
    }
    // Saved rows stay saved — say so plainly rather than implying a rollback,
    // and keep only the failed rows on screen so a retry can't double-post one.
    const report = partialSaveMessage(saved, filled.length, [...failures.values()]);
    setFormError(report);
    setRows((cur) => keepFailedRows(cur, new Set(failures.keys())));
    // The banner sits at the top of a long form and Submit is at the bottom, so
    // it can be out of sight. A dialog stays until it is read.
    void notify(saved ? "Some rows were not saved" : "Not saved", report);
  };

  const farmNameOf = (r: GridRow): string =>
    String(farmField.options?.find((o) => o.value === r.values.farm)?.label ?? "");

  // Sticky footer: the round's running totals, and the two ways out. It sits
  // inside the keyboard-avoiding view so the keyboard lifts it, not covers it.
  const footerBar = (
    <View style={[styles.footer, { paddingBottom: spacing.md + insets.bottom }]}>
      <Text style={styles.footerSummary} numberOfLines={1}>
        {editing ? null : (
          <>
            <Text style={styles.footerStrong}>{summary.rows}</Text>
            {summary.rows === 1 ? " farm  ·  " : " farms  ·  "}
          </>
        )}
        {"Feed "}
        <Text style={styles.footerStrong}>{summary.feed.toFixed(1)} kg</Text>
        {"  ·  Mort "}
        <Text style={styles.footerStrong}>{summary.mortality}</Text>
        {"  ·  Culls "}
        <Text style={styles.footerStrong}>{summary.culls}</Text>
        {summary.latestWeight ? `  ·  Wt ${summary.latestWeight} g` : ""}
      </Text>
      <View style={styles.footerActions}>
        <View style={styles.footerCancel}>
          <Button title="Cancel" variant="ghost" onPress={() => navigation.goBack()} />
        </View>
        <View style={styles.footerSubmit}>
          <Button
            title={
              saving
                ? "Saving…"
                : editing
                ? "Save Changes"
                : "Submit Day Record"
            }
            onPress={onSave}
            loading={saving}
          />
        </View>
      </View>
    </View>
  );

  return (
    <View style={styles.screen}>
      <KeyboardAwareScrollView
        style={styles.screen}
        footer={footerBar}
        contentContainerStyle={[styles.content, { paddingBottom: spacing.xxl * 3 }]}
      >
        {formError ? <Text style={styles.formError}>{formError}</Text> : null}

        <View style={styles.card}>
          <View style={styles.pairRow}>
            <View style={styles.pairCell}>
              {editing ? (
                <LockedField label="Branch" value={labelOf(branchField, branch)} />
              ) : (
                <FormControl field={branchField} value={branch} onChange={onBranchChange} />
              )}
            </View>
            <View style={styles.pairCell}>
              {editing ? (
                <LockedField label="Supervisor" value={labelOf(supervisorField, supervisor)} />
              ) : (
                <FormControl
                  field={supervisorField}
                  value={supervisor}
                  onChange={onSupervisorChange}
                />
              )}
            </View>
          </View>
          <Text style={styles.headerNote}>
            {editing
              ? "Correcting a saved entry. Farm, batch and date identify the record and cannot be changed here."
              : "Applies to every farm below."}
          </Text>
        </View>

        {rows.map((row, i) => {
          const r = shownRow(row);
          const a = advice.get(r.key);
          const flock = flockSummary(r.lookup, r.values);
          const feed = feedStandard(r.lookup, r.values);
          const birds = r.lookup?.live_birds ?? 0;
          return (
            <View key={r.key} style={styles.card}>
              <View style={styles.rowHead}>
                {/* Name on one line, the date beneath it, so a long farm name
                    ends in an ellipsis rather than pushing the date onto a
                    ragged second line beside the pill. */}
                <View style={styles.rowTitleBox}>
                  <Text style={styles.rowTitle} numberOfLines={1}>
                    {farmNameOf(r) || `Farm ${i + 1}`}
                  </Text>
                  {r.date ? <Text style={styles.rowDate}>{formatDate(r.date)}</Text> : null}
                </View>
                <View style={styles.rowHeadRight}>
                  {/* The web grid's row pill — the one-word verdict on the row. */}
                  {a?.statusLabel && r.values.farm ? (
                    <Text style={[styles.statusPill, styles[`pill_${a.status}`]]}>
                      {a.statusLabel}
                    </Text>
                  ) : null}
                  {/* Nothing to remove when there is one saved record on screen. */}
                  {editing ? null : (
                    <Pressable onPress={() => removeRow(r.key)} hitSlop={8}>
                      <Text style={styles.remove}>Remove</Text>
                    </Pressable>
                  )}
                </View>
              </View>

              <View style={styles.pairRow}>
                <View style={styles.pairCell}>
                  {editing ? (
                    <LockedField label="Farm" value={farmNameOf(r) || `#${r.values.farm}`} />
                  ) : (
                    <FormControl
                      field={farmField}
                      value={r.values.farm ?? ""}
                      onChange={setRowValue(r.key, "farm")}
                    />
                  )}
                </View>
                <View style={styles.pairCell}>
                  {editing ? (
                    <LockedField
                      label="Batch / Day"
                      value={
                        r.lookup?.batch_name
                          ? `${r.lookup.batch_name} (Day ${r.lookup.age_days})`
                          : `#${r.values.batch}`
                      }
                    />
                  ) : (
                    <FormControl
                      field={batchField(r)}
                      value={r.values.batch ?? ""}
                      onChange={setRowValue(r.key, "batch")}
                    />
                  )}
                </View>
              </View>

              {r.lookup?.batch ? (
                <FlockPanel row={r} farmName={farmNameOf(r)} />
              ) : null}

              {flock ? <MortalityPanel flock={flock} /> : null}

              <SectionHead n={1} title="Mortality, Culls & Weight" icon="scale-balance" tone="bad" />
              {/* The day's three figures on one line: they are counted in the
                  same walk of the shed and are read together afterwards. */}
              <View style={styles.tripleRow}>
                <View style={styles.tripleCell}>
                  <FormControl
                    field={F_MORTALITY}
                    value={r.values.mortality ?? ""}
                    onChange={setRowValue(r.key, "mortality")}
                  />
                </View>
                <View style={styles.tripleCell}>
                  <FormControl
                    field={F_CULLS}
                    value={r.values.culls ?? ""}
                    onChange={setRowValue(r.key, "culls")}
                  />
                </View>
                <View style={styles.tripleCell}>
                  <FormControl
                    field={F_AVG_WT}
                    value={r.values.avg_weight_gms ?? ""}
                    onChange={setRowValue(r.key, "avg_weight_gms")}
                  />
                  {/* Both notes belong to the weight, so they sit in its cell.
                      Rendered under the row they read as the mortality box's. */}
                  {a?.fieldHints.avg_weight_gms ? (
                    <HintLine hint={a.fieldHints.avg_weight_gms} />
                  ) : null}
                </View>
              </View>
              {/* Spans the row because the wording does not fit a third of a
                  phone, and is right-aligned so it still reads as the weight
                  column's rather than the mortality box's. */}
              <LastWeightLine lookup={r.lookup} />
              <View style={styles.photoPair}>
              <View style={styles.photoCol}>
                <PhotoStrip
                label="Photos (Mortality)"
                uris={r.photos.mortality}
                canAdd={canUpload}
                onAdd={() => addPhoto(r.key, "mortality")}
                onRemove={(u) => removePhoto(r.key, "mortality", u)}
                />
              </View>
              <View style={styles.photoCol}>
                <PhotoStrip
                label="Photos (Culls)"
                uris={r.photos.culls}
                canAdd={canUpload}
                onAdd={() => addPhoto(r.key, "culls")}
                onRemove={(u) => removePhoto(r.key, "culls", u)}
                />
              </View>
              </View>

              <SectionHead n={2} title="Feed Consumption" icon="sack" tone="ok" />
              <FeedPlanSummary
                plan={r.lookup?.feed_plan ?? []}
                opening={r.lookup?.opening_birds}
                sold={r.lookup?.sold_to_date}
                typed={typedFeed(r.values)}
                lost={num(r.values.mortality) + num(r.values.culls)}
                live={r.lookup?.live_birds}
              />
              {/* Each slot is one row: which feed, what is left of it, how
                  much. Its photograph and per-bird figure sit just beneath.
                  The plan table that decides whether the optional slot is
                  needed follows both, across the full width. */}
              {([1, 2] as const).map((n) => {
                const fk = `feed_${n}` as "feed_1" | "feed_2";
                const qk = `feed_${n}_qty` as "feed_1_qty" | "feed_2_qty";
                const pk = n === 1 ? "feed" : "feed_2";
                if (
                  n === 2 &&
                  !optOpen[r.key] &&
                  !r.values.feed_2 &&
                  !r.values.feed_2_qty &&
                  !r.photos.feed_2.length
                ) {
                  return (
                    <Pressable
                      key={n}
                      onPress={() => setOptOpen((c) => ({ ...c, [r.key]: true }))}
                      style={styles.optLink}
                      hitSlop={6}
                    >
                      <AppIcon name="plus-circle-outline" size={16} color={colors.tint} />
                      <Text style={styles.optLinkText}>Add optional feed</Text>
                    </Pressable>
                  );
                }
                return (
                  <View key={n}>
                    <Text style={styles.slotHead}>{n === 1 ? "Primary Feed" : "Optional Feed"}</Text>
                    <View style={styles.slotRow}>
                      <View style={[styles.slotCol, { flex: 1.4 }]}>
                        <FormControl
                          field={n === 1 ? F_FEED_1 : F_FEED_2}
                          value={r.values[fk] ?? ""}
                          values={r.values}
                          onChange={setRowValue(r.key, fk)}
                        />
                      </View>
                      <View style={[styles.slotCol, { flex: 0.9 }]}>
                        <StockCell
                          label={`Stock-${n}`}
                          value={balanceFor(r, fk)}
                          state={stockStateFor(r, fk)}
                          onRetry={() => setStockRetry((c) => c + 1)}
                        />
                      </View>
                      <View style={[styles.slotCol, { flex: 1.1 }]}>
                        <FormControl
                          field={n === 1 ? F_FEED_1_QTY : F_FEED_2_QTY}
                          value={r.values[qk] ?? ""}
                          onChange={setRowValue(r.key, qk)}
                        />
                      </View>
                    </View>
                    <View style={styles.photoRow}>
                      <Text style={styles.photoRowLabel} numberOfLines={1}>
                        Photos
                        <Text style={styles.stripCount}>{"  "}{r.photos[pk].length}/{MAX_PHOTOS_PER_KIND}</Text>
                      </Text>
                      <View style={styles.photoRowBody}>
                        <PhotoStrip
                          inline
                          label=""
                          uris={r.photos[pk]}
                          canAdd={canUpload}
                          onAdd={() => addPhoto(r.key, pk)}
                          onRemove={(u) => removePhoto(r.key, pk, u)}
                        />
                      </View>
                    </View>
                    {a?.fieldHints[fk] ? <HintLine hint={a.fieldHints[fk]} /> : null}
                    <PerBirdLine qty={num(r.values[qk])} birds={birds} />
                    {a?.fieldHints[qk] ? <HintLine hint={a.fieldHints[qk]} /> : null}
                  </View>
                );
              })}

              <FeedPlanTable
                plan={r.lookup?.feed_plan ?? []}
                stock={r.lookup?.farm_feed_stock ?? []}
                typed={typedFeed(r.values)}
                lost={num(r.values.mortality) + num(r.values.culls)}
                live={r.lookup?.live_birds}
              />

              <FeedAnalysisCards
                analysis={feedAnalysis(
                  r.lookup,
                  num(r.values.feed_1_qty) + num(r.values.feed_2_qty),
                  num(r.values.avg_weight_gms)
                )}
                phase={r.lookup?.feed_phase?.phase_name}
              />

              {feed ? <FeedBar feed={feed} /> : null}

              {a?.issues.length ? (
                <ValidationSummary issues={a.issues} notes={a.notes} label={farmLabel(r)} />
              ) : null}

              <SectionHead n={3} title="Geo Positioning" icon="map-marker-outline" required={needsFix(r)} tone="info" />
              <LocationPanel
                row={r}
                needed={needsFix(r)}
                notice={r.lookup?.gps_notice}
                onRetake={() => takeLocation(r.key)}
                onWhatToDo={() =>
                  r.lookup?.gps_notice && setNoticeShown({ key: r.key, text: r.lookup.gps_notice })
                }
              />
              <FarmNoticeModal
                notice={noticeShown?.key === r.key ? noticeShown.text : null}
                onClose={() => setNoticeShown(null)}
              />

              <SectionHead n={4} title="Disease" icon="virus-outline" />
              <DiseaseField
                value={r.values.diseases ?? ""}
                onChange={setRowValue(r.key, "diseases")}
              />
              <FormControl
                field={F_DISEASE_REMARKS}
                value={r.values.disease_remarks ?? ""}
                onChange={setRowValue(r.key, "disease_remarks")}
              />

              <SectionHead n={5} title="Remarks" icon="message-text-outline" />
              <FormControl
                field={F_REMARKS}
                value={r.values.remarks ?? ""}
                onChange={setRowValue(r.key, "remarks")}
              />

              {a ? <FeedCheck advice={a} /> : null}
            </View>
          );
        })}

        {editing ? null : <Button title="Add another farm" variant="ghost" onPress={addRow} />}
      </KeyboardAwareScrollView>
    </View>
  );
}

/** The row as the screen should show it: with two open batches, nothing that
 *  belongs to one flock appears until that flock has been picked. */
const shownRow = (r: GridRow): GridRow =>
  r.lookup ? { ...r, lookup: lookupForPickedBatch(r.lookup, r.values.batch) } : r;

const farmLabel = (r: GridRow): string => r.lookup?.batch_name || `Farm ${r.values.farm}`;

/**
 * Several photos for one category.
 *
 * A day's mortality is rarely one photograph, so each category holds a strip:
 * thumbnails of what is already attached, plus one tile to add another until
 * the cap is reached. Straight to the camera, no gallery — these are evidence
 * of what was in the shed today, and a picture off the roll could be anything.
 *
 * Saved photos are shown but not removable here: deleting evidence from a
 * record that has already been filed is not a field action.
 */
function PhotoStrip({
  label,
  uris,
  canAdd = true,
  onAdd,
  onRemove,
  inline = false,
}: {
  label: string;
  uris: string[];
  /** Sits in a form row: a short label, and thumbnails scroll sideways inside
   *  the cell instead of wrapping onto more lines. */
  inline?: boolean;
  /** False when the user has no Upload right: thumbnails stay, the camera goes. */
  canAdd?: boolean;
  onAdd: () => void;
  onRemove: (uri: string) => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [busy, setBusy] = useState(false);
  const full = uris.length >= MAX_PHOTOS_PER_KIND;

  const add = async () => {
    setBusy(true);
    try {
      await onAdd();
    } finally {
      setBusy(false);
    }
  };

  const thumbs = uris.map((uri) => (
    <View key={uri} style={styles.stripItem}>
      <Image source={{ uri }} style={styles.stripThumb} />
      {isLocalCapture(uri) ? (
        <Pressable onPress={() => onRemove(uri)} hitSlop={6} style={styles.stripRemove}>
          <AppIcon name="close-circle" size={18} color={colors.danger} />
        </Pressable>
      ) : null}
    </View>
  ));
  const noRole =
    !canAdd && !uris.length ? <Text style={styles.stripCount}>Your role cannot attach photos</Text> : null;
  const addTile =
    full || !canAdd ? null : (
      <Pressable
        style={[styles.stripAdd, inline ? styles.stripAddInline : null]}
        onPress={add}
        disabled={busy}
      >
        <AppIcon name="camera-plus-outline" size={16} color={colors.tint} />
        <Text style={styles.stripAddText}>{busy ? "Opening…" : "Add"}</Text>
      </Pressable>
    );
  return (
    <View style={inline ? styles.stripInline : styles.strip}>
      {label ? (
        <Text style={styles.stripLabel} numberOfLines={1}>
          {label}
          <Text style={styles.stripCount}>
            {"  "}
            {uris.length}/{MAX_PHOTOS_PER_KIND}
          </Text>
        </Text>
      ) : null}
      {inline ? (
        // Add stays put at the left of the cell; the pictures taken so far
        // scroll beside it, so a new capture never pushes the button away.
        <View style={styles.stripInlineRow}>
          {addTile}
          {noRole}
          <ScrollView
            horizontal
            nestedScrollEnabled
            showsHorizontalScrollIndicator={false}
            style={styles.stripInlineScroll}
            contentContainerStyle={styles.stripRowInline}
          >
            {thumbs}
          </ScrollView>
        </View>
      ) : (
        <View style={styles.stripRow}>
          {thumbs}
          {noRole}
          {addTile}
        </View>
      )}
    </View>
  );
}

/** A select's display text for a value — the name, never the raw id. */
const labelOf = (field: FormField, value: string): string =>
  field.options?.find((o) => o.value === value)?.label ?? (value ? `#${value}` : "—");

/**
 * A field shown but not editable, because changing it would not correct the
 * record — it would point at a different one. Rendered as a field rather than
 * hidden, so an edit still shows which flock and which day it belongs to.
 */
function LockedField({ label, value }: { label: string; value: string }) {
  const styles = useStyles();
  const { colors } = useTheme();
  return (
    <View style={styles.locked}>
      <Text style={styles.lockedLabel}>{label}</Text>
      <View style={styles.lockedBox}>
        <Text style={styles.lockedValue} numberOfLines={1}>
          {value}
        </Text>
        <AppIcon name="lock-outline" size={14} color={colors.textFaint} />
      </View>
    </View>
  );
}

/** Who this flock is — the facts the supervisor checks before typing anything.
 *  Laid out as the reference card: a round farm badge and name, then each fact
 *  as a small icon with its label over its value, three to a row, so a long shed
 *  or breed name wraps instead of being cut to "Bree…". */
function FlockPanel({ row, farmName }: { row: GridRow; farmName: string }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const l = row.lookup!;
  return (
    <View style={styles.flockCard}>
      <View style={styles.factGrid}>
        {/* What decides today's entry first: age, phase, live birds. The
            identifying details follow, the rarely-read ones last. */}
        <Fact icon="calendar-clock" label="Age (Today)" value={`Day ${l.age_days}`} strong />
        <Fact icon="chart-line" label="Phase" value={l.feed_phase?.phase_name || "—"} wrap />
        <Fact icon="heart-outline" label="Live Birds" value={fmtInt(l.live_birds)} strong />
        <Fact icon="home-outline" label="Batch" value={l.batch_name} />
        <Fact
          icon="calendar-outline"
          label="Placement"
          value={l.start_date ? formatDate(l.start_date) : "—"}
        />
        <Fact icon="account-group-outline" label="Opening Birds" value={fmtInt(l.opening_birds)} />
        <Fact icon="dna" label="Breed" value={l.breed_name || "—"} wrap />
        <Fact icon="bird" label="Bird Type" value={l.bird_type || "—"} />
        <Fact icon="warehouse" label="Shed" value={l.shed_name || "—"} />
      </View>
    </View>
  );
}

/** Where the flock's losses stand once this entry is applied. */
function MortalityPanel({
  flock,
}: {
  flock: NonNullable<ReturnType<typeof flockSummary>>;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  return (
    <View style={styles.panel}>
      <View style={styles.panelHead}>
        <AppIcon name="heart-pulse" size={18} color={colors.danger} />
        <Text style={[styles.panelTitle, { color: colors.danger, fontSize: 14 }]}>Mortality Summary</Text>
        <Text style={styles.statLabel}>birds · % of opening</Text>
      </View>
      <View style={styles.statRow}>
        <Stat
          label="Total Mortality"
          value={fmtInt(flock.mortality)}
          pct={flock.mortalityPct}
          tone="bad"
        />
        <Stat
          label="Total Culls"
          value={fmtInt(flock.culls)}
          pct={flock.cullsPct}
          tone="info"
        />
        <Stat
          label="Live Birds"
          value={fmtInt(flock.live)}
          pct={flock.livePct}
          tone="ok"
        />
      </View>
    </View>
  );
}

function Stat({
  label,
  value,
  pct,
  tone,
}: {
  label: string;
  value: string;
  pct: number;
  tone: Tone;
}) {
  const styles = useStyles();
  return (
    <View style={styles.stat}>
      <Text style={styles.statLabel}>{label}</Text>
      <Text style={styles.statValue}>{value}</Text>
      <Text style={[styles.statPill, styles[`pill_${tone}`]]}>
        {pct.toFixed(2)}%
      </Text>
    </View>
  );
}

function Fact({ icon, label, value, strong, wrap }: { icon: IconName; label: string; value: string; strong?: boolean; wrap?: boolean }) {
  const styles = useStyles();
  const { colors } = useTheme();
  return (
    <View style={styles.fact}>
      <AppIcon name={icon} size={16} color={colors.broiler} />
      <View style={styles.factText}>
        <Text style={styles.factLabel} numberOfLines={1}>
          {label}
        </Text>
        <Text
          style={[styles.factValue, strong ? styles.factValueStrong : null]}
          numberOfLines={wrap ? 2 : 1}
          adjustsFontSizeToFit={!wrap}
          minimumFontScale={0.75}
        >
          {value}
        </Text>
      </View>
    </View>
  );
}

function SectionHead({
  n,
  title,
  icon,
  required,
  tone,
}: {
  n: number;
  title: string;
  icon: IconName;
  required?: boolean;
  tone?: "bad" | "ok" | "info";
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  return (
    <View style={[styles.sectionHead, tone ? styles[`sectionTint_${tone}`] : null]}>
      <Text style={styles.sectionNum}>{n}</Text>
      <Text style={styles.sectionTitle}>
        {title.toUpperCase()}
        {required ? <Text style={{ color: colors.danger }}> *</Text> : null}
      </Text>
      <AppIcon name={icon} size={16} color={colors.textMuted} />
    </View>
  );
}

/** Feed store left on the farm after this row — the web grid's Stock column.
 *  Read-only: it is derived from the opening balance and the kgs entered. */
/**
 * The reference's Performance and Feed Analysis cards: FCR against the breed
 * standard, and feed per bird against the standard's. All figures come from the
 * breed curve and the feed already booked, so they move as feed is typed.
 * FCR needs a weight; when it comes from the last weighing rather than today's
 * the card says so, so an old weight is never passed off as fresh.
 */
function FeedAnalysisCards({
  analysis: a,
  phase,
}: {
  analysis: ReturnType<typeof feedAnalysis>;
  phase?: string;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  if (!a) return null;
  const two = (n: number | null) => (n == null ? "—" : n.toFixed(2));
  const grams = (n: number | null) => (n == null ? "—" : `${n.toFixed(1)} g`);
  const pct = (n: number | null) => (n == null ? "" : `${n > 0 ? "+" : ""}${n.toFixed(1)}%`);
  const within = a.fcrPct != null && a.fcrPct <= 0;
  const cell = (label: string, value: string, tone?: string, sub?: string) => (
    <View style={styles.fsTile4} key={label}>
      <Text style={styles.fsLabel} numberOfLines={1}>{label}</Text>
      <Text style={[styles.fsValue, tone ? { color: tone } : null]} numberOfLines={1}>{value}</Text>
      {sub ? <Text style={[styles.fsLabel, tone ? { color: tone } : null]} numberOfLines={1}>{sub}</Text> : null}
    </View>
  );
  const varTone = a.varianceG == null ? undefined : a.varianceG <= 0 ? colors.success : colors.danger;
  return (
    <>
      <View style={[styles.fsCard, { backgroundColor: "#EEE9FB" }]}>
        <View style={styles.panelHead}>
          <AppIcon name="chart-line" size={16} color="#5B3FA8" />
          <Text style={[styles.panelTitle, { color: "#5B3FA8", fontSize: 14 }]}>
            Performance (Upto Day {a.ageDays})
          </Text>
        </View>
        <View style={styles.fsGrid}>
          {cell("FCR Actual", two(a.fcrActual), "#5B3FA8")}
          {cell("FCR Target", two(a.fcrTarget))}
          {cell("Cum/Bird", a.actualG ? `${(a.actualG / 1000).toFixed(3)} kg` : "—")}
          {cell("Std Cum", a.standardG != null ? `${(a.standardG / 1000).toFixed(3)} kg` : "—")}
        </View>
        {a.fcrPct != null ? (
          <Text style={{ color: a.weightSource === "last" ? colors.warning : within ? colors.success : colors.danger, fontWeight: "700", fontSize: 12 }}>
            {within ? "✓ FCR is within target" : "▲ FCR is above target"} ({pct(a.fcrPct)})
            {a.weightSource === "last"
              ? `  · weight of ${a.weightDate ? formatDate(a.weightDate) : "last weighing"}`
              : ""}
          </Text>
        ) : (
          <Text style={styles.fsLabel}>FCR needs a body weight — enter Avg. Weight.</Text>
        )}
      </View>
      <View style={[styles.fsCard, { backgroundColor: colors.infoLight }]}>
        <View style={styles.panelHead}>
          <AppIcon name="sack" size={16} color={colors.info} />
          <Text style={[styles.panelTitle, { color: colors.info, fontSize: 14 }]}>
            Feed Analysis{phase ? ` (${phase})` : ""}
          </Text>
        </View>
        <View style={styles.fsGrid}>
          {cell("Actual/Bird", grams(a.actualG))}
          {cell("Std/Bird", grams(a.standardG))}
          {cell("Variance", a.varianceG == null ? "—" : `${a.varianceG > 0 ? "+" : ""}${a.varianceG.toFixed(1)} g`, varTone, pct(a.variancePct))}
          {cell("FCR So Far", two(a.fcrActual))}
        </View>
      </View>
    </>
  );
}

/**
 * The reference's "Feed Plan & Consumption" strip: what the flock was owed to
 * begin with, what its losses gave back, what is owed now, and how much of that
 * has been fed. Original is cap x opening birds; Revised is the server's
 * mortality-adjusted requirement (less anything typed on this row); Remaining is
 * the To Feed figure, never below nought. Hidden when the server sent no plan.
 */
function FeedPlanSummary({
  plan, opening, sold, typed, lost, live,
}: {
  plan: FeedPlanRow[];
  opening?: number;
  /** Birds already sold: their unused allowance is given back too, so the
   *  adjustment is no longer deaths alone and says so. */
  sold?: number;
  typed: Record<string, number>;
  lost: number;
  live?: number;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  if (!plan.length) return null;
  const { total } = feedPlanLines(plan, typed, lost, live);
  const original = opening != null
    ? plan.reduce((a, p) => a + num(p.cap_per_bird_kg) * opening, 0)
    : null;
  const adj = original != null ? total.required - original : null;
  const kg = (n: number | null) => (n == null ? "—" : `${n.toFixed(2)} kg`);
  const tile = (label: string, value: string, tone?: string) => (
    <View style={styles.fsTile} key={label}>
      <Text style={styles.fsLabel} numberOfLines={1}>{label}</Text>
      <Text style={[styles.fsValue, tone ? { color: tone } : null]} numberOfLines={1}>{value}</Text>
    </View>
  );
  return (
    <View style={styles.fsCard}>
      <View style={styles.panelHead}>
        <AppIcon name="target" size={16} color={colors.success} />
        <Text style={[styles.panelTitle, { color: colors.success, fontSize: 14 }]}>Feed Plan & Consumption</Text>
      </View>
      <View style={styles.fsGrid}>
        {tile("Original Req.", kg(original))}
        {tile((sold ?? 0) > 0 ? "Mort/Sale Adj." : "Mort. Adj.", kg(adj), adj != null && adj < 0 ? colors.danger : undefined)}
        {tile("Revised Req.", kg(total.required), colors.success)}
        {tile("Consumed", kg(total.fed))}
        {tile("Farm Stock", kg(total.balance), total.balance < 0 ? colors.danger : undefined)}
        {tile("Remaining", kg(total.toFeed), colors.info)}
      </View>
    </View>
  );
}

/**
 * One thin bar per feed: green is what has been consumed within the
 * requirement, red what was fed past it (or taken off this feed because an
 * earlier one was over-fed), blue what is still to feed, amber stock beyond need.
 * The segments add up to the larger of Required and Sent, so the bar is to scale.
 */
function FeedPlanBar({ line }: { line: { required: number; fed: number; toFeed: number;
                                      extra: number; carryIn: number } }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const within = Math.max(0, Math.min(line.fed, line.required));
  const over = Math.max(0, line.fed - line.required) + Math.max(0, line.carryIn);
  const segs = [
    { v: within, c: colors.success },
    { v: over, c: colors.danger },
    { v: Math.max(0, line.toFeed), c: colors.info },
    { v: Math.max(0, line.extra), c: colors.warning },
  ].filter((x) => x.v > 0.005);
  return (
    <View style={styles.fpBar}>
      {segs.length ? segs.map((x, i) => (
        <View key={i} style={{ flex: x.v, backgroundColor: x.c }} />
      )) : <View style={{ flex: 1 }} />}
    </View>
  );
}

/**
 * What each feed still needs, what has reached the farm, and what is left.
 *
 * A table rather than the run of sentences it started as: five numbers about
 * three feeds read as a grid and, as prose, ran past the height of the phone.
 * Placed between the two feed slots, where the decision it informs is made —
 * whether the optional slot is needed at all.
 *
 * Recomputed against what is being typed, so the balance is the one after this
 * entry. `sent` is farm-level, because a delivery is booked to a farm and not
 * to a flock.
 */
function FeedPlanTable({
  plan, stock, typed, lost, live,
}: {
  plan: FeedPlanRow[];
  stock: { item: number; name: string; kg: string }[];
  /** kg being entered on this row, per item id. */
  typed: Record<string, number>;
  /** Birds booked as dead or culled on this row — the only part of the
   *  requirement the server has not already accounted for. */
  lost: number;
  /** The flock before this row's losses (the server's live count). */
  live?: number;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  if (!plan.length && !stock.length) return null;

  const { lines: rows, total: sum } = feedPlanLines(plan, typed, lost, live);

  // `signed` colours a figure by which side of zero it falls, the same way the
  // Stock box does — the balance columns are the ones read for that.
  const Cell = ({ v, bad, mark, signed, warn }: {
    v: number; bad?: boolean; mark?: boolean; signed?: boolean; warn?: boolean;
  }) => (
    <Text
      style={[styles.fpNum,
              bad && styles.fpBad,
              warn && !bad && styles.fpWarn,
              signed && !bad && v > 0 && styles.fpOk]}
      numberOfLines={1}
    >
      {v.toFixed(1)}
      {mark ? <Text style={styles.fpMark}>*</Text> : null}
    </Text>
  );

  return (
    <View style={styles.fpWrap}>
      <View style={[styles.fpRow, styles.fpHeadRow]}>
        <Text style={[styles.fpHead, styles.fpName]} numberOfLines={1}>Feed (kg)</Text>
        {(["Req", "Sent", "Consumed", "Extra", "Remaining"] as const).map((h) => (
          <Text key={h} style={[styles.fpHead, styles.fpNum, styles.fpHeadCell]} numberOfLines={1}>{h}</Text>
        ))}
      </View>
      {rows.map((r) => (
        <View key={r.item}>
          <View style={styles.fpRow}>
            <Text style={[styles.fpCell, styles.fpName]} numberOfLines={1}>{r.name}</Text>
            <Cell v={r.required} />
            <Cell v={r.sent} mark={r.flagOn === "sent"} />
            <Cell v={r.fed} bad={r.remaining < 0} />
            <Cell v={r.extra} warn={r.extra > 0} />
            <Cell v={r.toFeed} mark={r.flagOn === "remaining"} />
          </View>
          <FeedPlanBar line={r} />
          {r.balance !== 0 || r.carryIn > 0 ? (
            <Text style={[styles.fpSub, r.balance < 0 && styles.fpBad]} numberOfLines={1}>
              {r.balance !== 0 ? `In store ${r.balance.toFixed(1)}` : ""}
              {r.balance !== 0 && r.carryIn > 0 ? "  ·  " : ""}
              {r.carryIn > 0 ? `${r.carryIn.toFixed(1)} over-fed earlier, taken off` : ""}
            </Text>
          ) : null}
        </View>
      ))}
      {rows.length > 1 ? (
        <View style={[styles.fpRow, styles.fpTotalRow]}>
          <Text style={[styles.fpCell, styles.fpName, styles.fpTotal]} numberOfLines={1}>
            All feed
          </Text>
          <Text style={[styles.fpNum, styles.fpTotal]} numberOfLines={1}>
            {sum.required.toFixed(1)}
          </Text>
          <Text style={[styles.fpNum, styles.fpTotal]} numberOfLines={1}>
            {sum.sent.toFixed(1)}
          </Text>
          <Text style={[styles.fpNum, styles.fpTotal]} numberOfLines={1}>
            {sum.fed.toFixed(1)}
          </Text>
          <Text style={[styles.fpNum, styles.fpTotal, sum.extra > 0 && styles.fpWarn]}
                numberOfLines={1}>
            {sum.extra.toFixed(1)}
          </Text>
          <Text style={[styles.fpNum, styles.fpTotal]} numberOfLines={1}>
            {sum.toFeed.toFixed(1)}
          </Text>
        </View>
      ) : null}
      <View style={styles.fpKey}>
        {([["Consumed", colors.success], ["Remaining", colors.info],
           ["Extra", colors.warning], ["Over-fed", colors.danger]] as const).map(([t, c]) => (
          <Text key={t} style={styles.fpKeyText}>
            <Text style={{ color: c }}>{"\u25A0 "}</Text>{t}
          </Text>
        ))}
      </View>
      <Text style={styles.fpStock}>
        Suggested dispatch (not an issue): {sum.dispatch.toFixed(1)} kg
      </Text>
      {rows.some((r) => r.flag && !r.flag.endsWith("spare")) ? (
        <Text style={styles.fpLegend} numberOfLines={2}>
          {rows.filter((r) => r.flag && !r.flag.endsWith("spare")).map((r) => `* ${r.name}: ${r.flag}`).join("   ")}
        </Text>
      ) : null}
      {stock.length ? (
        <Text style={styles.fpStock}>
          On the farm now:{" "}
          {stock.map((x) => `${x.name} ${num(x.kg).toFixed(1)}`).join(" · ")} kg
        </Text>
      ) : null}
    </View>
  );
}

function StockCell({ label, value, state = "idle", onRetry }: {
  label: string;
  value: number | null;
  state?: "failed" | "loading" | "idle";
  onRetry?: () => void;
}) {
  const styles = useStyles();
  // Three states, not two: short is a warning, in-hand is a reassurance, and
  // not yet known is neither. Colouring only the bad one left "you have feed"
  // looking the same as "nobody has told me yet".
  const short = value != null && value < 0;
  const inHand = value != null && value > 0;
  return (
    <View style={styles.stockCell}>
      <Text style={styles.stockLabel} numberOfLines={1}>{label}</Text>
      {value == null && state === "failed" ? (
        <Pressable onPress={onRetry} style={[styles.stockBox, styles.stockBoxShort]}>
          <Text numberOfLines={1} style={[styles.stockValue, styles.stockValueShort]}>Retry</Text>
        </Pressable>
      ) : (
      <View style={[styles.stockBox,
                    short ? styles.stockBoxShort : null,
                    inHand ? styles.stockBoxOk : null]}>
        <Text numberOfLines={1} adjustsFontSizeToFit minimumFontScale={0.7}
              style={[styles.stockValue,
                      short ? styles.stockValueShort : null,
                      inHand ? styles.stockValueOk : null]}>
          {value == null ? (state === "loading" ? "…" : "Auto") : value.toFixed(1)}
        </Text>
      </View>
      )}
    </View>
  );
}

/** Grams per live bird for one feed slot. */
function PerBirdLine({ qty, birds }: { qty: number; birds: number }) {
  const styles = useStyles();
  const g = feedPerBirdG(qty, birds);
  if (g == null) return null;
  return <Text style={styles.perBird}>Feed / Bird: {g.toFixed(1)} g</Text>;
}

/** The day's feed against the breed standard, as a bar. */
function FeedBar({ feed }: { feed: NonNullable<ReturnType<typeof feedStandard>> }) {
  const styles = useStyles();
  const tone = feedTone(feed.pct);
  return (
    <View style={styles.bar}>
      <Text style={styles.barLabel}>
        {feed.totalKg.toFixed(1)} / {feed.stdKg.toFixed(1)} kg
      </Text>
      <View style={styles.barTrack}>
        <View
          style={[
            styles.barFill,
            styles[`fill_${tone}`],
            // Past the standard the bar is full and the percentage carries the
            // overshoot — a bar drawn past its own track reads as a glitch.
            { width: `${Math.min(Math.max(feed.pct, 0), 100)}%` },
          ]}
        />
      </View>
      <Text style={[styles.barPct, styles[`hint_${tone}`]]}>{feed.pct.toFixed(0)}%</Text>
    </View>
  );
}

/** Everything the advisories flagged on this row, collected in one block so it
 *  is read once rather than hunted for field by field. */
function ValidationSummary({
  issues,
  notes,
  label,
}: {
  issues: string[];
  notes: Hint[];
  label: string;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const details = () =>
    Alert.alert(
      label,
      [...issues.map((i) => `• ${i}`), "", ...notes.map((n) => n.text)].join("\n").trim()
    );
  return (
    <View style={styles.validation}>
      <View style={styles.validationHead}>
        <AppIcon name="alert-outline" size={16} color={colors.danger} />
        <Text style={styles.validationTitle}>VALIDATION SUMMARY</Text>
      </View>
      {issues.map((i, k) => (
        <Text key={k} style={styles.validationLine}>
          • {i}
        </Text>
      ))}
      <Pressable onPress={details} hitSlop={8}>
        <Text style={styles.validationLink}>View Details</Text>
      </Pressable>
    </View>
  );
}

/**
 * The row's GPS stamp. Mandatory — the card says so whenever the fix is
 * missing, and `onSave` refuses the round rather than posting a record that
 * cannot be placed.
 */
function LocationPanel({
  row,
  notice,
  needed,
  onRetake,
  onWhatToDo,
}: {
  row: GridRow;
  /** False when the company only asks that the farm's position is on file. */
  needed: boolean;
  /** Server's word that this farm has no position on file, and what to do. */
  notice?: string;
  onRetake: () => void;
  onWhatToDo: () => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const has = hasFix(row);
  if (!needed) {
    return (
      <>
        <View style={styles.geo}>
          <AppIcon name="map-marker-check-outline" size={22} color={colors.textMuted} />
          <View style={styles.geoText}>
            <Text style={styles.geoTitle}>Your location is not needed</Text>
            <Text style={styles.geoTime}>
              Only the farm's own position has to be on file for this entry.
            </Text>
          </View>
        </View>
        {notice ? (
          <Text style={styles.geoWarn}>
            {splitNotice(notice).headline}
            {splitNotice(notice).steps ? (
              <Text style={styles.geoWarnLink} onPress={onWhatToDo}>
                {"  What to do"}
              </Text>
            ) : null}
          </Text>
        ) : null}
      </>
    );
  }
  return (
    <>
      <View style={styles.geo}>
        <AppIcon
          name={has ? "map-marker-check" : "map-marker-alert-outline"}
          size={22}
          color={has ? colors.success : colors.danger}
        />
        <View style={styles.geoText}>
          <Text style={styles.geoTitle}>
            {row.locating ? "Getting position…" : has ? "Position Captured" : "No position yet"}
          </Text>
          {has ? (
            <Text style={styles.geoCoords}>
              {Number(row.values.entry_latitude).toFixed(4)}° N,{" "}
              {Number(row.values.entry_longitude).toFixed(4)}° E
              {row.values.entry_accuracy_m
                ? `  ·  ±${Math.round(Number(row.values.entry_accuracy_m))} m`
                : ""}
            </Text>
          ) : null}
          {row.locatedAt ? (
            <Text style={styles.geoTime}>
              {/* The device's own clock, not UTC: a fix taken at 09:41 must not
                  read as the previous day east of Greenwich. */}
              {row.locatedAt.toLocaleDateString(undefined, {
                day: "2-digit",
                month: "short",
                year: "numeric",
              })}{" "}
              {row.locatedAt.toLocaleTimeString(undefined, {
                hour: "2-digit",
                minute: "2-digit",
              })}
            </Text>
          ) : null}
        </View>
        <Pressable onPress={onRetake} disabled={row.locating} hitSlop={8}>
          <View style={styles.geoBtn}>
            <AppIcon name="crosshairs-gps" size={16} color={colors.tint} />
            <Text style={styles.geoBtnText}>{has ? "Retake" : "Get Position"}</Text>
          </View>
        </Pressable>
      </View>
      {notice ? (
        <Text style={styles.geoWarn}>
          {splitNotice(notice).headline}
          {splitNotice(notice).steps ? (
            <Text
              style={styles.geoWarnLink}
              onPress={onWhatToDo}
            >
              {"  What to do"}
            </Text>
          ) : null}
        </Text>
      ) : null}
      {!has ? (
        <Text style={styles.geoWarn}>
          {row.locateFailed
            ? "Couldn't get a location — check that location permission and GPS are on. The record cannot be saved without one."
            : "GPS location is mandatory. Record cannot be saved without valid location."}
        </Text>
      ) : null}
    </>
  );
}

/**
 * The web grid's notification strip, in full: every advisory line the office
 * sees under a row, plus the cumulative-feed-vs-cap gauge. It is the whole
 * reason a supervisor can tell an over-feed from a heavy flock, so the phone
 * carries it rather than a summary of it.
 */
function FeedCheck({ advice }: { advice: Advice }) {
  const styles = useStyles();
  if (!advice.notes.length && !advice.cap) return null;
  return (
    <View style={styles.notes}>
      <Text style={styles.notesHead}>FEED CHECK</Text>
      {advice.notes.map((n, k) => (
        <HintLine key={k} hint={n} inline />
      ))}
      {advice.cap ? <CapGauge cap={advice.cap} /> : null}
    </View>
  );
}

/** How far a capped feed is through its kg/bird allowance — the changeover. */
function CapGauge({ cap }: { cap: CapProgress }) {
  const styles = useStyles();
  return (
    <View style={styles.capRow}>
      <Text style={styles.capLabel}>
        {cap.name} — cumulative feed vs cap
        {cap.note ? <Text style={styles[`hint_${cap.tone}`]}> · {cap.note}</Text> : null}
      </Text>
      <View style={styles.barTrack}>
        <View
          style={[
            styles.barFill,
            styles[`fill_${cap.tone}`],
            { width: `${Math.min(Math.max(cap.pct, 0), 100)}%` },
          ]}
        />
      </View>
      <Text style={styles.capSub}>
        {cap.cum.toFixed(3)} / {cap.cap.toFixed(3)} kg/bird cum. ({cap.pct.toFixed(0)}%)
      </Text>
    </View>
  );
}

/** The previous weighing, under the box asking for today's. It colours by how
 *  stale it is: a day between weighings is normal, two is worth noticing, and
 *  at three the figure is a weighing that was missed, not a reading. */
function LastWeightLine({ lookup }: { lookup?: DailyEntryLookup | null }) {
  const styles = useStyles();
  // Measured from the real day, not the row's date: a row can be backdated to
  // fill in a missed day, which would call an old weighing fresh.
  const note = lastWeightNote(lookup, todayISO());
  if (!note) return null;
  return (
    <Text style={[styles.lastWeight, styles[`hint_${note.tone}`]]}>
      {note.text}
    </Text>
  );
}

function HintLine({ hint, inline }: { hint: Hint; inline?: boolean }) {
  const styles = useStyles();
  return (
    <Text style={[inline ? styles.noteLine : styles.hint, styles[`hint_${hint.tone}`]]}>
      {hint.text}
    </Text>
  );
}

/** Thousands-separated whole number, or an em dash when unknown. */
const fmtInt = (n?: number): string => (n == null ? "—" : n.toLocaleString());

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md, gap: spacing.md },
  card: {
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    padding: spacing.md,
    ...shadow(1),
  },
  headerBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.xs,
    borderWidth: 1,
    borderColor: colors.onDark,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.sm,
    paddingVertical: 4,
  },
  headerBtnText: { ...type.caption, color: colors.onDark },
  headerNote: { ...type.caption, color: colors.textMuted },

  pairRow: { flexDirection: "row", gap: spacing.md },
  pairCell: { flex: 1, minWidth: 0 },
  // Three across a phone needs a tighter gap than two, and every cell has to
  // be allowed to shrink or the longest label pushes the row wider than the
  // card. "Avg. Weight (g)" is the one that does it.
  tripleRow: { flexDirection: "row", gap: spacing.sm },
  tripleCell: { flex: 1, minWidth: 0 },

  rowHead: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    marginBottom: spacing.sm,
  },
  rowTitleBox: { flex: 1, minWidth: 0, marginRight: spacing.sm },
  rowTitle: { ...type.h3, color: colors.text },
  rowDate: { ...type.caption, color: colors.textMuted },
  remove: { ...type.label, color: colors.danger },

  panel: {
    backgroundColor: colors.surfaceAlt,
    borderRadius: radius.md,
    padding: spacing.md,
    marginBottom: spacing.md,
    gap: spacing.sm,
  },
  panelHead: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  panelTitle: { ...type.title, color: colors.broiler },
  flockCard: {
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.border,
    paddingVertical: spacing.sm,
    paddingHorizontal: spacing.md,
    marginBottom: spacing.sm,
    gap: spacing.sm,
  },
  flockHead: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  flockBadge: {
    width: 34, height: 34, borderRadius: 17, backgroundColor: colors.broiler,
    alignItems: "center", justifyContent: "center",
  },
  flockHeadText: { flex: 1, minWidth: 0 },
  flockName: { ...type.h3, color: colors.text },
  flockSub: { ...type.caption, color: colors.textMuted },
  factGrid: { flexDirection: "row", flexWrap: "wrap", rowGap: spacing.sm },
  fact: { flexDirection: "row", alignItems: "flex-start", gap: spacing.xs, width: "33.33%", paddingRight: spacing.xs },
  factText: { flex: 1, minWidth: 0 },
  factLabel: { ...type.caption, color: colors.textMuted },
  factValue: { ...type.caption, color: colors.text, fontWeight: "700" },
  factValueStrong: { ...type.body, fontWeight: "800", color: colors.broiler },

  fsCard: {
    backgroundColor: colors.successLight,
    borderRadius: radius.md,
    paddingVertical: spacing.sm,
    paddingHorizontal: spacing.md,
    marginBottom: spacing.sm,
    gap: spacing.xs,
  },
  fsGrid: { flexDirection: "row", flexWrap: "wrap", rowGap: spacing.xs },
  fsTile4: { width: "25%", paddingRight: spacing.xs },
  fsTile: { width: "33.33%", paddingRight: spacing.xs },
  fsLabel: { ...type.caption, color: colors.textMuted },
  fsValue: { ...type.label, color: colors.text, fontWeight: "700" },

  statRow: { flexDirection: "row", gap: spacing.sm },
  stat: { flex: 1, gap: 2 },
  statLabel: { ...type.caption, color: colors.textMuted },
  statValue: { ...type.h3, color: colors.text },
  statPill: {
    ...type.caption,
    fontSize: 10,
    overflow: "hidden",
    borderRadius: radius.pill,
    paddingHorizontal: spacing.sm,
    paddingVertical: 2,
    alignSelf: "flex-start",
  },
  pill_ok: { backgroundColor: colors.successLight, color: colors.success },
  pill_bad: { backgroundColor: colors.dangerLight, color: colors.danger },
  pill_warn: { backgroundColor: colors.warningLight, color: colors.warning },
  pill_info: { backgroundColor: colors.infoLight, color: colors.info },

  /* The feed plan grid — five numbers about three feeds, which as sentences
     ran past the height of the phone. */
  fpWrap: {
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    backgroundColor: colors.surface, paddingVertical: 4, paddingHorizontal: 6,
    marginTop: spacing.xs, marginBottom: spacing.md,
    // Capped rather than stretched: on a tablet or the web build the columns
    // spread until the figures sat a hand apart and stopped reading as rows.
    maxWidth: 560,
  },
  // No fixed heights anywhere: a row is as tall as its text, which is what
  // lets the type size change without the layout having to be retuned.
  fpRow: { flexDirection: "row", alignItems: "center", paddingVertical: 2 },
  // Title case, not capitals: "CONSUMED" and "REMAINING" in capitals were wider
  // than their columns and ran into the heading beside them.
  fpHead: {
    ...type.caption, fontSize: 8, color: colors.text, fontWeight: "800",
    letterSpacing: 0,
  },
  // A tinted band with a firm rule under it, so the headings read as headings
  // and not as another row of figures.
  fpHeadCell: { textAlign: "center", borderLeftWidth: 1, borderLeftColor: colors.textFaint, paddingLeft: 1, paddingRight: 1, minWidth: 50 },
  fpHeadRow: {
    backgroundColor: colors.surfaceAlt, borderRadius: 4, paddingVertical: 4,
    paddingHorizontal: 2, marginBottom: 3,
    borderBottomWidth: 2, borderBottomColor: colors.textFaint,
  },
  fpBar: {
    flexDirection: "row", height: 5, borderRadius: 3, overflow: "hidden",
    backgroundColor: colors.border, marginTop: 1, marginBottom: 2,
  },
  fpKeyText: { ...type.caption, fontSize: 9, color: colors.textMuted },
  fpKey: { flexDirection: "row", flexWrap: "wrap", gap: 8, paddingTop: 3 },
  fpSub: { ...type.caption, fontSize: 8, color: colors.textFaint, paddingBottom: 2 },
  fpWarn: { color: colors.warning, fontWeight: "700" },
  fpCell: { ...type.caption, fontSize: 10, color: colors.text },
  // The columns size themselves: the figures share the width evenly but never
  // squash below what "3426.0*" needs, and the name takes whatever is left and
  // gives it back first when the screen is narrow. Same rule on every row, so
  // they stay in line whatever each one happens to contain.
  fpName: { flex: 1.25, minWidth: 50, flexShrink: 1, paddingRight: 2 },
  fpNum: { flex: 1, minWidth: 46, textAlign: "center", ...type.caption,
           fontSize: 10, color: colors.text, paddingLeft: 2 },
  fpBad: { color: colors.danger, fontWeight: "700" },
  fpOk: { color: colors.success, fontWeight: "700" },
  fpUnit: { fontSize: 8, fontWeight: "400", color: colors.textFaint },
  fpMark: { color: colors.danger, fontWeight: "700" },
  fpLegend: {
    ...type.caption, fontSize: 9, color: colors.danger,
    borderTopWidth: 1, borderTopColor: colors.border, marginTop: 3, paddingTop: 3,
  },
  fpTotalRow: { borderTopWidth: 1, borderTopColor: colors.border, marginTop: 2, paddingTop: 3 },
  fpTotal: { fontWeight: "800" },
  fpStock: {
    ...type.caption, fontSize: 9, color: colors.textMuted,
    borderTopWidth: 1, borderTopColor: colors.border, marginTop: 3, paddingTop: 3,
  },

  sectionHead: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    marginBottom: spacing.sm,
    borderRadius: radius.sm,
    paddingVertical: spacing.xs,
    paddingHorizontal: spacing.sm,
  },
  sectionTint_bad: { backgroundColor: colors.dangerLight },
  sectionTint_ok: { backgroundColor: colors.successLight },
  sectionTint_info: { backgroundColor: colors.infoLight },
  sectionNum: {
    ...type.caption,
    color: colors.onDark,
    backgroundColor: colors.primary,
    width: 20,
    height: 20,
    borderRadius: radius.sm,
    textAlign: "center",
    lineHeight: 20,
    overflow: "hidden",
  },
  sectionTitle: { ...type.label, color: colors.text, letterSpacing: 0.5, flex: 1 },
  slotHead: { ...type.caption, color: colors.broiler, marginBottom: spacing.xs },

  slotRow: { flexDirection: "row", gap: spacing.sm },
  photoCellLabel: { ...type.label, color: colors.text, marginBottom: spacing.xs },
  photoCellBody: { minHeight: 50, justifyContent: "center", marginBottom: spacing.lg },
  slotCol: { flex: 1, minWidth: 0 },
  photoRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, marginTop: spacing.xs, marginBottom: spacing.sm },
  photoRowLabel: { ...type.label, color: colors.text, width: 84 },
  photoRowBody: { flex: 1, minWidth: 0 },
  photoPair: { flexDirection: "row", gap: spacing.md },
  photoCol: { flex: 1, minWidth: 0 },
  strip: { marginBottom: spacing.sm },
  stripInline: { flex: 1, minWidth: 0 },
  stripInlineRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  stripInlineScroll: { flex: 1 },
  stripRowInline: { flexDirection: "row", gap: spacing.sm, alignItems: "center", paddingRight: spacing.sm },
  stripLabel: { ...type.label, color: colors.text, marginBottom: 2 },
  stripCount: { ...type.caption, color: colors.textMuted },
  stripRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  stripItem: { position: "relative" },
  stripThumb: {
    width: 48,
    height: 48,
    borderRadius: radius.md,
    backgroundColor: colors.surfaceAlt,
  },
  stripRemove: {
    position: "absolute",
    top: -6,
    right: -6,
    backgroundColor: colors.surface,
    borderRadius: radius.pill,
  },
  stripAdd: {
    width: 48,
    height: 48,
    borderWidth: 1,
    borderStyle: "dashed",
    borderColor: colors.borderStrong,
    borderRadius: radius.md,
    backgroundColor: colors.surfaceAlt,
    alignItems: "center",
    justifyContent: "center",
    gap: 2,
  },
  optLink: { flexDirection: "row", alignItems: "center", gap: spacing.xs, paddingVertical: spacing.sm },
  optLinkText: { ...type.label, color: colors.tint },
  stripAddInline: { width: 84, height: 40, flexDirection: "row", gap: spacing.xs },
  stripAddText: { ...type.caption, fontSize: 10, color: colors.tint },

  locked: { marginBottom: spacing.lg },
  lockedLabel: { ...type.label, color: colors.text, marginBottom: spacing.xs },
  lockedBox: {
    minHeight: 50,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    backgroundColor: colors.surfaceAlt,
    paddingHorizontal: spacing.md,
  },
  lockedValue: { ...type.body, color: colors.textMuted, flex: 1 },

  stockCell: { marginBottom: spacing.lg },
  stockLabel: { ...type.label, color: colors.text, marginBottom: spacing.xs },
  stockBox: {
    minHeight: 50,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    backgroundColor: colors.surfaceAlt,
    paddingHorizontal: spacing.md,
    justifyContent: "center",
  },
  stockBoxShort: { borderColor: colors.danger, backgroundColor: colors.dangerLight },
  stockBoxOk: { borderColor: colors.success, backgroundColor: colors.successLight },
  stockValue: { ...type.body, color: colors.textMuted, textAlignVertical: "center" },
  stockValueShort: { color: colors.danger, fontWeight: "700" },
  stockValueOk: { color: colors.success, fontWeight: "700" },
  perBird: { ...type.caption, color: colors.textMuted, marginTop: -spacing.sm, marginBottom: spacing.md },

  bar: { flexDirection: "row", alignItems: "center", gap: spacing.sm, marginBottom: spacing.md },
  barLabel: { ...type.caption, color: colors.textMuted },
  barTrack: {
    flex: 1,
    height: 8,
    borderRadius: radius.pill,
    backgroundColor: colors.surfaceAlt,
    overflow: "hidden",
  },
  barFill: { height: 8, borderRadius: radius.pill },
  fill_ok: { backgroundColor: colors.success },
  fill_warn: { backgroundColor: colors.warning },
  fill_bad: { backgroundColor: colors.danger },
  fill_info: { backgroundColor: colors.textFaint },
  barPct: { ...type.caption, minWidth: 42, textAlign: "right" },

  validation: {
    backgroundColor: colors.dangerLight,
    borderRadius: radius.md,
    padding: spacing.md,
    marginBottom: spacing.md,
    gap: spacing.xs,
  },
  validationHead: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  validationTitle: { ...type.label, color: colors.danger, letterSpacing: 0.5 },
  validationLine: { ...type.caption, color: colors.danger },
  validationLink: { ...type.label, color: colors.danger, textDecorationLine: "underline" },

  geo: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    backgroundColor: colors.surfaceAlt,
    borderRadius: radius.md,
    padding: spacing.md,
  },
  geoText: { flex: 1 },
  geoTitle: { ...type.label, color: colors.text },
  geoCoords: { ...type.caption, color: colors.textMuted },
  geoTime: { ...type.caption, color: colors.success },
  geoBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.xs,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    paddingHorizontal: spacing.sm,
    paddingVertical: spacing.sm,
    backgroundColor: colors.surface,
  },
  geoBtnText: { ...type.caption, color: colors.tint },
  geoWarn: { ...type.caption, color: colors.danger, marginTop: spacing.xs, marginBottom: spacing.md },
  geoWarnLink: { color: colors.tint, fontWeight: "700", textDecorationLine: "underline" },

  hint: { ...type.label, marginTop: -spacing.md, marginBottom: spacing.md },
  // Sits under the weight box in a third-width cell, so it is a size down
  // from the hint above it and wraps rather than clipping.
  lastWeight: {
    ...type.caption,
    fontSize: 11,
    textAlign: "right",
    color: colors.textMuted,
    marginTop: -spacing.sm,
    marginBottom: spacing.md,
  },
  // The gap bands share the hint palette above, so an amber here and an
  // amber there mean the same thing.
  hint_ok: { color: colors.success },
  hint_warn: { color: colors.warning },
  hint_bad: { color: colors.danger },
  hint_info: { color: colors.textMuted },
  notes: {
    borderTopWidth: 1,
    borderTopColor: colors.border,
    paddingTop: spacing.sm,
    gap: spacing.xs,
  },
  notesHead: { ...type.caption, color: colors.textMuted, letterSpacing: 0.5 },
  noteLine: { ...type.caption, lineHeight: 17 },
  capRow: { marginTop: spacing.xs, gap: spacing.xs },
  capLabel: { ...type.caption, color: colors.textMuted },
  capSub: { ...type.caption, color: colors.textMuted },
  statusPill: {
    ...type.caption,
    fontSize: 10,
    overflow: "hidden",
    borderRadius: radius.pill,
    paddingHorizontal: spacing.sm,
    paddingVertical: 2,
  },
  pill_near: { backgroundColor: colors.warningLight, color: colors.warning },
  rowHeadRight: { flexDirection: "row", alignItems: "center", gap: spacing.sm },

  footer: {
    borderTopWidth: 1,
    borderTopColor: colors.border,
    backgroundColor: colors.surface,
    paddingHorizontal: spacing.md,
    paddingTop: spacing.sm,
    gap: spacing.sm,
  },
  footerSummary: { ...type.caption, color: colors.textMuted },
  footerStrong: { color: colors.text, fontWeight: "700" },
  footerActions: { flexDirection: "row", gap: spacing.md, alignItems: "center" },
  footerCancel: { flex: 1 },
  footerSubmit: { flex: 2 },

  formError: {
    ...type.label,
    color: colors.danger,
    backgroundColor: colors.dangerLight,
    padding: spacing.md,
    borderRadius: radius.md,
  },
}));
