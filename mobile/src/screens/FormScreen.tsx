import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useEffect, useLayoutEffect, useMemo, useState } from "react";
import { Alert, Text, View } from "react-native";

import { ApiError, Row } from "@/api/types";
import { isLocalCapture } from "@/capture";
import { FormControl } from "@/components/form";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { Button } from "@/components/ui";
import { RESOURCES } from "@/config/catalog";
import { usePicklistConfig } from "@/api/picklists";
import { applyPicklists } from "@/config/picklists";
import { FORMS, FormField } from "@/config/forms";
import { Hint } from "@/domain/dailyEntry";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";
import { colors, makeStyles, spacing, type } from "@/theme";
import { isEmpty, localDay } from "@/utils/format";
import { BillingAddressBox, ShippingAddresses } from "@/components/AddressControls";
import { submitEditProposal } from "@/net/proposeEdit";
import { writeThrough, WriteBody } from "@/net/writeThrough";
import { confirm, notify } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "Form">;

/**
 * Consecutive fields sharing a `group` become one row; everything else stays
 * on its own line. Consecutive on purpose — a group is a visual run, not a
 * set, so a field between two members would otherwise be silently reordered.
 */
function groupFields(fields: FormField[]): FormField[][] {
  const out: FormField[][] = [];
  for (const f of fields) {
    const last = out[out.length - 1];
    if (f.group && last?.length && last[0].group === f.group) last.push(f);
    else out.push([f]);
  }
  return out;
}

export function FormScreen({ route, navigation }: Props) {
  const { resourceKey, mode, row, preset, onDoneGoBack, propose } = route.params;
  const config = RESOURCES[resourceKey];
  const canDelete =
    !config.readOnly && usePermissionsStore((s) => s.canResource)(config.key, config.module, "delete");
  const schema = FORMS[resourceKey];
  // The web's pick-list fields, as drop-downs of the admin's own choices (text boxes until known).
  const picklists = usePicklistConfig();
  const fields = useMemo(() => applyPicklists(schema.fields, picklists), [schema, picklists]);
  const styles = useStyles();

  const finish = () =>
    onDoneGoBack ? navigation.goBack() : navigation.navigate("List", { resourceKey });

  const initial = useMemo(() => {
    const v: Record<string, string> = {};
    for (const f of schema.fields) {
      // A new record starts from the field's declared default; an edit shows what is saved.
      // "today" is resolved as the form opens, so an app left running overnight is not a day behind.
      const start = f.type === "date" && f.defaultValue === "today" ? localDay() : f.defaultValue;
      const raw = row ? row[f.name] : start;
      v[f.name] =
        f.type === "boolean"
          ? raw === true || raw === "true"
            ? "true"
            : "false"
          : isEmpty(raw)
          ? ""
          : String(raw);
      // A geo control's coordinates are API fields with no control of their
      // own, so seed them here or an edit would drop the saved position.
      for (const coord of f.geoFields ?? []) {
        v[coord] = isEmpty(row?.[coord]) ? "" : String(row?.[coord]);
      }
    }
    // Boxes with no field on the record, such as an address split into its parts.
    if (row && schema.seed) Object.assign(v, schema.seed(row));
    return v;
  }, [schema, row]);

  const [values, setValues] = useState<Record<string, string>>(initial);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useLayoutEffect(() => {
    navigation.setOptions({ title: `${mode === "create" ? "New" : "Edit"} ${config.singular}` });
  }, [navigation, mode, config.singular]);

  const set = (name: string) => (val: string) => {
    setValues((prev) => {
      const next = { ...prev, [name]: val };
      // Async auto-fill (e.g. Farm → active Batch + Age), on user change only.
      // A form may declare several derivations, and one may depend on more
      // than one field — Available Stock re-reads whenever farm, item or date
      // moves, since any of the three changes the answer.
      const hooks = schema.autofill
        ? Array.isArray(schema.autofill)
          ? schema.autofill
          : [schema.autofill]
        : [];
      for (const af of hooks) {
        const triggers = Array.isArray(af.on) ? af.on : [af.on];
        if (!triggers.includes(name)) continue;
        af.run(val, next)
          .then((patch) => setValues((cur) => ({ ...cur, ...patch })))
          .catch(() => {});
      }
      return next;
    });
  };

  // Server context behind the advisory hints (breed standards, feed phase, live
  // birds). Reloaded only when one of the declared trigger fields changes, so
  // typing a quantity re-advises instantly off data already in hand.
  const [ctx, setCtx] = useState<unknown>(null);
  const ctxKey = (schema.context?.on ?? []).map((n) => values[n] ?? "").join("|");
  useEffect(() => {
    const cfg = schema.context;
    if (!cfg) return;
    let cancelled = false;
    cfg
      .load(values)
      .then((c) => {
        if (!cancelled) setCtx(c);
      })
      // Advisories are a bonus, never a blocker: if the lookup fails the form
      // stays fully usable, just without hints.
      .catch(() => {
        if (!cancelled) setCtx(null);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ctxKey, schema]);

  // Client-side derived values (amounts, totals, derived quantities) — recomputed
  // each render from the current inputs, mirroring the web forms' calc functions.
  const derived = useMemo(
    () => (schema.compute ? schema.compute(values) : {}),
    [schema, values]
  );

  const advice = useMemo(
    () => (schema.advise ? schema.advise(ctx, values) : null),
    [schema, ctx, values]
  );
  // What each field shows: a computed field wins over any stored value.
  const shown = (name: string): string => derived[name] ?? values[name] ?? "";

  const buildPayload = () => {
    const payload: Record<string, unknown> = { ...(preset ?? {}) };
    for (const f of fields) {
      // A geo control holds no value itself — it persists the coordinate pair
      // it writes, which are real API fields but never rendered on their own.
      if (f.type === "geo") {
        for (const coord of f.geoFields ?? []) {
          if (!isEmpty(values[coord])) payload[coord] = values[coord];
        }
        continue;
      }
      if (f.transient) continue; // display-only helper, never persisted
      const val = derived[f.name] ?? values[f.name];
      if (f.type === "boolean") payload[f.name] = val === "true";
      // An empty list is sent too: it is how everybody is taken off again.
      else if (f.type === "multiselect") payload[f.name] = String(val ?? "").split(",").filter(Boolean);
      else if (!isEmpty(val)) payload[f.name] = val;
    }
    return payload;
  };

  /** Photo fields holding a freshly captured file — these force a multipart send. */
  const pendingPhotos = () =>
    fields.filter(
      (f) => f.type === "photo" && !f.transient && isLocalCapture(values[f.name] ?? "")
    );

  /**
   * A JSON object normally; FormData when a photo was captured, since a file
   * can't be expressed in JSON. An untouched photo field is left out entirely
   * so an edit that doesn't retake the shot keeps the stored image — sending
   * its URL back as a string would make Django try to store the URL as a file.
   */
  const buildBody = (): WriteBody => {
    const photos = pendingPhotos();
    const payload = buildPayload();
    // Photo fields never travel as text: their value is a local file uri, and
    // sending it as a string would store the path instead of the picture.
    for (const f of fields) {
      if (f.type === "photo") delete payload[f.name];
    }
    const files = [...new Set(photos.map((f) => f.name))]
      .map((field) => ({ field, uri: values[field] }));
    return { fields: payload, files };
  };

  const validate = (): boolean => {
    const errs: Record<string, string> = {};
    for (const f of fields) {
      if (f.readOnly) continue; // computed — nothing to enter
      if (f.required && isEmpty(values[f.name])) errs[f.name] = "Required";
    }
    setErrors(errs);
    return Object.keys(errs).length === 0;
  };

  const onSave = async () => {
    setFormError(null);
    if (!validate()) return;
    // Advisory issues (wrong feed for the age, feed over standard, weight off
    // the breed curve) are confirmed, not blocked — the person in the shed
    // knows why a day looks unusual, and refusing the save would just lose it.
    if (advice?.issues.length) {
      const proceed = await confirm({
        title: "Check before saving",
        message: `${advice.issues.map((i) => `• ${i}`).join("\n")}\n\nSave anyway?`,
        confirmLabel: "Save anyway",
        cancelLabel: "Go back",
      });
      if (!proceed) return;
    }
    setSaving(true);
    try {
      // Proposing rather than saving: the same body, queued for approval
      // instead of written. Returns before the invalidate below because
      // nothing about the record has changed yet — refetching the list would
      // only redraw the values the user just proposed to replace.
      if (propose) {
        // `.fields` alone: the wrapper around it belongs to the write path,
        // and any just-captured files with it attach to the saved record —
        // which is precisely what this user has no right to write to.
        if (await submitEditProposal(resourceKey, row as Row, buildBody().fields)) finish();
        return;
      }
      const written = await writeThrough(
        mode === "create"
          ? { label: config.singular, method: "POST", path: config.path, body: buildBody() }
          : { label: config.singular, method: "PATCH",
              path: `${config.path}${(row as Row).id}/`, body: buildBody() });
      queryClient.invalidateQueries({ queryKey: ["list", config.path] });
      if (written.queued) {
        // Held on the phone and nowhere else. Closing the form in silence
        // would read as "filed on the ERP".
        await notify("Saved on this phone",
          `No signal — this ${config.singular.toLowerCase()} is waiting to send, ` +
            "and will go to the ERP by itself once you are back in range.");
      }
      finish();
    } catch (e) {
      handleApiError(e);
    } finally {
      setSaving(false);
    }
  };

  const onDelete = async () => {
    if (!(await confirm({
      title: "Delete",
      message: `Delete this ${config.singular.toLowerCase()}?`,
      confirmLabel: "Delete",
      destructive: true,
    }))) return;
    try {
      await writeThrough({ label: config.singular, method: "DELETE",
                           path: `${config.path}${(row as Row).id}/` });
      queryClient.invalidateQueries({ queryKey: ["list", config.path] });
      navigation.navigate("List", { resourceKey });
    } catch (e) {
      handleApiError(e);
    }
  };

  const handleApiError = (e: unknown) => {
    if (e instanceof ApiError) {
      const fieldErrs: Record<string, string> = {};
      for (const [k, msgs] of Object.entries(e.fields || {})) {
        fieldErrs[k] = Array.isArray(msgs) ? msgs.join(" ") : String(msgs);
      }
      setErrors(fieldErrs);
      setFormError(e.message || "Please fix the errors and try again.");
    } else {
      setFormError((e as Error)?.message ?? "Something went wrong.");
    }
  };

  return (
    <KeyboardAwareScrollView style={styles.screen} contentContainerStyle={styles.content}>
        {formError ? <Text style={styles.formError}>{formError}</Text> : null}

        {groupFields(fields.filter((f) => !f.hidden)).map((chunk, i) => {
          const control = (f: FormField) => f.type === "address" ? (
            <BillingAddressBox key={f.name} field={f} value={shown(f.name)} error={errors[f.name]}
                               onChange={set(f.name)} />
          ) : f.type === "addresses" ? (
            <ShippingAddresses key={f.name} field={f} value={shown(f.name)} billing={shown("address")}
                               states={f.options ?? []} onChange={set(f.name)}
                               ownerId={row ? Number(row.id) : undefined} />
          ) : (
            <View key={f.name} style={chunk.length > 1 ? styles.groupCell : undefined}>
              <FormControl
                field={f}
                value={shown(f.name)}
                values={values}
                fallbackLabel={row ? (row[`${f.name}_label`] as string) : undefined}
                error={errors[f.name]}
                onChange={set(f.name)}
                onPatch={(patch) => setValues((cur) => ({ ...cur, ...patch }))}
              />
              {advice?.fieldHints[f.name] ? (
                <HintLine hint={advice.fieldHints[f.name]} />
              ) : null}
            </View>
          );
          return chunk.length > 1 ? (
            <View key={`g${i}`} style={styles.groupRow}>{chunk.map(control)}</View>
          ) : (
            control(chunk[0])
          );
        })}

        {advice && (advice.notes.length > 0 || advice.statusLabel) ? (
          <View style={styles.adviceCard}>
            {advice.statusLabel ? (
              <Text style={[styles.statusPill, styles[`pill_${advice.status}`]]}>
                {advice.statusLabel}
              </Text>
            ) : null}
            {advice.notes.map((n, i) => (
              <HintLine key={i} hint={n} />
            ))}
          </View>
        ) : null}

        <Button
          title={propose ? "Send for approval"
                         : mode === "create" ? "Create" : "Save changes"}
          onPress={onSave}
          loading={saving}
        />
        <View style={{ marginTop: spacing.sm }}>
          <Button title="Cancel" variant="ghost" onPress={() => navigation.goBack()} />
        </View>
        {mode === "edit" && canDelete && !propose ? (
          <View style={{ marginTop: spacing.sm }}>
            <Button title="Delete" variant="danger" onPress={onDelete} />
          </View>
        ) : null}
        <View style={{ height: spacing.xxl }} />
    </KeyboardAwareScrollView>
  );
}

/** One advisory line, coloured by tone. */
function HintLine({ hint }: { hint: Hint }) {
  const styles = useStyles();
  return <Text style={[styles.hint, styles[`hint_${hint.tone}`]]}>{hint.text}</Text>;
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md },
  hint: { ...type.label, marginTop: -spacing.xs, marginBottom: spacing.sm },
  hint_ok: { color: colors.success },
  hint_warn: { color: colors.warning },
  hint_bad: { color: colors.danger },
  hint_info: { color: colors.textMuted },
  adviceCard: {
    backgroundColor: colors.surfaceAlt,
    borderRadius: 12,
    padding: spacing.md,
    marginBottom: spacing.md,
    gap: spacing.xs,
  },
  statusPill: {
    ...type.label,
    alignSelf: "flex-start",
    overflow: "hidden",
    borderRadius: 999,
    paddingHorizontal: spacing.sm,
    paddingVertical: 2,
    marginBottom: spacing.xs,
  },
  pill_ok: { backgroundColor: colors.successLight, color: colors.success },
  pill_near: { backgroundColor: colors.warningLight, color: colors.warning },
  pill_warn: { backgroundColor: colors.dangerLight, color: colors.danger },
  groupRow: { flexDirection: "row", gap: spacing.sm, alignItems: "flex-start" },
  groupCell: { flex: 1, minWidth: 0 },
  formError: {
    ...type.label,
    color: colors.danger,
    backgroundColor: colors.dangerLight,
    padding: spacing.md,
    borderRadius: 12,
    marginBottom: spacing.md,
  },
}));
