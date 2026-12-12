# Share a folder temporarily

A temporary share moves files directly between devices on the same network for a
short session. It is not a saved share: it has its own identity and passphrase,
and the app removes the session state when you end it. Unlike
normal P2P, a temporary session is discovered over mDNS only and does not use a
rendezvous server.

You can share an existing folder **in place** — nothing is copied — or, when you
only send, select individual files that the app copies into a temporary session
folder. Received files always go to a folder you choose.

## Before you start

- Both devices must be on the same local network; discovery uses mDNS.
- The other device must run HSYNC Desktop with the same version.
- Decide what the other side may do: **Share your files**, **Receive files from
  others** or **Exchange**.

## Create a share

1. Choose **Sync → Temporary sharing → Start temporary share**.
2. In the wizard, pick one of the three direction cards.
3. Choose what to share:
   - **Share your files**: **Share a folder** (used in place, no copy) or
     **Send selected files** (copied to a temporary `HSYNC Sessions` snapshot
     that is removed at End).
   - **Receive files from others**: the folder where incoming files will land.
   - **Exchange**: your local folder; each device has its own synchronized copy.
4. Leave the **Protect with a password** switch on (use the eye icon to reveal
   it), or confirm an open share. The optional verification code switch is off
   by default.
5. Optionally enable **End automatically after a successful sync**. Review the
   summary and start.

Starting a temporary share stops a running persistent sync; it is not restarted
automatically when the share ends. A folder already used by a saved share is
accepted only after this confirmation. An in-place folder receives the engine's
hidden `.hsyncfolder` sentinel; your files are not modified by the app.

The banner shows the local path and connected participants, with **Invite**,
**Open folder** and **End**; there is no time limit.

If the installed client does not advertise the temporary options and events
contract, the entry points are disabled with the missing capability named.
When the session is ready, the invite window opens; send the invite text or the
QR code. The invite contains no source path. A protected share also contains the
session password, so share it only with the people you choose.

## Join a share

1. Choose **Sync → Temporary sharing → Join temporary share**.
2. In the wizard, paste the invite and continue.
3. Choose your local folder (or selected files when the share makes you a
   sender). The default receive folder is `Downloads/HSYNC <date time>`; you can
   choose another existing folder.
4. Optionally enable auto-end and review; choose **Join**.

The app verifies the invite, shows the assigned direction, pins exactly the
creator's fingerprint and connects. Compare the safety code with the creator's
screen: they must match. Received files stay in your chosen folder after End.

## Send and receive

- **Send only**: the creator's folder/files are sent; the participant receives
  into their chosen folder.
- **Receive only**: participants send a folder or selected files; the creator
  receives into their chosen folder. Existing files are never replaced; a
  different version is reported as a conflict.
- **Exchange**: both sides use their own chosen local folder. Additions and
  content changes flow both ways; **delete, trash, rename and permission
  changes are disabled** in a temporary session.

The no-destructive policy is independent of `--sync-direction`: it applies to
all three temporary directions, not only to one-way shares.

Dropping files always copies; links and special files are refused. Drops and
staging are never visible as partial files: a temporary import is staged next to
the destination and published only when complete. A receiving-only role cannot
drop or mutate.

Selected files are copied once at start (a snapshot). Later edits to the
originals are not shared; edits to the snapshot are. The snapshot is removed at
End; the originals are untouched.

## End the share

Choose **End share** in the banner (or **Sync → Temporary sharing → End**). The
engine and any import worker stop first, then the app removes only:

- the hidden session state (identity, pins, sync DB, locks, trash);
- the recovery marker;
- the app-owned selected-files snapshot, if you used one.

**Your chosen folders and files are never deleted by End.** The app-owned
`HSYNC Sessions` parent remains, but its session folder is removed. Quit follows
the same rule. If the client exits unexpectedly, the banner offers **Start** to
restart the same session or **End**; an authentication/trust failure offers only
End.

If the app crashed, the next launch offers recovery. Cleanup only runs when you
confirm it, only for a record whose phase and free client lock prove no writer is
alive, and a folder that no longer matches the record is left in place. A host
record can be **continued** with the same folder/identity and a new invite and
password; a participant record cannot be continued without an invite.

## Limits

- A session lasts until you end it; auto-end is optional and local to each device.
- The app never deletes user folders or user files.
- Auto-end closes only after a verified successful sync and keeps your files.
- Only regular files and folders travel; symlinks and special files are refused.
- Open shares (no password) are available on the whole network; use them only on
  a trusted network.
