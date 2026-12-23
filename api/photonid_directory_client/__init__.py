"""photonid_directory_client: the reference client for the PhotonID directory. Vendor this folder into your product (pure Python, needs httpx)."""
from .client import AuthError, Change, DirectoryClient, DirectoryError, NotificationRefused, RateLimited, Resolved, SyncResult
from .notice import NoticeError, sign_notice, verify_notice
from .projection import KINDS, Projection, is_signed_out, signed_in_at, signed_out_before

__all__ = ["AuthError", "Change", "DirectoryClient", "DirectoryError", "KINDS", "NoticeError", "NotificationRefused", "Projection", "RateLimited", "Resolved", "SyncResult",
           "is_signed_out", "sign_notice", "signed_in_at", "signed_out_before", "verify_notice"]
__version__ = "1.3.0"
