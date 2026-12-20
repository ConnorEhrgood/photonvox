package com.photonind.vox.telecom

import android.telecom.Connection
import android.telecom.ConnectionRequest
import android.telecom.ConnectionService
import android.telecom.DisconnectCause
import android.telecom.PhoneAccountHandle

/**
 * The self-managed ConnectionService Telecom binds to (docs/A3-ANDROID.md, PVTelecom). Telecom asks it for a Connection when the app
 * reports an incoming call or places an outgoing one; the Connection is registered under the call id the engine gave. Exported (Telecom
 * is the caller) and protected by BIND_TELECOM_CONNECTION_SERVICE in the manifest, which only the system holds.
 */
class PhotonConnectionService : ConnectionService() {

  override fun onCreateIncomingConnection(
    connectionManagerPhoneAccount: PhoneAccountHandle?,
    request: ConnectionRequest?,
  ): Connection = create(request, incoming = true)

  override fun onCreateOutgoingConnection(
    connectionManagerPhoneAccount: PhoneAccountHandle?,
    request: ConnectionRequest?,
  ): Connection = create(request, incoming = false)

  override fun onCreateIncomingConnectionFailed(connectionManagerPhoneAccount: PhoneAccountHandle?, request: ConnectionRequest?) {
    failed(request)
  }

  override fun onCreateOutgoingConnectionFailed(connectionManagerPhoneAccount: PhoneAccountHandle?, request: ConnectionRequest?) {
    failed(request)
  }

  private fun controller() = TelecomController.get(applicationContext)

  private fun create(request: ConnectionRequest?, incoming: Boolean): Connection {
    val read = CallExtras.read(request?.extras)
      ?: return Connection.createFailedConnection(DisconnectCause(DisconnectCause.ERROR, "no_call_id"))
    return controller().createConnection(read, incoming, request?.address)
  }

  private fun failed(request: ConnectionRequest?) {
    val read = CallExtras.read(request?.extras) ?: return
    controller().telecomRefused(read.callId)
  }
}
