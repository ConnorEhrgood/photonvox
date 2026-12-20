package com.photonind.vox.telecom

import android.telecom.Connection
import android.telecom.ConnectionRequest
import android.telecom.ConnectionService
import android.telecom.DisconnectCause
import android.telecom.PhoneAccountHandle

/**
 * The self-managed ConnectionService Telecom binds to (docs/A3-ANDROID.md, PVTelecom). M0 skeleton: it refuses every connection, so
 * nothing can ring or dial until the telecom lane replaces these two methods with real Connection subclasses.
 */
class PhotonConnectionService : ConnectionService() {

  override fun onCreateIncomingConnection(
    connectionManagerPhoneAccount: PhoneAccountHandle?,
    request: ConnectionRequest?,
  ): Connection = refused()

  override fun onCreateOutgoingConnection(
    connectionManagerPhoneAccount: PhoneAccountHandle?,
    request: ConnectionRequest?,
  ): Connection = refused()

  private fun refused(): Connection =
    Connection.createFailedConnection(DisconnectCause(DisconnectCause.ERROR, "not_implemented"))
}
