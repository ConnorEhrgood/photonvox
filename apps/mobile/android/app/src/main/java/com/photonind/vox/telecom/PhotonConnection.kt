package com.photonind.vox.telecom

import android.net.Uri
import android.telecom.CallAudioState
import android.telecom.Connection
import android.telecom.DisconnectCause
import android.telecom.TelecomManager

/**
 * One call as Telecom sees it (self-managed). Telecom's callbacks (the user answered or declined in the system UI or on a Bluetooth
 * headset, Telecom held or ended the call, the audio route changed) become the contract's PVTelecom events through [TelecomController];
 * the app's own commands (setActive, setHeld, endCall) come in through the controller too. Nothing here logs a number or a name.
 */
class PhotonConnection(val info: CallInfo, val incoming: Boolean, private val controller: TelecomController) : Connection() {
  @Volatile var muted = false
  @Volatile var lastAudio: CallAudioState? = null

  init {
    connectionProperties = PROPERTY_SELF_MANAGED
    connectionCapabilities = CAPABILITY_HOLD or CAPABILITY_SUPPORT_HOLD
    audioModeIsVoip = true
    val (scheme, part) = CallAddress.of(info.number)
    setAddress(Uri.fromParts(scheme, part, null), TelecomManager.PRESENTATION_ALLOWED)
    if (info.name.isNotBlank()) setCallerDisplayName(info.name, TelecomManager.PRESENTATION_ALLOWED)
  }

  override fun onAnswer(videoState: Int) = controller.connectionAnswered(this)

  override fun onAnswer() = controller.connectionAnswered(this)

  override fun onReject() = controller.connectionRejected(this)

  override fun onReject(replyMessage: String?) = controller.connectionRejected(this)

  override fun onDisconnect() = controller.connectionDisconnected(this)

  override fun onAbort() = controller.connectionDisconnected(this)

  override fun onHold() {
    setOnHold()
    controller.emit("hold", mapOf("callId" to info.callId))
  }

  override fun onUnhold() {
    setActive()
    controller.emit("unhold", mapOf("callId" to info.callId))
  }

  override fun onShowIncomingCallUi() = controller.showIncoming(this)

  @Deprecated("Deprecated in Java")
  override fun onCallAudioStateChanged(state: CallAudioState?) {
    if (state == null) return
    lastAudio = state
    controller.emit("audioRoute", AudioRoutes.payload(state.route, state.supportedRouteMask))
  }

  override fun onMuteStateChanged(isMuted: Boolean) {
    muted = isMuted
    controller.emit("mute", mapOf("muted" to isMuted))
  }

  /** End the call from the app's side (or after Telecom ended it): the cause is Telecom's, then the Connection is gone. */
  fun finish(cause: Int) {
    setDisconnected(DisconnectCause(cause))
    destroy()
  }
}
