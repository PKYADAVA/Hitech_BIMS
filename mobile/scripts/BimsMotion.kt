// BIMS: copied into expo-location by scripts/patch-headless-tasks.js. Edit it there.
package expo.modules.location.taskConsumers

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.location.Location
import android.os.Build
import android.os.SystemClock
import android.util.Log
import com.google.android.gms.location.ActivityRecognition
import com.google.android.gms.location.ActivityTransition
import com.google.android.gms.location.ActivityTransitionRequest
import com.google.android.gms.location.ActivityTransitionResult
import com.google.android.gms.location.DetectedActivity

/**
 * While a shift is recorded: tells a phone at rest from one on the move, so that
 * GPS is used only while moving.
 *
 * Android reports only changes, so a phone already at rest when recording starts
 * is never reported: until a change is heard, the positions decide, and a phone
 * that goes nowhere for three minutes rests too. So does one that Android still
 * calls "in a vehicle" but whose good GPS fixes stay within 50 m for three
 * minutes. Anything that goes wrong (no
 * permission, no Play services) leaves GPS on: it costs battery, never distance.
 */
class BimsMotion(private val context: Context, private val changed: () -> Unit) {
  var still = false
    private set
  private var watching = false
  /** Android has said the person is on the move, and not yet that they stopped. */
  private var onTheMove = false
  private var updates: PendingIntent? = null
  /** The last fix, and the one the phone is counted as not having left. */
  private var lastSeen: Location? = null
  private var anchor: Location? = null
  /** The good fix the phone has stayed within 50 m of, since when it counts. */
  private var dwell: Location? = null
  /** Fixes in a row, while resting, that are far from the anchor. */
  private var farFixes = 0
  private val action = context.packageName + ".BIMS_MOTION"
  /** An alarm, not a timer: a timer stands still while the phone sleeps. */
  private val restAction = context.packageName + ".BIMS_REST"
  private val alarms = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
  private val rest by lazy {
    PendingIntent.getBroadcast(context, 1, Intent(restAction).setPackage(context.packageName),
      PendingIntent.FLAG_UPDATE_CURRENT or
        (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) PendingIntent.FLAG_IMMUTABLE else 0))
  }

  private val receiver = object : BroadcastReceiver() {
    override fun onReceive(from: Context, intent: Intent) {
      if (intent.action == restAction) {
        set(true)
        return
      }
      val result = ActivityTransitionResult.extractResult(intent) ?: return
      for (event in result.transitionEvents) {
        val entered = event.transitionType == ActivityTransition.ACTIVITY_TRANSITION_ENTER
        Log.i(TAG, "Android: activity " + event.activityType + if (entered) " started" else " ended")
        if (event.activityType == DetectedActivity.STILL) {
          onTheMove = !entered
          if (entered) restSoon() else moving()
        } else if (entered) {
          onTheMove = true
          moving()
        }
      }
    }
  }

  /** Safe to call each time recording is registered; a refused start is tried again. */
  fun start() {
    if (watching) return
    val transitions = listOf(
      DetectedActivity.STILL to ActivityTransition.ACTIVITY_TRANSITION_ENTER,
      DetectedActivity.STILL to ActivityTransition.ACTIVITY_TRANSITION_EXIT,
      DetectedActivity.IN_VEHICLE to ActivityTransition.ACTIVITY_TRANSITION_ENTER,
      DetectedActivity.ON_BICYCLE to ActivityTransition.ACTIVITY_TRANSITION_ENTER,
      DetectedActivity.WALKING to ActivityTransition.ACTIVITY_TRANSITION_ENTER,
      DetectedActivity.RUNNING to ActivityTransition.ACTIVITY_TRANSITION_ENTER,
    ).map { (activity, transition) ->
      ActivityTransition.Builder().setActivityType(activity).setActivityTransition(transition).build()
    }
    // Mutable: Play services writes what happened into it.
    val flags = PendingIntent.FLAG_UPDATE_CURRENT or
      (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0)
    val broadcast = PendingIntent.getBroadcast(context, 0, Intent(action).setPackage(context.packageName), flags)
    val filter = IntentFilter(action).apply { addAction(restAction) }
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
      context.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
    } else {
      context.registerReceiver(receiver, filter)
    }
    updates = broadcast
    watching = true
    try {
      ActivityRecognition.getClient(context)
        .requestActivityTransitionUpdates(ActivityTransitionRequest(transitions), broadcast)
        .addOnSuccessListener {
          Log.i(TAG, "Watching movement")
          if (watching && !onTheMove && !still) restSoon()
        }
        .addOnFailureListener {
          Log.w(TAG, "GPS stays on: " + it.message)
          stop()
        }
    } catch (e: SecurityException) {
      Log.w(TAG, "GPS stays on: " + e.message)
      stop()
    }
  }

  fun stop() {
    alarms.cancel(rest)
    still = false
    onTheMove = false
    lastSeen = null
    anchor = null
    dwell = null
    farFixes = 0
    if (!watching) return
    watching = false
    updates?.let {
      try {
        ActivityRecognition.getClient(context).removeActivityTransitionUpdates(it)
      } catch (e: SecurityException) {
        Log.w(TAG, e.message ?: "Could not stop watching movement")
      }
      it.cancel()
    }
    updates = null
    runCatching { context.unregisterReceiver(receiver) }
  }

  /** In case "moving" is missed: a fix well away from where the phone was. */
  fun seen(locations: List<Location>) {
    for (location in locations) {
      lastSeen = location
      val from = anchor
      if (from == null) {
        anchor = location
      } else if (location.distanceTo(from) > maxOf(FAR_M, from.accuracy + location.accuracy)) {
        if (still) {
          // Battery-saving fixes jump about: one far fix is not a journey.
          if (++farFixes >= 2) {
            anchor = location
            moving()
          }
        } else {
          anchor = location
          // Gone somewhere: the three minutes start again.
          if (watching && !onTheMove) restSoon()
        }
      } else {
        farFixes = 0
      }
      if (!still) stayedPut(location)
    }
  }

  /**
   * Whatever Android calls the activity: three minutes of good GPS fixes within
   * 50 m of one spot is a phone at rest.
   */
  private fun stayedPut(location: Location) {
    if (!location.hasAccuracy() || location.accuracy > GOOD_FIX_M) return
    val from = dwell
    if (from == null || location.distanceTo(from) > REST_RADIUS_M) {
      dwell = location
    } else if (location.elapsedRealtimeNanos - from.elapsedRealtimeNanos >= REST_AFTER_MS * 1_000_000L) {
      onTheMove = false
      alarms.cancel(rest)
      set(true)
    }
  }

  /** Not at once: a halt at a crossing must not turn GPS off. */
  private fun restSoon() {
    // Inexact, so it needs no permission; a deeply sleeping phone may be later.
    alarms.setAndAllowWhileIdle(
      AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + REST_AFTER_MS, rest)
  }

  private fun moving() {
    alarms.cancel(rest)
    set(false)
  }

  private fun set(value: Boolean) {
    if (still == value) return
    still = value
    anchor = lastSeen
    dwell = null
    farFixes = 0
    Log.i(TAG, if (value) "Still: battery-saving location" else "Moving: GPS")
    changed()
  }

  private companion object {
    const val TAG = "BimsMotion"
    const val REST_AFTER_MS = 3 * 60_000L
    const val FAR_M = 150f
    const val REST_RADIUS_M = 50f
    const val GOOD_FIX_M = 30f
  }
}
